"""
Cryptographic primitives for Password Manager V4.

Design:
  - Key derivation: Argon2id (memory-hard, side-channel resistant variant of
    Argon2), via the `argon2-cffi` library's low-level bindings.
  - Encryption: AES-256-GCM (authenticated encryption -> tamper detection),
    via the `cryptography` library.
  - Secret material is held in `bytearray` (mutable) wherever practical so it
    can be zeroed as soon as it's no longer needed. CPython strings are
    immutable and cannot be reliably wiped; passwords are read from Qt as str
    but converted to bytearray immediately and the str reference dropped.

Note: true "unrecoverable" memory wiping is not guaranteed by a garbage
collected runtime (copies can exist, the GC can move/retain data, and the OS
can page memory to disk). This module implements best-effort wiping, which is
standard practice for Python-based secret handling and significantly reduces
the exposure window compared to doing nothing.
"""
from __future__ import annotations

import base64
import secrets
from dataclasses import dataclass

from argon2.low_level import hash_secret_raw, Type
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from constants import (
    ARGON2_TIME_COST,
    ARGON2_MEMORY_COST_KIB,
    ARGON2_PARALLELISM,
    ARGON2_HASH_LEN,
    ARGON2_SALT_LEN,
    AES_NONCE_LEN,
)


class DecryptionError(Exception):
    """Raised when authenticated decryption fails (wrong key or tampering)."""


def secure_zero(buf: bytearray) -> None:
    """Best-effort in-place zeroing of a mutable byte buffer."""
    if buf is None:
        return
    for i in range(len(buf)):
        buf[i] = 0


@dataclass
class KdfParams:
    salt: bytes
    time_cost: int = ARGON2_TIME_COST
    memory_cost_kib: int = ARGON2_MEMORY_COST_KIB
    parallelism: int = ARGON2_PARALLELISM
    hash_len: int = ARGON2_HASH_LEN

    def to_dict(self) -> dict:
        return {
            "salt": base64.b64encode(self.salt).decode("ascii"),
            "time_cost": self.time_cost,
            "memory_cost_kib": self.memory_cost_kib,
            "parallelism": self.parallelism,
            "hash_len": self.hash_len,
        }

    @staticmethod
    def from_dict(d: dict) -> "KdfParams":
        return KdfParams(
            salt=base64.b64decode(d["salt"]),
            time_cost=d["time_cost"],
            memory_cost_kib=d["memory_cost_kib"],
            parallelism=d["parallelism"],
            hash_len=d["hash_len"],
        )

    @staticmethod
    def generate() -> "KdfParams":
        return KdfParams(salt=secrets.token_bytes(ARGON2_SALT_LEN))


def derive_key(password: bytearray, params: KdfParams) -> bytearray:
    """Derive a symmetric key from a master password using Argon2id."""
    raw = hash_secret_raw(
        secret=bytes(password),
        salt=params.salt,
        time_cost=params.time_cost,
        memory_cost=params.memory_cost_kib,
        parallelism=params.parallelism,
        hash_len=params.hash_len,
        type=Type.ID,  # Argon2id
    )
    return bytearray(raw)


def encrypt(key: bytearray, plaintext: bytes, associated_data: bytes = b"") -> tuple[bytes, bytes]:
    """AES-256-GCM encrypt. Returns (nonce, ciphertext_with_tag)."""
    nonce = secrets.token_bytes(AES_NONCE_LEN)
    aead = AESGCM(bytes(key))
    ct = aead.encrypt(nonce, plaintext, associated_data)
    return nonce, ct


def decrypt(key: bytearray, nonce: bytes, ciphertext: bytes, associated_data: bytes = b"") -> bytes:
    """AES-256-GCM decrypt + verify. Raises DecryptionError on tamper/wrong key."""
    aead = AESGCM(bytes(key))
    try:
        return aead.decrypt(nonce, ciphertext, associated_data)
    except InvalidTag as exc:
        raise DecryptionError("Failed to decrypt vault: wrong password or corrupted/tampered file.") from exc


def hash_recovery_code(code: str) -> str:
    """One-way hash of a recovery code for storage (Argon2id, fixed light params)."""
    params = KdfParams(
        salt=secrets.token_bytes(ARGON2_SALT_LEN),
        time_cost=2,
        memory_cost_kib=64 * 1024,
        parallelism=2,
        hash_len=32,
    )
    digest = hash_secret_raw(
        secret=code.encode("utf-8"),
        salt=params.salt,
        time_cost=params.time_cost,
        memory_cost=params.memory_cost_kib,
        parallelism=params.parallelism,
        hash_len=params.hash_len,
        type=Type.ID,
    )
    return base64.b64encode(params.salt).decode() + ":" + base64.b64encode(digest).decode()


def verify_recovery_code(code: str, stored: str) -> bool:
    try:
        salt_b64, digest_b64 = stored.split(":")
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
    except (ValueError, TypeError):
        return False
    digest = hash_secret_raw(
        secret=code.encode("utf-8"),
        salt=salt,
        time_cost=2,
        memory_cost=64 * 1024,
        parallelism=2,
        hash_len=32,
        type=Type.ID,
    )
    return secrets.compare_digest(digest, expected)


def generate_recovery_codes(count: int, group_len: int) -> list[str]:
    """Generate human-friendly, high-entropy recovery codes like ABCDE-FGHIJ-..."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no ambiguous chars
    codes = []
    for _ in range(count):
        raw = "".join(secrets.choice(alphabet) for _ in range(group_len * 4))
        grouped = "-".join(raw[i:i + group_len] for i in range(0, len(raw), group_len))
        codes.append(grouped)
    return codes
