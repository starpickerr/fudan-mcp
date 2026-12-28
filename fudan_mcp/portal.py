"""A private browser window. The management origin never opens a listening socket."""
import asyncio
from importlib.resources import files
from pathlib import Path
from threading import Event
from urllib.parse import urlsplit

from playwright.async_api import Error, async_playwright
from playwright.sync_api import sync_playwright

from elearning_mcp.client import Canvas, ensure_login
from elearning_mcp.errors import LoginRequired, SyncError
from elearning_mcp.store import DEFAULTS
from . import academics as ac

URL = "http://127.0.0.1/fudan-account"
BASE = DEFAULTS["base_url"]


def browser_options(pw):
    if Path(pw.chromium.executable_path).is_file():
        return {}
    for channel, path in (("msedge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                          ("chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")):
        if Path(path).is_file():
            return {"channel": channel}
    return {}


def authenticate(username="", password=""):
    """An isolated SSO context is discarded after verifying both relying parties."""
    manual = not password
    with sync_playwright() as pw:
        options = browser_options(pw) if manual else {}
        browser = pw.chromium.launch(headless=not manual, chromium_sandbox=True, **options)
        try:
            page = browser.new_page(accept_downloads=False)
            page.set_default_timeout(15000)
            page.goto(BASE + "/login", wait_until="domcontentloaded")
            if not manual:
                ac.submit_login(page, (username, password))
            page.wait_for_url(lambda url: url.startswith(BASE + "/") and not urlsplit(url).path.startswith("/login"),
                              timeout=300000 if manual else 25000, wait_until="load")
            cookies = [c for c in page.context.cookies([BASE + "/api/v1/users/self/profile"])
                       if c["domain"].lstrip(".") == urlsplit(BASE).hostname]
            canvas = Canvas(DEFAULTS, None, cookies=cookies)
            profile, _ = canvas.get("/api/v1/users/self/profile")
            identity = str(profile.get("login_id") or profile.get("sis_user_id") or "").strip()
            if not profile.get("id") or not identity or (username and username != identity):
                raise LoginRequired("未能核对复旦账号。")
            # Reuse the same SSO grant. Never prompt for a second account in this context.
            path, selector = ac.PAGES["list_enrollments"]
            page.goto(ac.PORTAL + path, wait_until="domcontentloaded")
            if not page.url.startswith(ac.PORTAL + "/"):
                page.wait_for_url(ac.PORTAL + "/**", timeout=12000)
            if urlsplit(page.url).path != path:
                page.goto(ac.PORTAL + path, wait_until="domcontentloaded")
            page.locator(selector).first.wait_for(state="attached")
            academic = [c for c in page.context.cookies([ac.PORTAL + "/student/"])
                        if c["domain"] == urlsplit(ac.PORTAL).hostname]
            if not academic or not page.url.startswith(ac.PORTAL + path):
                raise LoginRequired("未能验证教务登录。")
            return identity, {**canvas.session_data(), "academic": academic}
        finally:
            browser.close()


def action(store, request, previous, closed=None):
    op = request["op"]
    if op == "status":
        return store.status()
    store.check_current(previous)
    if op == "logout":
        store.logout(previous)
    elif op in ("manual", "login"):
        username = request["username"].strip() if op == "login" else ""
        password = request["password"] if op == "login" else ""
        if op == "login" and not (0 < len(username) <= 160 and 0 < len(password) <= 4096):
            raise ValueError
        identity, sessions = authenticate(username, password)
        if closed and closed.is_set():
            raise LoginRequired("登录窗口已关闭。")
        store.activate(previous, identity, sessions, password if request.get("remember") is True else None)
        return dict(store.status(), canvas="ok", academic="ok")
    elif op == "check":
        result = store.status()
        for key in ("canvas", "academic"):
            try:
                store.check_current(previous)
                if key == "canvas":
                    ensure_login(store.load_settings(), store)
                else:
                    ac.query(store, "list_enrollments")
                result[key] = "ok"
            except LoginRequired:
                result[key] = "expired"
            except Exception:
                result[key] = "failed"
        store.check_current(previous)
        return result
    else:
        raise ValueError
    return store.status()


async def open_window(store, pw, *, headless=False):
    options = {} if headless else browser_options(pw)
    browser = await pw.chromium.launch(headless=headless, chromium_sandbox=True, **options)
    try:
        page = await browser.new_page(viewport={"width": 880, "height": 740} if headless else None,
                                      no_viewport=not headless, accept_downloads=False, service_workers="block")
        html = files("fudan_mcp").joinpath("account.html").read_text(encoding="utf-8")
        lock = asyncio.Lock()
        closed = Event()
        page.on("close", lambda _: closed.set())
        previous = store._stored_settings()

        async def handle(source, request):
            nonlocal previous
            if (source["frame"] != page.main_frame or source["page"] != page or page.url != URL
                    or lock.locked() or not isinstance(request, dict)):
                return {"error": "请重新打开账号页面。"}
            async with lock:
                try:
                    result = await asyncio.to_thread(action, store, request, previous, closed)
                    previous = store._stored_settings()
                    return result
                except SyncError as error:
                    if error.code == "vault_error":
                        return {"error": "无法访问系统密码库，请检查权限。"}
                except Exception:
                    pass
                return {"error": "未能完成操作，请检查网络和账号，或使用浏览器登录。"}

        async def route(req):
            if req.request.url == URL and req.request.is_navigation_request():
                await req.fulfill(content_type="text/html; charset=utf-8", body=html,
                                  headers={"Cache-Control": "no-store", "Content-Security-Policy":
                                           "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                                           "form-action 'none'; base-uri 'none'; frame-ancestors 'none'"})
            else:
                await req.abort()

        await page.context.route("**/*", route)
        await page.expose_binding("accountAction", handle)
        await page.goto(URL)
        return browser, page
    except BaseException:
        await browser.close()
        raise


async def run(store, ready=None):
    try:
        async with async_playwright() as pw:
            browser, page = await open_window(store, pw)
            try:
                if ready:
                    ready.set_result(True)
                try:
                    await page.wait_for_event("close", timeout=600000)
                except Error:
                    pass
            finally:
                await browser.close()
    except Exception:
        if ready is not None and not ready.done():
            ready.set_result(False)
        elif ready is None:
            raise SyncError("请检查浏览器安装后打开复旦账号。", code="browser_unavailable") from None
