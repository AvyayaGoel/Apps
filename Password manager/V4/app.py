"""
Password Manager V4 — entry point.

Flow:
  1. List existing vaults (or prompt to create the first one).
  2. Unlock via master password or Windows Hello.
  3. Launch the main window.
"""
from __future__ import annotations

import logging
import sys

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication, QMessageBox

from constants import ICON_PATH
from dialogs import (
    VaultPickerDialog, CreateVaultDialog, UnlockDialog, RecoveryCodesDialog,
    RecoverAccountDialog,
)
from main_window import MainWindow
from vault_manager import VaultInfo, VaultManager, WrongPasswordError, HELLO_SUPPORTED, is_windows_hello_available

logging.basicConfig(level=logging.DEBUG, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


def run() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)
    app.setWindowIcon(QIcon(ICON_PATH))

    manager = VaultManager()
    hello_available = HELLO_SUPPORTED and is_windows_hello_available()

    if not _select_and_unlock_vault(manager, hello_available):
        return 0

    window = MainWindow(manager, hello_available)
    window.show()
    return app.exec()


def _select_and_unlock_vault(manager: VaultManager, hello_available: bool) -> bool | None:
    """Top-level loop: pick a vault (or create one), then unlock it.
    Returns True once `manager` holds an unlocked vault."""
    while True:
        vaults = VaultManager.list_vaults()
        picker = VaultPickerDialog(vaults)
        if not picker.exec():
            return False

        if picker.create_new:
            if _create_new_vault(manager):
                return True
            continue

        if picker.selected_path is None:
            continue

        if _unlock_existing_vault(manager, picker.selected_path, vaults, hello_available):
            return True


def _create_new_vault(manager: VaultManager) -> bool:
    create_dlg = CreateVaultDialog()
    if not create_dlg.exec():
        return False
    if not create_dlg.vault_name or not create_dlg.master_password:
        return False  # dialog was accepted without valid input; treat as cancel

    try:
        codes = manager.create_vault(create_dlg.vault_name, create_dlg.master_password)
    except FileExistsError as exc:
        QMessageBox.warning(None, "Error", str(exc))
        return False

    RecoveryCodesDialog(codes).exec()
    return True


def _unlock_existing_vault(
        manager: VaultManager, path: str, vaults: list[VaultInfo], hello_available: bool
) -> bool:
    vault_name = next((v.name for v in vaults if v.path == path), path)

    while True:
        unlock_dlg = UnlockDialog(vault_name, hello_available)
        if not unlock_dlg.exec():
            return False  # user backed out to the vault picker

        try:
            _perform_unlock(manager, path, unlock_dlg)
            return True
        except WrongPasswordError as exc:
            if _offer_retry_or_recovery(manager, path, exc):
                return manager.is_unlocked
            # otherwise: loop and prompt for the password again
        except Exception as exc:
            logger.exception("Unlock failed")
            QMessageBox.critical(None, "Error", f"Could not unlock vault: {exc}")
            return False


def _perform_unlock(manager: VaultManager, path: str, unlock_dlg: UnlockDialog) -> None:
    if unlock_dlg.use_hello:
        manager.unlock_with_hello(path, int(unlock_dlg.winId()))
        return
    if not unlock_dlg.master_password:
        raise WrongPasswordError("No master password was entered.")
    manager.unlock(path, unlock_dlg.master_password)


def _offer_retry_or_recovery(manager: VaultManager, path: str, exc: WrongPasswordError) -> bool:
    """Returns True if the caller should stop looping (either a recovery
    attempt just ran, successful or not)."""
    retry = QMessageBox.question(
        None, "Unlock Failed",
        f"{exc}\n\nTry again? (Choose No to reset via recovery code)",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
    )
    if retry != QMessageBox.StandardButton.No:
        return False  # let the caller prompt for the password again

    _attempt_recovery(manager, path)
    return True


def _attempt_recovery(manager: VaultManager, path: str) -> None:
    dlg = RecoverAccountDialog()
    if not dlg.exec():
        return
    if not dlg.recovery_code or not dlg.new_password:
        return

    try:
        manager.reset_with_recovery_code(path, dlg.recovery_code, dlg.new_password)
        QMessageBox.information(
            None, "Success",
            "Master password has been reset. Please generate new recovery codes in Settings.",
        )
    except WrongPasswordError as exc:
        QMessageBox.warning(None, "Recovery Failed", str(exc))


if __name__ == "__main__":
    sys.exit(run())
