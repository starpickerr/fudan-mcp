"""Account management for the independent campus service, never the hosted adapters."""
import uuid

from elearning_mcp.errors import LoginRequired, SyncError
from elearning_mcp.locking import state_lock
from elearning_mcp.store import DEFAULTS, ElearningStore, account_id, write_json
from . import vault


class CampusStore(ElearningStore):
    def session_path(self, cfg):
        if cfg.get("session_id"):
            key = str(uuid.UUID(cfg["session_id"]))
            return self.root / "elearning-sessions" / (key + ".json")
        return super().session_path(cfg)

    def load_settings(self):
        cfg = super().load_settings()
        if cfg.get("session_id"):
            if cfg["base_url"] != DEFAULTS["base_url"] or cfg.get("cli_account") or cfg["token"]:
                raise LoginRequired("请重新登录复旦账号。")
            if cfg.get("remember"):
                cfg["password"] = vault.password("read", cfg["session_id"])
        return cfg

    def _save_config(self, cfg):
        if cfg.get("session_id"):
            cfg = {**cfg, "password": "", "token": ""}
        super()._save_config(cfg)

    def public_settings(self, config=None):
        cfg = config if config is not None else self.load_settings()
        return {**super().public_settings(cfg), "session_saved": bool(
            cfg.get("session_id") and self.session_path(cfg).is_file())}

    def resolve_settings(self, payload):
        if not isinstance(payload, dict) or set(payload) - {"courses", "file_sync_root", "enabled"}:
            raise PermissionError("请在复旦账号页面管理登录。")
        return super().resolve_settings(payload)

    def check_current(self, cfg):
        current = self._stored_settings()
        if any(current.get(k) != cfg.get(k) for k in
               ("username", "base_url", "enabled", "session_id", "cli_account")):
            raise LoginRequired("账号已变化，请重试。")

    def load_session(self, config):
        try:
            return super().load_session(config)
        except FileNotFoundError:
            if not config.get("session_id"):
                raise
            return {"cookies": [], "academic": []}

    def save_session(self, config, data):
        with state_lock(self.root):
            self.check_current(config)
            if config.get("session_id"):
                data = {**self.load_session(config), **data}
            super().save_session(config, data)

    def logout(self, previous):
        with state_lock(self.root):
            self.check_current(previous)
            self.delete_settings()

    def delete_settings(self):
        with state_lock(self.root):
            old = self._stored_settings()
            if old.get("remember"):
                vault.password("remove", old["session_id"])
            super().delete_settings()

    def activate(self, previous, username, sessions, password=None):
        """Stage a verified pair first. Publish one pointer for both services."""
        with state_lock(self.root):
            self.check_current(previous)
            old = self._stored_settings()
            key = str(uuid.uuid4())
            cfg = dict(DEFAULTS, username=username, session_id=key, enabled=True, remember=bool(password))
            if account_id(old) == account_id(cfg):
                cfg["courses"] = old["courses"]
                cfg["file_sync_root"] = old["file_sync_root"]
            created = False
            try:
                write_json(self.session_path(cfg), sessions)
                if password:
                    vault.password("create", key, password)
                    created = True
                    if vault.password("read", key) != password:
                        raise SyncError("密码保存失败。", code="vault_error")
                self._save_config(cfg)
                if old.get("remember"):
                    try:
                        vault.password("remove", old["session_id"])
                    except Exception:
                        self._save_config(old)
                        raise
            except Exception:
                self.session_path(cfg).unlink(missing_ok=True)
                if created:
                    vault.password("remove", key)
                raise
            self.session_path(old).unlink(missing_ok=True)

    def status(self):
        cfg = self._stored_settings()
        name = cfg["username"]
        try:
            saved = self.load_session(cfg)
        except (OSError, ValueError):
            saved = {}
        return dict(user=(name[:1] + "•••" + name[-2:] if len(name) > 4 else "•••") if name else "",
                    saved=bool(cfg.get("remember") or cfg.get("cli_account") or cfg["password"]),
                    canRemember=vault.available(), canvas=bool(saved.get("cookies")),
                    academic=bool(saved.get("academic")), legacy=bool(cfg.get("cli_account")))
