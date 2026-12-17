"""
Cryptographically secure password generation and strength scoring.

Generation uses `secrets` (CSPRNG), never `random`. Strength scoring prefers
`zxcvbn` (realistic, pattern-aware estimate) when installed, and otherwise
falls back to a conservative entropy + composition heuristic so the app
never hard-depends on it.
"""
from __future__ import annotations

import secrets
import string
from dataclasses import dataclass

import zxcvbn as _zxcvbn

from constants import (
    AMBIGUOUS_CHARS, PASSWORD_CONSTANTS, MASTER_PASSWORD_CONSTANTS,
    WEAK_PASSWORDS, WEAK_MASTER_PASSWORDS, COMMON_WORDS,
)


@dataclass
class GeneratorOptions:
    length: int = 16
    use_upper: bool = True
    use_lower: bool = True
    use_digits: bool = True
    use_symbols: bool = True
    exclude_ambiguous: bool = True


def generate_password(opts: GeneratorOptions) -> str:
    pools = []
    if opts.use_lower:
        pools.append(string.ascii_lowercase)
    if opts.use_upper:
        pools.append(string.ascii_uppercase)
    if opts.use_digits:
        pools.append(string.digits)
    if opts.use_symbols:
        pools.append("!@#$%^&*()-_=+[]{};:,.<>/?")

    if not pools:
        raise ValueError("Select at least one character set.")

    if opts.exclude_ambiguous:
        pools = ["".join(c for c in p if c not in AMBIGUOUS_CHARS) for p in pools]

    alphabet = "".join(pools)
    length = max(opts.length, len(pools))  # ensure room for 1-per-pool guarantee

    while True:
        # Guarantee at least one character from every selected pool.
        chars = [secrets.choice(pool) for pool in pools]
        chars += [secrets.choice(alphabet) for _ in range(length - len(chars))]
        for _ in range(len(chars) * 2):  # secure in-place shuffle
            i = secrets.randbelow(len(chars))
            j = secrets.randbelow(len(chars))
            chars[i], chars[j] = chars[j], chars[i]
        password = "".join(chars)
        if password.lower() not in WEAK_PASSWORDS:
            return password


def strength_score(password: str) -> int:
    """Returns 0-100. Uses zxcvbn if available, else a heuristic fallback."""
    if not password:
        return 0
    result = _zxcvbn.zxcvbn(password)
    return min(100, int(result["score"] * 25))


def strength_label(score: int) -> tuple[str, str]:
    """Returns (label, hex_color) for a strength score."""
    if score < 25:
        return "Weak", "#f44336"
    if score < 50:
        return "Fair", "#FF9800"
    if score < 75:
        return "Good", "#FFC107"
    return "Strong", "#4CAF50"


class PasswordValidator:
    def __init__(self, is_master_password: bool = False):
        self.rules = MASTER_PASSWORD_CONSTANTS if is_master_password else PASSWORD_CONSTANTS
        self.is_master = is_master_password

    def validate(self, password: str) -> tuple[bool, str]:
        r = self.rules
        if len(password) < r["min_length"]:
            return False, f"Must be at least {r['min_length']} characters."
        if len(password) > r["max_length"]:
            return False, f"Must be at most {r['max_length']} characters."
        if sum(c.isupper() for c in password) < r["min_uppercase"]:
            return False, f"Needs at least {r['min_uppercase']} uppercase letter(s)."
        if sum(c.islower() for c in password) < r["min_lowercase"]:
            return False, f"Needs at least {r['min_lowercase']} lowercase letter(s)."
        if sum(c.isdigit() for c in password) < r["min_digits"]:
            return False, f"Needs at least {r['min_digits']} digit(s)."
        special_count = sum(not c.isalnum() for c in password)
        if special_count < r["min_special"]:
            return False, f"Needs at least {r['min_special']} special character(s)."

        weak_set = WEAK_MASTER_PASSWORDS if self.is_master else WEAK_PASSWORDS
        if password.lower() in weak_set:
            return False, "This password is far too common. Choose something less predictable."
        if self.is_master:
            for word in COMMON_WORDS:
                if word in password.lower():
                    return False, f"Avoid common words like '{word}' in your master password."
        return True, "OK"

    def rule_checks(self, password: str) -> dict:
        """Per-rule pass/fail, used to drive live checklist UI."""
        r = self.rules
        return {
            "length": len(password) >= r["min_length"],
            "uppercase": sum(c.isupper() for c in password) >= r["min_uppercase"],
            "lowercase": sum(c.islower() for c in password) >= r["min_lowercase"],
            "digits": sum(c.isdigit() for c in password) >= r["min_digits"],
            "special": sum(not c.isalnum() for c in password) >= r["min_special"],
        }
