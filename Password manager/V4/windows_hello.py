"""
Windows Hello + Windows DPAPI support for PasswordManagerV4.

Windows Hello verification runs through a small native DLL
(windows_hello.cpp / windows_hello.dll) because the desktop
IUserConsentVerifierInterop API requires a native HWND -- there is no pure
Python/WinRT path for classic (non-UWP) desktop apps. See windows_hello.cpp
for why the DLL is built the way it is (apartment handling + message pump).

Both native exports return small integer status codes (not just a bool) so
this wrapper can surface a specific, actionable reason instead of a
generic "not available":

  WindowsHelloCheckAvailability() -> UserConsentVerifierAvailability-style code
  WindowsHelloVerify(hwnd, message) -> UserConsentVerificationResult-style code

DPAPI protects the vault key against other Windows user accounts; Windows
Hello provides the explicit user-consent gate in front of it.
"""
from __future__ import annotations

import ctypes
import logging
import sys
from pathlib import Path

import win32crypt

logger = logging.getLogger(__name__)

if sys.platform != "win32":
    raise ImportError("windows_hello is only available on Windows")

_DLL_NAME = "windows_hello.dll"

# --- status code tables, kept in sync with windows_hello.cpp ------------- #
_AVAILABILITY_CODES = {
    0: ("AVAILABLE", "Available."),
    1: ("DEVICE_BUSY", "Your fingerprint/face sensor is busy (in use by another "
                       "app or the lock screen). Close other apps using it and try again."),
    2: ("DEVICE_NOT_PRESENT", "Windows didn't detect a compatible biometric device. "
                              "Check Device Manager for the fingerprint reader and update its driver."),
    3: ("DISABLED_BY_POLICY", "Windows Hello is disabled by a Group Policy or MDM policy on this machine."),
    4: ("NOT_CONFIGURED_FOR_USER",
        "Your fingerprint reader is present, but Windows Hello isn't set up for "
        "this Windows account yet. Go to Settings > Accounts > Sign-in options, "
        "set up a PIN first (required), then enroll your fingerprint under "
        "'Fingerprint recognition (Windows Hello)'."),
    -1: ("ERROR", "Could not determine availability (native check failed)."),
}

_VERIFY_CODES = {
    0: ("VERIFIED", None),
    1: ("DEVICE_NOT_PRESENT", "No biometric device was found during verification."),
    2: ("NOT_CONFIGURED_FOR_USER", "Windows Hello isn't set up for this account."),
    3: ("DISABLED_BY_POLICY", "Windows Hello is disabled by policy."),
    4: ("DEVICE_BUSY", "The biometric device is busy."),
    5: ("RETRIES_EXHAUSTED", "Too many failed attempts. Try again in a moment."),
    6: ("CANCELED", "Verification was canceled."),
    -1: ("ERROR", "Verification failed due to an internal/setup error."),
    -2: ("TIMEOUT", "Timed out waiting for Windows Hello to respond."),
}

_LAST_REASON: str | None = None


def last_unavailable_reason() -> str | None:
    """Human-readable reason the most recent availability/verify check
    failed, or None if it last succeeded / hasn't run yet."""
    return _LAST_REASON


def _set_reason(text: str | None) -> None:
    global _LAST_REASON
    _LAST_REASON = text


def _dll_path() -> Path:
    """Locate windows_hello.dll both during development and from a
    PyInstaller onedir build (it sits flat next to the .exe, same as
    icon.png -- see build.py)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / _DLL_NAME
    return Path(__file__).resolve().parent / _DLL_NAME


_dll_cache: ctypes.CDLL | None = None


def _load_dll() -> ctypes.CDLL:
    global _dll_cache
    if _dll_cache is not None:
        return _dll_cache

    path = _dll_path()
    if not path.is_file():
        raise FileNotFoundError(f"Windows Hello native library was not found: {path}")

    dll = ctypes.WinDLL(str(path))

    dll.WindowsHelloCheckAvailability.argtypes = []
    dll.WindowsHelloCheckAvailability.restype = ctypes.c_int

    dll.WindowsHelloVerify.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    dll.WindowsHelloVerify.restype = ctypes.c_int

    _dll_cache = dll
    return dll


def is_windows_hello_available() -> bool:
    """Ask the native DLL for the real availability status (not just
    'does the DLL load' -- this actually queries UserConsentVerifier)."""
    try:
        dll = _load_dll()
    except Exception as exc:
        logger.exception("Failed to load windows_hello.dll")
        _set_reason(f"Could not load windows_hello.dll: {exc}")
        return False

    code = dll.WindowsHelloCheckAvailability()
    name, reason = _AVAILABILITY_CODES.get(code, ("UNKNOWN", f"Unknown availability code: {code}"))
    if name == "AVAILABLE":
        _set_reason(None)
        return True

    _set_reason(reason)
    return False


def verify_with_windows_hello(hwnd: int, message: str = "Unlock your password vault") -> bool:
    """Show the native Windows Hello verification dialog anchored to `hwnd`.
    Returns True only when Windows reports VERIFIED."""
    if not hwnd:
        raise ValueError("A valid window HWND is required.")
    if not message:
        raise ValueError("Windows Hello message cannot be empty.")

    try:
        dll = _load_dll()
    except Exception as exc:
        logger.exception("Failed to load windows_hello.dll")
        _set_reason(f"Could not load windows_hello.dll: {exc}")
        return False

    code = dll.WindowsHelloVerify(ctypes.c_void_p(hwnd), message)
    name, reason = _VERIFY_CODES.get(code, ("UNKNOWN", f"Unknown verification code: {code}"))

    if name == "VERIFIED":
        _set_reason(None)
        return True

    _set_reason(reason)
    return False


def dpapi_protect(data: bytes) -> bytes:
    """Protect data using Windows DPAPI for the current Windows user."""
    if not isinstance(data, bytes):
        raise TypeError("data must be bytes")
    return win32crypt.CryptProtectData(
        data, "PasswordManagerV4VaultKey", None, None, None, 0x1  # CRYPTPROTECT_UI_FORBIDDEN
    )


def dpapi_unprotect(blob: bytes) -> bytes:
    """Unprotect data using Windows DPAPI for the current Windows user."""
    if not isinstance(blob, bytes):
        raise TypeError("blob must be bytes")
    _description, data = win32crypt.CryptUnprotectData(blob, None, None, None, 0x1)
    return data
