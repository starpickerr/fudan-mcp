"""Local password vault. No subprocess arguments, plaintext files or fallback backend."""
import ctypes as c
import sys
import uuid

from elearning_mcp.errors import SyncError

SERVICE = "com.starpickerr.fudan-mcp"


def available():
    return sys.platform in ("darwin", "win32")


def _mac(op, key, value, keychain=None):
    security = c.CDLL("/System/Library/Frameworks/Security.framework/Security")
    service, account = SERVICE.encode(), key.encode()
    args = (keychain, len(service), service, len(account), account)
    if op == "create":
        data = value.encode()
        if security.SecKeychainAddGenericPassword(*args, len(data), data, None):
            raise OSError
        return
    item, data, size = c.c_void_p(), c.c_void_p(), c.c_uint32()
    status = security.SecKeychainFindGenericPassword(
        *args, c.byref(size) if op == "read" else None,
        c.byref(data) if op == "read" else None, c.byref(item))
    if status == -25300 and op == "remove":
        return
    if status:
        raise OSError
    try:
        if op == "read":
            return c.string_at(data, size.value).decode()
        if security.SecKeychainItemDelete(item):
            raise OSError
    finally:
        if data:
            security.SecKeychainItemFreeContent(None, data)
        security.CFRelease(item)


def _windows(op, key, value):
    import win32cred as cred
    import pywintypes
    target = SERVICE + ":" + key
    if op == "create":
        cred.CredWrite(dict(Type=cred.CRED_TYPE_GENERIC, TargetName=target,
                            CredentialBlob=value.encode(), UserName=SERVICE,
                            Persist=cred.CRED_PERSIST_LOCAL_MACHINE), 0)
    elif op == "read":
        return cred.CredRead(target, cred.CRED_TYPE_GENERIC)["CredentialBlob"].decode()
    else:
        try:
            cred.CredDelete(target, cred.CRED_TYPE_GENERIC)
        except pywintypes.error as error:
            if error.winerror != 1168:
                raise


def password(op, key, value=None):
    try:
        if op not in ("create", "read", "remove") or not available() or str(uuid.UUID(key)) != key:
            raise ValueError
        return (_mac if sys.platform == "darwin" else _windows)(op, key, value)
    except Exception:
        raise SyncError("无法访问系统密码库，请检查权限后重试。", code="vault_error") from None
