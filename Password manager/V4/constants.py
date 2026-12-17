"""
Central constants, paths and tunables for Password Manager V4.
"""
import os
import sys

APP_NAME = "PasswordManagerV4"

if sys.platform == "win32":
    _base: str = os.environ.get("APPDATA", os.path.expanduser("~"))
else:
    _base = os.path.join(os.path.expanduser("~"), ".local", "share")

APP_DATA_DIR: str = os.path.join(_base, APP_NAME)
VAULTS_DIR: str = os.path.join(APP_DATA_DIR, "vaults")
BACKUPS_DIR: str = os.path.join(APP_DATA_DIR, "backups")
CONFIG_FILE: str = os.path.join(APP_DATA_DIR, "app_settings.json")
LOG_FILE: str = os.path.join(APP_DATA_DIR, "app.log")

for _d in (APP_DATA_DIR, VAULTS_DIR, BACKUPS_DIR):
    os.makedirs(_d, exist_ok=True)

# ---------------------------------------------------------------------------
# Crypto tunables
# ---------------------------------------------------------------------------
# Argon2id parameters (memory-hard KDF). Tuned for ~300-600ms on modern HW.
ARGON2_TIME_COST = 4
ARGON2_MEMORY_COST_KIB = 256 * 1024  # 256 MiB
ARGON2_PARALLELISM = 2
ARGON2_HASH_LEN = 32  # 256-bit key for AES-256-GCM
ARGON2_SALT_LEN = 16

AES_NONCE_LEN = 12  # 96-bit nonce recommended for AES-GCM

VAULT_FILE_EXT = ".pmv"  # Password Manager Vault
VAULT_FORMAT_VERSION = 1

RECOVERY_CODE_COUNT = 10
RECOVERY_CODE_GROUP_LEN = 5  # e.g. XXXXX-XXXXX-XXXXX-XXXXX

BACKUP_ROTATION_KEEP = 5  # keep last N backups per vault

TRASH_AUTO_PURGE_DAYS = 30

# ---------------------------------------------------------------------------
# Password policy
# ---------------------------------------------------------------------------
PASSWORD_CONSTANTS = {
    "min_length": 8,
    "max_length": 128,
    "min_uppercase": 1,
    "min_lowercase": 1,
    "min_digits": 1,
    "min_special": 1,
}

MASTER_PASSWORD_CONSTANTS = {
    "min_length": 12,
    "max_length": 128,
    "min_uppercase": 2,
    "min_lowercase": 2,
    "min_digits": 2,
    "min_special": 2,
}

WEAK_PASSWORDS = {
    "password", "12345678", "qwerty123", "admin123", "password123",
    "letmein", "welcome", "monkey", "dragon", "football",
    "iloveyou", "123456789", "abc123", "password1",
}

WEAK_MASTER_PASSWORDS = {
    "masterpassword", "adminpassword", "rootpassword", "password1234",
    "master123", "admin1234", "root123", "superpassword",
    "mypassword123", "passwordmaster", "securepassword", "strongpassword",
}

COMMON_WORDS = {"password", "master", "admin", "user", "login", "secure"}

AMBIGUOUS_CHARS = "Il1O0"
MISSING_INFO = "Missing Information"


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------
def resource_path(name: str) -> str:
    """Resolve a bundled resource path, working both in dev and PyInstaller
    (onedir/onefile). Assets sit flat next to the .py files / the exe, so
    they only need to be added once via `--add-data`."""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, name)


ICON_PATH = resource_path("icon.png")

DEFAULT_AUTO_LOCK_MINUTES = 5
DEFAULT_THEME = "dark"

NAV_ITEMS = [
    ("dashboard", "Dashboard"),
    ("vault", "Vault"),
    ("add_entry", "Add Entry"),
    ("generator", "Generator"),
    ("trash", "Trash"),
    ("settings", "Settings"),
]
