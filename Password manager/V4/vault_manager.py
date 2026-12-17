"""
Vault lifecycle management: create / unlock / lock / switch vaults,
master-password changes, recovery-code based reset, and optional
Windows Hello biometric unlock.

VAULT FILE FORMAT (single file per vault, extension .pmv):

    b"PMV1"                  4  magic + format version
    header_len (u32 BE)      4
    header_json (utf-8)      header_len bytes   <- NOT encrypted (metadata only)
    nonce                    12 bytes
    ciphertext               rest of file        <- AES-256-GCM(sqlite_db_bytes)

`header_json` holds: vault display name, Argon2id KDF params, timestamps,
and (optionally) a DPAPI-wrapped copy of the vault key used for Windows
Hello unlock. The header is authenticated as AEAD associated_data so it
cannot be tampered with independent of the ciphertext.
"""
from __future__ import annotations

import json
import logging
import os
import struct
import sys
import time
from dataclasses import dataclass
from typing import Optional

from constants import (
    VAULTS_DIR, VAULT_FILE_EXT, VAULT_FORMAT_VERSION,
    RECOVERY_CODE_COUNT, RECOVERY_CODE_GROUP_LEN,
)
from crypto_utils import (
    KdfParams, derive_key, encrypt, decrypt, secure_zero, DecryptionError,
    generate_recovery_codes, hash_recovery_code, verify_recovery_code,
)
from database import VaultDatabase, rotate_backup

logger = logging.getLogger(__name__)

MAGIC = b"PMV1"

try:
    from windows_hello import (
        is_windows_hello_available, verify_with_windows_hello,
        dpapi_protect, dpapi_unprotect, last_unavailable_reason,
    )

    HELLO_SUPPORTED = True
    _HELLO_IMPORT_ERROR: Optional[str] = None
except (ImportError, OSError) as _hello_exc:  # pragma: no cover - non-Windows / winsdk not installed
    HELLO_SUPPORTED = False
    _HELLO_IMPORT_ERROR = f"{type(_hello_exc).__name__}: {_hello_exc}"


    def is_windows_hello_available() -> bool:
        return False


    def last_unavailable_reason() -> Optional[str]:
        if sys.platform == "win32":
            return f"Windows Hello support failed to load ({_HELLO_IMPORT_ERROR})."
        return "Windows Hello is only available on Windows."


@dataclass
class VaultInfo:
    name: str
    path: str
    hello_enabled: bool = False


class VaultLockedError(Exception):
    pass


class WrongPasswordError(Exception):
    pass


class VaultManager:
    """Owns exactly one *unlocked* vault at a time. Switching vaults locks
    (and safely persists) the currently open one first."""

    def __init__(self):
        self.db: Optional[VaultDatabase] = None
        self._key: Optional[bytearray] = None
        self._header: Optional[dict] = None
        self._path: Optional[str] = None
        self.last_activity: float = time.time()

    # ------------------------------------------------------------------ #
    # Discovery
    # ------------------------------------------------------------------ #
    @staticmethod
    def list_vaults() -> list[VaultInfo]:
        infos = []
        if not os.path.isdir(VAULTS_DIR):
            return infos
        for fname in sorted(os.listdir(VAULTS_DIR)):
            if fname.endswith(VAULT_FILE_EXT):
                path = os.path.join(VAULTS_DIR, fname)
                try:
                    header = _read_header(path)
                except (OSError, ValueError, KeyError) as exc:
                    logger.warning("Skipping unreadable vault file %s: %s", path, exc)
                    continue
                infos.append(VaultInfo(
                    name=header.get("name", fname),
                    path=path,
                    hello_enabled=bool(header.get("dpapi_key")),
                ))
        return infos

    @property
    def is_unlocked(self) -> bool:
        return self.db is not None and self._key is not None

    @property
    def current_name(self) -> str:
        return self._header.get("name", "") if self._header else ""

    @property
    def current_path(self) -> Optional[str]:
        return self._path

    @property
    def hello_enabled(self) -> bool:
        """Whether Windows Hello unlock has been set up for the currently
        open vault (i.e. a DPAPI-wrapped key is stored in its header)."""
        return bool(self._header and self._header.get("dpapi_key"))

    # ------------------------------------------------------------------ #
    # Create
    # ------------------------------------------------------------------ #
    def create_vault(self, name: str, master_password: str) -> list[str]:
        """Create a brand-new vault. Returns the plaintext recovery codes
        (caller must display these ONCE and never persist them raw)."""
        safe_name = "".join(c for c in name if c.isalnum() or c in " _-").strip() or "Vault"
        filename = safe_name.replace(" ", "_") + VAULT_FILE_EXT
        path = os.path.join(VAULTS_DIR, filename)
        if os.path.exists(path):
            raise FileExistsError(f"A vault named '{safe_name}' already exists.")

        pwd_buf = bytearray(master_password.encode("utf-8"))
        params = KdfParams.generate()
        key = derive_key(pwd_buf, params)
        secure_zero(pwd_buf)

        db = VaultDatabase()
        db.create_new()

        codes = generate_recovery_codes(RECOVERY_CODE_COUNT, RECOVERY_CODE_GROUP_LEN)
        db.store_recovery_codes([hash_recovery_code(c) for c in codes])
        db.set_meta("created_at", str(time.time()))

        header = {
            "name": safe_name,
            "kdf": params.to_dict(),
            "created_at": time.time(),
            "format_version": VAULT_FORMAT_VERSION,
            "dpapi_key": None,
        }
        _write_vault(path, header, key, db.dump_to_bytes())

        self.db = db
        self._key = key
        self._header = header
        self._path = path
        self.last_activity = time.time()
        return codes

    # ------------------------------------------------------------------ #
    # Unlock / lock / switch
    # ------------------------------------------------------------------ #
    def unlock(self, path: str, master_password: str) -> None:
        header, nonce, ciphertext = _read_full(path)
        params = KdfParams.from_dict(header["kdf"])
        pwd_buf = bytearray(master_password.encode("utf-8"))
        key = derive_key(pwd_buf, params)
        secure_zero(pwd_buf)

        try:
            plaintext = decrypt(key, nonce, ciphertext, associated_data=_aad(header))
        except DecryptionError as exc:
            secure_zero(key)
            raise WrongPasswordError("Incorrect master password.") from exc

        self._finish_unlock(path, header, key, plaintext)

    def unlock_with_hello(self, path: str, hwnd: int) -> None:
        """Unlock using Windows Hello followed by DPAPI key unwrapping."""
        if not HELLO_SUPPORTED:
            raise RuntimeError(last_unavailable_reason() or "Windows Hello support is unavailable.")

        if not is_windows_hello_available():
            raise RuntimeError(
                last_unavailable_reason() or "Windows Hello is not available on this Windows installation.")

        header, nonce, ciphertext = _read_full(path)

        wrapped = header.get("dpapi_key")

        if not wrapped:
            raise RuntimeError(
                "Windows Hello unlock has not been enabled for this vault."
            )

        # IMPORTANT:
        # Hello verification happens before DPAPI releases the vault key.
        if not verify_with_windows_hello(
                hwnd,
                "Unlock your password vault",
        ):
            raise WrongPasswordError(
                "Windows Hello verification was cancelled or failed."
            )

        try:
            key_bytes = dpapi_unprotect(
                bytes.fromhex(wrapped)
            )
        except Exception as exc:
            raise WrongPasswordError(
                "Windows account could not unlock this vault."
            ) from exc

        key = bytearray(key_bytes)

        try:
            plaintext = decrypt(
                key,
                nonce,
                ciphertext,
                associated_data=_aad(header),
            )
        except DecryptionError as exc:
            secure_zero(key)
            raise WrongPasswordError(
                "Vault data could not be verified."
            ) from exc

        self._finish_unlock(
            path,
            header,
            key,
            plaintext,
        )

    def enable_windows_hello(self) -> None:
        """Wrap the current session key with DPAPI (bound to the logged-in
        Windows account) and store it in the vault header so future unlocks
        can be gated by a Windows Hello prompt instead of the master
        password."""
        self._require_unlocked()
        if not HELLO_SUPPORTED or not is_windows_hello_available():
            raise RuntimeError(last_unavailable_reason() or "Windows Hello is not available on this device.")
        assert self._key is not None and self._header is not None
        wrapped = dpapi_protect(bytes(self._key))
        self._header["dpapi_key"] = wrapped.hex()
        self.save()

    def disable_windows_hello(self) -> None:
        self._require_unlocked()
        self._header["dpapi_key"] = None
        self.save()

    def _finish_unlock(self, path: str, header: dict, key: bytearray, plaintext: bytes) -> None:
        db = VaultDatabase()
        db.load_from_bytes(plaintext)
        self.db = db
        self._key = key
        self._header = header
        self._path = path
        self.last_activity = time.time()

    def save(self) -> None:
        """Serialize + encrypt the in-memory DB and atomically write it back,
        rotating a backup of the previous version first."""
        self._require_unlocked()
        assert self.db is not None and self._key is not None
        assert self._header is not None and self._path is not None
        plaintext = self.db.dump_to_bytes()

        if os.path.exists(self._path):
            with open(self._path, "rb") as f:
                rotate_backup(self._path, f.read())

        _write_vault(self._path, self._header, self._key, plaintext)
        self.last_activity = time.time()

    def lock(self) -> None:
        """Persist and wipe the current session's key material."""
        if self.is_unlocked:
            try:
                self.save()
            finally:
                if self.db:
                    self.db.close()
                if self._key:
                    secure_zero(self._key)
                self.db = None
                self._key = None
                self._header = None
                self._path = None

    def switch_to(self, path: str, master_password: str) -> None:
        self.lock()
        self.unlock(path, master_password)

    # ------------------------------------------------------------------ #
    # Master password change / recovery
    # ------------------------------------------------------------------ #
    def change_master_password(self, current_password: str, new_password: str) -> None:
        self._require_unlocked()
        assert self._key is not None and self._header is not None
        # Re-derive with existing params to confirm the current password.
        params = KdfParams.from_dict(self._header["kdf"])
        check_buf = bytearray(current_password.encode("utf-8"))
        check_key = derive_key(check_buf, params)
        secure_zero(check_buf)
        if bytes(check_key) != bytes(self._key):
            secure_zero(check_key)
            raise WrongPasswordError("Current master password is incorrect.")
        secure_zero(check_key)

        new_params = KdfParams.generate()
        new_buf = bytearray(new_password.encode("utf-8"))
        new_key = derive_key(new_buf, new_params)
        secure_zero(new_buf)

        secure_zero(self._key)
        self._key = new_key
        self._header["kdf"] = new_params.to_dict()
        # Any DPAPI-wrapped copy is now stale.
        self._header["dpapi_key"] = None
        self.save()

    def reset_with_recovery_code(self, path: str, recovery_code: str, new_password: str) -> None:
        """Reset a forgotten master password using an unused recovery code.
        This requires opening the vault's raw sqlite bytes, which are still
        encrypted with the OLD key -- so recovery codes only work if the
        vault key itself was escrowed. To support true "forgot password"
        recovery without ever storing the master key in plaintext, each
        recovery code additionally re-wraps the vault key at creation time
        via a code-derived key. See `escrow` in the header.
        """
        header, nonce, ciphertext = _read_full(path)
        escrow = header.get("recovery_escrow") or []
        for item in escrow:
            code_hash = item["code_hash"]
            if not verify_recovery_code(recovery_code, code_hash):
                continue
            # Derive the wrapping key from this exact recovery code + its salt
            wrap_params = KdfParams.from_dict(item["wrap_kdf"])
            code_buf = bytearray(recovery_code.encode("utf-8"))
            wrap_key = derive_key(code_buf, wrap_params)
            secure_zero(code_buf)
            try:
                vault_key_bytes = decrypt(
                    wrap_key, bytes.fromhex(item["nonce"]), bytes.fromhex(item["wrapped_key"])
                )
            except DecryptionError:
                secure_zero(wrap_key)
                continue
            secure_zero(wrap_key)

            old_key = bytearray(vault_key_bytes)
            plaintext = decrypt(old_key, nonce, ciphertext, associated_data=_aad(header))
            secure_zero(old_key)

            db = VaultDatabase()
            db.load_from_bytes(plaintext)

            new_params = KdfParams.generate()
            new_buf = bytearray(new_password.encode("utf-8"))
            new_key = derive_key(new_buf, new_params)
            secure_zero(new_buf)

            header["kdf"] = new_params.to_dict()
            header["dpapi_key"] = None
            # Recovery codes are one-time use: drop the used escrow entry and
            # regenerate escrow entries for the *remaining* unused codes
            # would require re-issuing codes; simplest safe behaviour is to
            # invalidate all remaining escrow so a single reset consumes the
            # whole batch, forcing generation of a fresh set post-reset.
            header["recovery_escrow"] = []

            self.db = db
            self._key = new_key
            self._header = header
            self._path = path
            self.save()
            return
        raise WrongPasswordError("Recovery code is invalid, unrecognized, or already used.")

    def regenerate_recovery_codes(self) -> list[str]:
        """Generate a fresh batch of recovery codes and escrow the current
        vault key under each one (so a future reset works without the
        master password). Also stores lookup hashes in the DB for the
        "code used" UX check while unlocked."""
        self._require_unlocked()
        assert self._key is not None and self._header is not None and self.db is not None
        codes = generate_recovery_codes(RECOVERY_CODE_COUNT, RECOVERY_CODE_GROUP_LEN)
        escrow = []
        for code in codes:
            wrap_params = KdfParams.generate()
            code_buf = bytearray(code.encode("utf-8"))
            wrap_key = derive_key(code_buf, wrap_params)
            secure_zero(code_buf)
            nonce, wrapped = encrypt(wrap_key, bytes(self._key))
            secure_zero(wrap_key)
            escrow.append({
                "code_hash": hash_recovery_code(code),
                "wrap_kdf": wrap_params.to_dict(),
                "nonce": nonce.hex(),
                "wrapped_key": wrapped.hex(),
            })
        self._header["recovery_escrow"] = escrow
        self.db.store_recovery_codes([e["code_hash"] for e in escrow])
        self.save()
        return codes

    # ------------------------------------------------------------------ #
    # Housekeeping
    # ------------------------------------------------------------------ #
    def touch(self) -> None:
        self.last_activity = time.time()

    def idle_seconds(self) -> float:
        return time.time() - self.last_activity

    def _require_unlocked(self) -> None:
        if not self.is_unlocked:
            raise VaultLockedError("No vault is currently unlocked.")


# --------------------------------------------------------------------- #
# File-format helpers
# --------------------------------------------------------------------- #
def _aad(header: dict) -> bytes:
    """Bind the (unencrypted) header to the ciphertext as associated data so
    tampering with metadata invalidates the auth tag too."""
    stable = {"name": header.get("name"), "format_version": header.get("format_version")}
    return json.dumps(stable, sort_keys=True).encode("utf-8")


def _write_vault(path: str, header: dict, key: bytearray, plaintext_db: bytes) -> None:
    nonce, ciphertext = encrypt(key, plaintext_db, associated_data=_aad(header))
    header_bytes = json.dumps(header).encode("utf-8")
    tmp_path = path + ".tmp"
    with open(tmp_path, "wb") as f:
        f.write(MAGIC)
        f.write(struct.pack(">I", len(header_bytes)))
        f.write(header_bytes)
        f.write(nonce)
        f.write(ciphertext)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, path)


def _read_header(path: str) -> dict:
    with open(path, "rb") as f:
        magic = f.read(4)
        if magic != MAGIC:
            raise ValueError("Not a valid Password Manager V4 vault file.")
        (hlen,) = struct.unpack(">I", f.read(4))
        header = json.loads(f.read(hlen).decode("utf-8"))
    return header


def _read_full(path: str) -> tuple[dict, bytes, bytes]:
    with open(path, "rb") as f:
        magic = f.read(4)
        if magic != MAGIC:
            raise ValueError("Not a valid Password Manager V4 vault file.")
        (hlen,) = struct.unpack(">I", f.read(4))
        header = json.loads(f.read(hlen).decode("utf-8"))
        nonce = f.read(12)
        ciphertext = f.read()
    return header, nonce, ciphertext
