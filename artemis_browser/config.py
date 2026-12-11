"""Encrypted storage of the connection profiles (URL, user, password, ...).

- Windows: DPAPI (CryptProtectData). Only the same Windows account on the same PC
  can decrypt the file; there is no key for you to keep.
- Linux/macOS: Fernet (package `cryptography`) with its own key file next to the
  config, readable only by you (chmod 600), similar to an SSH key.

Location: config.dat in the program folder (on Linux with config.key next to it).
Override with ARTEMIS_BROWSER_CONFIG.
"""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path
from typing import Any

IS_WINDOWS = sys.platform == "win32"
FORMAT_DPAPI = "artemis_browser-dpapi-v1"
FORMAT_FERNET = "artemis_browser-fernet-v1"
_ENTROPY = b"artemis_browser/config/v1"


class ConfigError(Exception):
    """Config exists but is unreadable or cannot be decrypted."""


# Program folder: next to the executable when built with PyInstaller (build.cmd / build.sh;
# __file__ would then point to a temporary folder), otherwise the project folder.
if getattr(sys, "frozen", False):
    PROGRAM_DIR = Path(sys.executable).resolve().parent
else:
    PROGRAM_DIR = Path(__file__).resolve().parent.parent


def default_path() -> Path:
    """config.dat in the program folder (where start.cmd / start.sh live)."""
    override = os.getenv("ARTEMIS_BROWSER_CONFIG")
    if override:
        return Path(override).expanduser()
    return PROGRAM_DIR / "config.dat"


# ------------------------------------------------------------------ Windows DPAPI
if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    class _DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    for _fn in (_crypt32.CryptProtectData, _crypt32.CryptUnprotectData):
        _fn.argtypes = [
            ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.POINTER(_DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
        ]
        _fn.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    def _blob(data: bytes) -> tuple[Any, Any]:
        buf = ctypes.create_string_buffer(data, len(data))
        return _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _dpapi(func: Any, data: bytes) -> bytes:
        inp, _k1 = _blob(data)
        ent, _k2 = _blob(_ENTROPY)
        out = _DataBlob()
        # 0x1 = CRYPTPROTECT_UI_FORBIDDEN
        if not func(ctypes.byref(inp), None, ctypes.byref(ent), None, None, 0x1,
                    ctypes.byref(out)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


# ------------------------------------------------------------------ Linux Fernet
def _fernet(config_path: Path, create: bool) -> Any:
    try:
        from cryptography.fernet import Fernet
    except ImportError as exc:
        raise ConfigError(
            "Package 'cryptography' is missing: pip install -r requirements.txt"
        ) from exc
    key_path = config_path.with_name("config.key")
    if not key_path.is_file():
        if not create:
            raise ConfigError(f"Key file {key_path} is missing; please recreate your profiles.")
        key_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(Fernet.generate_key())
    return Fernet(key_path.read_bytes().strip())


# ----------------------------------------------------------------------- API
def load(path: Path | None = None) -> dict[str, Any] | None:
    """Read and decrypt the config. None if there is no config yet."""
    path = path or default_path()
    if not path.is_file():
        return None
    try:
        outer = json.loads(path.read_text(encoding="utf-8"))
        data = base64.b64decode(outer["data"])
        fmt = outer.get("format")
        if fmt == FORMAT_DPAPI:
            if not IS_WINDOWS:
                raise ConfigError(f"{path} was created on Windows; please recreate your profiles here.")
            plain = _dpapi(_crypt32.CryptUnprotectData, data)
        elif fmt == FORMAT_FERNET:
            from cryptography.fernet import InvalidToken

            try:
                plain = _fernet(path, create=False).decrypt(data)
            except InvalidToken as exc:
                raise ConfigError(f"{path} does not match the key file.") from exc
        else:
            raise ConfigError(f"Unknown format in {path}.")
        return json.loads(plain.decode("utf-8"))
    except ConfigError:
        raise
    except OSError as exc:
        raise ConfigError(
            f"{path} cannot be decrypted (different account or PC?): {exc}"
        ) from exc
    except (ValueError, KeyError) as exc:
        raise ConfigError(f"{path} is corrupt: {exc}") from exc


PROFILE_FIELDS = ("url", "user", "password", "broker", "insecure")


def load_profiles(path: Path | None = None) -> tuple[dict[str, dict[str, Any]], str | None]:
    """Return (profiles, last used profile name). Empty if there is no config yet.

    An old config with a single connection (url/user/password at the top level) becomes
    the profile 'default'.
    """
    data = load(path)
    if not data:
        return {}, None
    if "profiles" not in data:
        old = {k: data.get(k) for k in PROFILE_FIELDS if k in data}
        return ({"default": old} if old.get("url") else {}), "default"
    return dict(data.get("profiles") or {}), data.get("last")


def save_profiles(profiles: dict[str, dict[str, Any]], last: str | None,
                  path: Path | None = None) -> Path:
    return save({"profiles": profiles, "last": last}, path)


def ui_path() -> Path:
    """ui.json next to config.dat: plain, non-secret UI preferences (e.g. the theme)."""
    return default_path().with_name("ui.json")


def load_ui() -> dict[str, Any]:
    try:
        data = json.loads(ui_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_ui(data: dict[str, Any]) -> None:
    try:
        ui_path().write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass  # a preference that can't be saved is not worth an error


def backup_unreadable(path: Path | None = None) -> Path | None:
    """Move an unreadable config aside (config.dat.bak) before writing a new one."""
    path = path or default_path()
    if not path.is_file():
        return None
    bak = path.with_name(path.name + ".bak")
    os.replace(path, bak)
    return bak


def save(settings: dict[str, Any], path: Path | None = None) -> Path:
    path = path or default_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    plain = json.dumps(settings, ensure_ascii=False).encode("utf-8")
    if IS_WINDOWS:
        fmt, data = FORMAT_DPAPI, _dpapi(_crypt32.CryptProtectData, plain)
    else:
        fmt, data = FORMAT_FERNET, _fernet(path, create=True).encrypt(plain)
    content = json.dumps({"format": fmt, "data": base64.b64encode(data).decode("ascii")},
                         indent=2)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.replace(tmp, path)
    return path
