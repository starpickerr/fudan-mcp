from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch, Mock

from elearning_mcp.client import Canvas
from elearning_mcp.errors import LoginRequired, SyncError
from fudan_mcp import academics, portal, vault
from fudan_mcp.accounts import CampusStore

SESSIONS = {"cookies": [{"name": "canvas", "domain": "elearning.fudan.edu.cn", "value": "sample-cookie"}],
            "academic": [{"name": "session", "domain": "fdjwgl.fudan.edu.cn", "value": "sample-session"}]}


class AccountTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = CampusStore(self.root)
        self.items = {}

        def password(op, key, value=None):
            if op == "create":
                self.items[key] = value
            if op == "read":
                return self.items[key]
            if op == "remove":
                self.items.pop(key)
        self.vault = self.enterContext(patch.object(vault, "password", side_effect=password))

    def test_remember_restart_renew_no_password_files(self):
        store = self.store
        store.activate(store.load_settings(), "student", SESSIONS, "test-secret")
        other = CampusStore(self.root)
        cfg = other.load_settings()
        self.assertEqual(cfg["password"], "test-secret")
        self.assertNotIn("test-secret", str(other.public_settings()))
        other.save_settings({"courses": ["10"]})
        other.save_file_sync_settings(str(self.root))
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"test-secret", path.read_bytes())
        with patch("elearning_mcp.client.login") as login:
            client = Canvas(cfg, other)
            client._renew_login()
            self.assertEqual(login.call_args.args[0]["password"], "test-secret")
        self.assertEqual(other.load_session(cfg)["academic"], SESSIONS["academic"])
        with self.assertRaises(PermissionError):
            other.save_settings({"username": "other", "password": "bad"})
        other.logout(cfg)
        self.assertFalse(self.items)
        self.assertFalse(store.status()["user"])
        self.assertFalse(other.session_path(cfg).exists())
        with self.assertRaises(LoginRequired):
            store.save_session(cfg, SESSIONS)

    def test_remembered_academic_login_without_cookies(self):
        store = self.store
        store.activate(store.load_settings(), "student", SESSIONS, "test-secret")
        store.session_path(store.load_settings()).unlink()
        restarted = CampusStore(self.root)
        with patch("playwright.sync_api.sync_playwright") as pw, patch.object(academics, "_read", return_value={}) as read:
            context = pw.return_value.__enter__.return_value.chromium.launch.return_value.new_page.return_value.context
            context.cookies.return_value = SESSIONS["academic"]
            academics.query(restarted, "list_exams")
            self.assertEqual(read.call_args.args[1], ("student", "test-secret"))
            self.assertEqual(store.load_session(store.load_settings())["academic"], SESSIONS["academic"])

    def test_session_only_and_academic_restart(self):
        self.store.activate(self.store.load_settings(), "student", SESSIONS)
        other = CampusStore(self.root)
        cfg = other.load_settings()
        self.assertFalse(cfg["password"])
        self.assertFalse(Canvas(cfg, other).auto_login)
        self.assertTrue(other.public_settings()["session_saved"])
        with patch("playwright.sync_api.sync_playwright") as pw, patch.object(academics, "_read", return_value={}):
            context = pw.return_value.__enter__.return_value.chromium.launch.return_value.new_page.return_value.context
            context.cookies.return_value = SESSIONS["academic"]
            academics.query(other, "list_exams")
            context.add_cookies.assert_called_once_with(SESSIONS["academic"])
        page = Mock(url=academics.SSO + "/login")
        with self.assertRaises(LoginRequired):
            academics._read(page, ("student", ""), "list_exams", None)
        page.locator.assert_not_called()
        self.assertFalse(self.vault.called)

    def test_switch_and_locked_vault(self):
        store = self.store
        previous = store.load_settings()
        store.activate(previous, "student", SESSIONS)
        store.save_settings({"courses": ["10"]})
        cfg = store.load_settings()
        self.vault.side_effect = SyncError("locked", code="vault_error")
        with self.assertRaises(SyncError):
            store.activate(cfg, "other", SESSIONS, "test-secret")
        self.assertEqual(store.load_settings(), cfg)
        self.assertEqual(len(list(store.session_path(cfg).parent.glob("*.json"))), 1)
        store.activate(cfg, "other", SESSIONS)
        self.assertEqual(store.load_settings()["courses"], [])
        with self.assertRaises(LoginRequired):
            store.logout(cfg)
        self.assertFalse(store.session_path(cfg).exists())

    def test_existing_cli_binding(self):
        env = self.root / "demo.env"
        content = "ELEARNING_USERNAME=student\nELEARNING_PASSWORD=sample-password\n"
        env.write_text(content)
        store = CampusStore(self.root, cli_env=env)
        self.assertTrue(store.status()["legacy"])
        self.assertEqual(store.load_settings()["password"], "sample-password")
        store.activate(store.load_settings(), "student", SESSIONS)
        self.assertFalse(CampusStore(self.root, cli_env=env).load_settings()["password"])
        store.delete_settings()
        self.assertFalse(CampusStore(self.root, cli_env=env).status()["user"])
        self.assertEqual(env.read_text(), content)


class PageTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(os.environ.get("FUDAN_TEST_UI") == "1", "requires installed Chromium")
    async def test_page(self):
        from playwright.async_api import async_playwright, expect
        with tempfile.TemporaryDirectory() as tmp, patch.object(portal, "authenticate") as login:
            store = CampusStore(tmp)
            async with async_playwright() as pw:
                browser, page = await portal.open_window(store, pw, headless=True)
                try:
                    await expect(page.get_by_label("学工号")).to_be_visible()
                    if path := os.getenv("FUDAN_SCREEN"):
                        await page.screenshot(path=path + ".png")
                    await page.get_by_label("学工号").fill("student")
                    await page.locator("#password").fill("sample-password")
                    login.side_effect = ValueError("sensitive")
                    await page.get_by_role("button", name="登录", exact=True).click()
                    await expect(page.get_by_role("status")).to_contain_text("未能完成")
                    self.assertEqual(await page.locator("#password").input_value(), "")
                    self.assertNotIn("sensitive", await page.inner_text("body"))
                    login.side_effect = None
                    login.return_value = ("student", SESSIONS)
                    await page.get_by_role("button", name="浏览器登录").click()
                    await page.get_by_text("打开复旦统一身份认证").click()
                    await expect(page.get_by_text("仅保存登录会话")).to_be_visible()
                    login.assert_called_with("", "")
                    await page.set_viewport_size({"width": 340, "height": 620})
                    await page.emulate_media(color_scheme="dark")
                    self.assertTrue(await page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                    if path:
                        await page.screenshot(path=path + "-small.png")
                    with patch.object(portal, "ensure_login"), patch.object(academics, "query", side_effect=LoginRequired("expired")):
                        await page.get_by_text("测试连接").click()
                        await expect(page.get_by_text("登录已过期")).to_be_visible()
                    await page.get_by_text("重新登录或换号").click()
                    await page.get_by_role("button", name="取消").click()
                    await page.locator("#logout").click()
                    await page.locator("#back").click()
                    self.assertTrue(store.status()["user"])
                    await page.locator("#logout").click()
                    await page.locator("#confirm").click()
                    await expect(page.get_by_label("学工号")).to_be_visible()
                    self.assertFalse(store.status()["user"])
                finally:
                    await browser.close()

class LoginTests(unittest.TestCase):
    def test_manual_and_password_verify_both_services_before_saving(self):
        with patch.object(portal, "sync_playwright") as pw, patch.object(portal, "Canvas") as canvas:
            browser = pw.return_value.__enter__.return_value.chromium.launch.return_value
            page = browser.new_page.return_value
            page.context.cookies.return_value = SESSIONS["cookies"] + SESSIONS["academic"] + [
                {"domain": "id.fudan.edu.cn", "name": "sso", "value": "private"}]
            canvas.return_value.get.return_value = ({"id": 5, "login_id": "student"}, {})
            canvas.return_value.session_data.return_value = {"cookies": SESSIONS["cookies"]}
            page.url = academics.PORTAL + academics.PAGES["list_enrollments"][0]
            with patch.object(academics, "submit_login") as submit:
                self.assertEqual(portal.authenticate(), ("student", SESSIONS))
                submit.assert_not_called()
                self.assertEqual(portal.authenticate("student", "secret"), ("student", SESSIONS))
                submit.assert_called_once_with(page, ("student", "secret"))
                with self.assertRaises(LoginRequired):
                    portal.authenticate("other", "secret")
            self.assertEqual(canvas.call_args.kwargs["cookies"], SESSIONS["cookies"])

    def test_failed_reauthentication_preserves_original(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(portal, "authenticate", side_effect=LoginRequired("expired")):
            store = CampusStore(tmp)
            store.activate(store.load_settings(), "student", SESSIONS)
            old = store.load_settings()
            with self.assertRaises(LoginRequired):
                portal.action(store, {"op": "manual"}, old)
            self.assertEqual(store.load_settings(), old)
            self.assertEqual(store.load_session(old), SESSIONS)


class AccountTools(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_without_credentials(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        import sys
        with tempfile.TemporaryDirectory() as home:
            for readonly in (False, True):
                cmd = StdioServerParameters(command=sys.executable, args=[
                    "-m", "fudan_mcp", "--data-dir", home, "--academic", "--local-account",
                    *(["--read-only"] if readonly else [])])
                async with stdio_client(cmd) as pipes, ClientSession(*pipes) as client:
                    await client.initialize()
                    tools = {t.name: t for t in (await client.list_tools()).tools}
                    self.assertEqual("open_account_settings" in tools, not readonly)
                    self.assertNotIn("delete_settings", tools)
                    if not readonly:
                        self.assertEqual(tools["open_account_settings"].inputSchema["properties"], {})
                        denied = await client.call_tool("open_account_settings", {}, meta={"resourceScope": {
                            "userId": "local-default", "resources": [{"kind": "course", "id": "2"}]}})
                        self.assertTrue(denied.isError)
                    result = await client.call_tool("list_exams", {})
                    self.assertTrue(result.isError)
                    self.assertIn("login_required", result.content[0].text)
