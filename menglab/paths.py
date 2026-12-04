"""設定とデータの置き場所、ログイン情報の保存。"""
import base64
import json
import os
import pathlib
import sys


def config_dir():
    if os.name == "nt":
        base = pathlib.Path(os.environ.get("APPDATA") or pathlib.Path.home() / "AppData/Roaming")
    elif sys.platform == "darwin":
        base = pathlib.Path.home() / "Library/Application Support"
    else:
        base = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or pathlib.Path.home() / ".config")
    d = base / "menglab"
    d.mkdir(parents=True, exist_ok=True)
    return d


def path(name):
    return config_dir() / name


def write_private(p, data):
    """本人だけが読めるファイルとして書く。"""
    p = pathlib.Path(p)
    tmp = p.with_suffix(p.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, p)


def load_json(name, default):
    try:
        return json.loads(path(name).read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(name, value):
    write_private(path(name), json.dumps(value, ensure_ascii=False, indent=1).encode("utf-8"))


# ---------------- ログイン情報 ----------------
# Windows は DPAPI (そのユーザーでしか復号できない)、それ以外は本人だけが読めるファイル。

if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _dpapi(data, protect):
        buf = ctypes.create_string_buffer(data, len(data))
        inp = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        out = _Blob()
        fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
        if not fn(ctypes.byref(inp), None, None, None, None, 0x1, ctypes.byref(out)):
            raise OSError("DPAPI に失敗しました")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))

    def _seal(b):
        return b"dpapi:" + base64.b64encode(_dpapi(b, True))

    def _open(b):
        if b.startswith(b"dpapi:"):
            return _dpapi(base64.b64decode(b[6:]), False)
        return b
else:
    def _seal(b):
        return b

    def _open(b):
        return b


CRED = "credentials"


def save_credentials(user, password):
    raw = json.dumps({"user": user, "password": password}).encode("utf-8")
    write_private(path(CRED), _seal(raw))


def load_credentials():
    p = path(CRED)
    if not p.exists():
        return None
    try:
        d = json.loads(_open(p.read_bytes()).decode("utf-8"))
        return d["user"], d["password"]
    except Exception:
        return None


def delete_credentials():
    for name in (CRED, "cookies.txt"):
        try:
            path(name).unlink()
        except FileNotFoundError:
            pass
