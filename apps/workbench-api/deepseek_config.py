"""Read the original v6 launcher’s current-user PowerShell SecureString."""

import ctypes
import os
from pathlib import Path

from pydantic import SecretStr


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _read_v6():
    path = (
        Path(os.environ["LOCALAPPDATA"])
        / "OntologyPipeline"
        / "deepseek-v6-058822c5.dpapi"
    )
    raw = path.read_bytes()
    encoding = "utf-16" if raw.startswith(b"\xff\xfe") else "utf-8-sig"
    encrypted = bytes.fromhex(raw.decode(encoding).strip())
    source = _Blob(
        len(encrypted), ctypes.cast(ctypes.c_char_p(encrypted), ctypes.c_void_p)
    )
    output = _Blob()
    # Same DPAPI current-user scope as ConvertTo-SecureString. Never prompt.
    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)
    ):
        raise OSError("configuration unavailable")
    try:
        return ctypes.string_at(output.data, output.size).decode("utf-16-le")
    finally:
        ctypes.memset(output.data, 0, output.size)
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(output.data))


def credential() -> SecretStr | None:
    if os.name != "nt":
        return None
    try:
        key = _read_v6()
    except (OSError, KeyError, ValueError):
        return None
    if 8 <= len(key) <= 256 and key.isascii() and key.isprintable() and " " not in key:
        return SecretStr(key)
    return None


def configured() -> bool:
    return credential() is not None
