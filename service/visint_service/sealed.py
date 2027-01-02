"""Passwords of map services, which only this Windows user can read (SEC-5)."""

from __future__ import annotations

import base64
import ctypes
import sys

PLAIN, SEALED = "plain:", "sealed:"


class _Blob(ctypes.Structure):
    _fields_ = (("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_char)))


def _windows(content: bytes, name: str) -> bytes:
    """CryptProtectData or CryptUnprotectData, which use a key of the signed-in user."""
    libraries = ctypes.windll  # type: ignore[attr-defined]
    given = _Blob(len(content), ctypes.create_string_buffer(content, len(content)))
    answer = _Blob()
    quiet = 1  # never open a window
    done = getattr(libraries.crypt32, name)(
        ctypes.byref(given), None, None, None, None, quiet, ctypes.byref(answer)
    )
    if not done:
        raise OSError("Windows could not read or seal the password")
    try:
        return ctypes.string_at(answer.data, answer.size)
    finally:
        libraries.kernel32.LocalFree(answer.data)


def seal(password: str) -> str:
    if not password:
        return ""
    content = password.encode()
    if sys.platform == "win32":
        content = _windows(content, "CryptProtectData")
        return SEALED + base64.b64encode(content).decode()
    return PLAIN + base64.b64encode(content).decode()  # the file itself is for this user only


def unseal(kept: str) -> str:
    """Empty if it was sealed by another user, and the service then refuses the question."""
    try:
        if kept.startswith(SEALED) and sys.platform == "win32":
            content = base64.b64decode(kept.removeprefix(SEALED))
            return _windows(content, "CryptUnprotectData").decode()
        if kept.startswith(PLAIN):
            return base64.b64decode(kept.removeprefix(PLAIN)).decode()
    except (OSError, ValueError):
        pass
    return ""
