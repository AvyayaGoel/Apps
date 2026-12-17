from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIcon, QGuiApplication
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel, QLineEdit,
    QPushButton, QComboBox, QTextEdit, QCheckBox, QSpinBox, QMessageBox,
    QListWidget, QListWidgetItem, QWidget, QPlainTextEdit,
)

from constants import ICON_PATH, MISSING_INFO
from database import Entry
from password_generator import (
    GeneratorOptions, generate_password, strength_score, strength_label,
    PasswordValidator,
)
from vault_manager import VaultManager, VaultInfo


def _styled_button(text: str, obj_name: str = "") -> QPushButton:
    btn = QPushButton(text)
    if obj_name:
        btn.setObjectName(obj_name)
    return btn


class VaultPickerDialog(QDialog):
    """First screen: choose an existing vault to unlock, or create a new one."""

    def __init__(self, vaults: list[VaultInfo], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Password Manager V4")
        self.setWindowIcon(QIcon(ICON_PATH))
        self.setFixedSize(420, 480)
        self.selected_path: str | None = None
        self.create_new = False
        self.use_hello = False

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h2>Your Vaults</h2>"))

        self.list_widget = QListWidget()
        for v in vaults:
            item = QListWidgetItem(f"🔒  {v.name}" + ("  (Hello enabled)" if v.hello_enabled else ""))
            item.setData(Qt.ItemDataRole.UserRole, v)
            self.list_widget.addItem(item)
        self.list_widget.itemDoubleClicked.connect(self._open_selected)
        layout.addWidget(self.list_widget)

        btn_row = QHBoxLayout()
        open_btn = _styled_button("Open Vault", "PrimaryButton")
        open_btn.clicked.connect(self._open_selected)
        new_btn = _styled_button("+ New Vault")
        new_btn.clicked.connect(self._new_vault)
        btn_row.addWidget(open_btn)
        btn_row.addWidget(new_btn)
        layout.addLayout(btn_row)

    def _open_selected(self):
        item = self.list_widget.currentItem()
        if not item:
            QMessageBox.information(self, "Select a Vault", "Choose a vault first, or create a new one.")
            return
        info: VaultInfo = item.data(Qt.ItemDataRole.UserRole)
        self.selected_path = info.path
        self.create_new = False
        self.accept()

    def _new_vault(self):
        self.create_new = True
        self.accept()


class MasterPasswordFeedback(QWidget):
    """Live checklist shown under a master-password field."""

    def __init__(self, validator: PasswordValidator, target: QLineEdit, parent=None):
        super().__init__(parent)
        self.validator = validator
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        self.labels = {}
        rules = [
            ("length", f"At least {validator.rules['min_length']} characters"),
            ("uppercase", f"{validator.rules['min_uppercase']}+ uppercase letter"),
            ("lowercase", f"{validator.rules['min_lowercase']}+ lowercase letter"),
            ("digits", f"{validator.rules['min_digits']}+ digit"),
            ("special", f"{validator.rules['min_special']}+ special character"),
        ]
        for key, text in rules:
            lbl = QLabel(f"○ {text}")
            lbl.setStyleSheet("color: gray; font-size: 11px;")
            layout.addWidget(lbl)
            self.labels[key] = (lbl, text)
        target.textChanged.connect(lambda txt: self.refresh(txt))

    def refresh(self, text: str):
        checks = self.validator.rule_checks(text)
        for key, ok in checks.items():
            lbl, plain_text = self.labels[key]
            if ok:
                lbl.setText(f"✓ {plain_text}")
                lbl.setStyleSheet("color: #4CAF50; font-size: 11px;")
            else:
                lbl.setText(f"○ {plain_text}")
                lbl.setStyleSheet("color: gray; font-size: 11px;")


class CreateVaultDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Create New Vault")
        self.setFixedSize(420, 440)
        self.vault_name: str | None = None
        self.master_password: str | None = None

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("<h3>Create a New Vault</h3>"))

        form = QFormLayout()
        self.name_input = QLineEdit("Personal")
        form.addRow("Vault name:", self.name_input)
        layout.addLayout(form)

        layout.addWidget(QLabel("Master Password"))
        self.pwd_input = QLineEdit()
        self.pwd_input.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.pwd_input)

        layout.addWidget(QLabel("Confirm Master Password"))
        self.confirm_input = QLineEdit()
        self.confirm_input.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.confirm_input)

        show_cb = QCheckBox("Show password")
        show_cb.toggled.connect(self._toggle_visibility)
        layout.addWidget(show_cb)

        self.validator = PasswordValidator(is_master_password=True)
        layout.addWidget(MasterPasswordFeedback(self.validator, self.pwd_input))

        layout.addStretch()
        btn_row = QHBoxLayout()
        create_btn = _styled_button("Create Vault", "PrimaryButton")
        create_btn.clicked.connect(self._submit)
        cancel_btn = _styled_button("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(create_btn)
        btn_row.addWidget(cancel_btn)
        layout.addLayout(btn_row)

    def _toggle_visibility(self, checked):
        mode = QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        self.pwd_input.setEchoMode(mode)
        self.confirm_input.setEchoMode(mode)

    def _submit(self):
        name = self.name_input.text().strip()
        pwd = self.pwd_input.text()
        confirm = self.confirm_input.text()
        if not name:
            QMessageBox.warning(self, MISSING_INFO, "Please name your vault.")
            return
        ok, msg = self.validator.validate(pwd)
        if not ok:
            QMessageBox.warning(self, "Weak Master Password", msg)
            return
        if pwd != confirm:
            QMessageBox.warning(self, "Mismatch", "Passwords do not match.")
            return
        self.vault_name = name
        self.master_password = pwd
        self.accept()


class UnlockDialog(QDialog):
    def __init__(self, vault_name: str, hello_available: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Unlock '{vault_name}'")
        self.setFixedSize(360, 220)
        self.master_password: str | None = None
        self.use_hello = False

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"<h3>Unlock '{vault_name}'</h3>"))

        self.pwd_input = QLineEdit()
        self.pwd_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.pwd_input.setPlaceholderText("Master password")
        self.pwd_input.returnPressed.connect(self._submit_password)
        layout.addWidget(self.pwd_input)

        unlock_btn = _styled_button("Unlock", "PrimaryButton")
        unlock_btn.clicked.connect(self._submit_password)
        layout.addWidget(unlock_btn)

        if hello_available:
            hello_btn = _styled_button("Use Windows Hello")
            hello_btn.clicked.connect(self._submit_hello)
            layout.addWidget(hello_btn)

        layout.addStretch()

    def _submit_password(self):
        if not self.pwd_input.text():
            return
        self.master_password = self.pwd_input.text()
        self.accept()

    def _submit_hello(self):
        self.use_hello = True
        self.accept()


class RecoveryCodesDialog(QDialog):
    """Shown exactly once: the only time these codes are ever visible."""

    def __init__(self, codes: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Save Your Recovery Codes")
        self.setFixedSize(440, 480)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "<h3>Recovery Codes</h3>"
            "<p>Store these somewhere safe (password manager, printed copy, safe).<br>"
            "Each code can be used <b>once</b> to reset your master password if you "
            "forget it. They will <b>never</b> be shown again.</p>"
        ))

        self.text_area = QPlainTextEdit("\n".join(codes))
        self.text_area.setReadOnly(True)
        self.text_area.setStyleSheet("font-family: Consolas, monospace; font-size: 13px;")
        layout.addWidget(self.text_area)

        btn_row = QHBoxLayout()
        copy_btn = _styled_button("Copy All")
        copy_btn.clicked.connect(lambda: QGuiApplication.clipboard().setText("\n".join(codes)))
        btn_row.addWidget(copy_btn)
        layout.addLayout(btn_row)

        confirm_cb = QCheckBox("I have saved these recovery codes somewhere safe")
        layout.addWidget(confirm_cb)

        done_btn = _styled_button("Done", "PrimaryButton")
        done_btn.setEnabled(False)
        confirm_cb.toggled.connect(done_btn.setEnabled)
        done_btn.clicked.connect(self.accept)
        layout.addWidget(done_btn)


class GeneratorPanel(QWidget):
    """Live password generator controls + preview, usable standalone
    (embedded directly in a page) or wrapped in a dialog."""

    def __init__(self, parent=None, on_use=None, copy_toast=None):
        super().__init__(parent)
        self.on_use = on_use
        self._copy_toast = copy_toast

        layout = QVBoxLayout(self)

        self.result_display = QLineEdit()
        self.result_display.setReadOnly(True)
        self.result_display.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 16px; padding: 12px;"
        )
        layout.addWidget(self.result_display)

        self.strength_lbl = QLabel("")
        layout.addWidget(self.strength_lbl)

        form = QFormLayout()
        self.length_spin = QSpinBox()
        self.length_spin.setRange(6, 64)
        self.length_spin.setValue(16)
        self.length_spin.valueChanged.connect(self.generate)
        form.addRow("Length:", self.length_spin)
        layout.addLayout(form)

        self.upper_cb = QCheckBox("Uppercase (A-Z)")
        self.upper_cb.setChecked(True)
        self.lower_cb = QCheckBox("Lowercase (a-z)")
        self.lower_cb.setChecked(True)
        self.digits_cb = QCheckBox("Digits (0-9)")
        self.digits_cb.setChecked(True)
        self.symbols_cb = QCheckBox("Symbols (!@#$...)")
        self.symbols_cb.setChecked(True)
        self.ambiguous_cb = QCheckBox("Exclude ambiguous characters (l, 1, I, O, 0)")
        self.ambiguous_cb.setChecked(True)
        for cb in (self.upper_cb, self.lower_cb, self.digits_cb, self.symbols_cb, self.ambiguous_cb):
            cb.toggled.connect(self.generate)
            layout.addWidget(cb)

        btn_row = QHBoxLayout()
        gen_btn = _styled_button("Generate New", "PrimaryButton")
        gen_btn.clicked.connect(self.generate)
        copy_btn = _styled_button("Copy")
        copy_btn.clicked.connect(self._copy)
        btn_row.addWidget(gen_btn)
        btn_row.addWidget(copy_btn)
        layout.addLayout(btn_row)

        if on_use:
            use_btn = _styled_button("Use This Password", "PrimaryButton")
            use_btn.clicked.connect(self._use)
            layout.addWidget(use_btn)

        layout.addStretch()
        self.generate()

    def generate(self):
        opts = GeneratorOptions(
            length=self.length_spin.value(),
            use_upper=self.upper_cb.isChecked(),
            use_lower=self.lower_cb.isChecked(),
            use_digits=self.digits_cb.isChecked(),
            use_symbols=self.symbols_cb.isChecked(),
            exclude_ambiguous=self.ambiguous_cb.isChecked(),
        )
        try:
            pwd = generate_password(opts)
        except ValueError as exc:
            QMessageBox.warning(self, "Generator", str(exc))
            return
        self.result_display.setText(pwd)
        score = strength_score(pwd)
        label, color = strength_label(score)
        self.strength_lbl.setText(f"Strength: {label}  ({score}/100)")
        self.strength_lbl.setStyleSheet(f"color: {color}; font-weight: 600;")

    def _copy(self):
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.result_display.text())
        if self._copy_toast:
            self._copy_toast("Copied password!")

    def _use(self):
        if self.on_use:
            self.on_use(self.result_display.text())


class GeneratorDialog(QDialog):
    """Popup wrapper around GeneratorPanel, for use from other dialogs
    (e.g. the 'Generate' button on the Add/Edit Entry form)."""

    def __init__(self, parent=None, on_use=None):
        super().__init__(parent)
        self.setWindowTitle("Password Generator")
        self.setFixedSize(380, 460)

        layout = QVBoxLayout(self)
        self.panel = GeneratorPanel(self, on_use=self._wrap_use(on_use))
        layout.addWidget(self.panel)

        close_btn = _styled_button("Close")
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn)

    def _wrap_use(self, on_use):
        if not on_use:
            return None

        def _handler(password: str):
            on_use(password)
            self.accept()

        return _handler


class EntryDialog(QDialog):
    """Add / edit an entry, with inline generator + live strength meter."""

    def __init__(self, categories: list[str], entry: Entry | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit Entry" if entry else "Add Entry")
        self.setFixedSize(420, 520)
        self.entry = entry
        self.result_entry: Entry | None = None

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.site_input = QLineEdit(entry.site if entry else "")
        form.addRow("Site:", self.site_input)

        self.username_input = QLineEdit(entry.username if entry else "")
        form.addRow("Username:", self.username_input)

        self.email_input = QLineEdit(entry.email if entry else "")
        form.addRow("Email:", self.email_input)

        pwd_row = QHBoxLayout()
        self.password_input = QLineEdit(entry.password if entry else "")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        gen_btn = QPushButton("Generate")
        gen_btn.clicked.connect(self._open_generator)
        pwd_row.addWidget(self.password_input)
        pwd_row.addWidget(gen_btn)
        form.addRow("Password:", pwd_row)

        self.strength_lbl = QLabel("")
        form.addRow("", self.strength_lbl)
        self.password_input.textChanged.connect(self._update_strength)

        self.category_input = QComboBox()
        self.category_input.setEditable(True)
        self.category_input.addItems(categories or ["General"])
        if entry:
            self.category_input.setCurrentText(entry.category)
        form.addRow("Category:", self.category_input)

        self.notes_input = QTextEdit(entry.notes if entry else "")
        self.notes_input.setFixedHeight(80)
        form.addRow("Notes:", self.notes_input)

        self.favorite_cb = QCheckBox("Mark as favorite")
        self.favorite_cb.setChecked(entry.favorite if entry else False)
        form.addRow("", self.favorite_cb)

        layout.addLayout(form)
        layout.addStretch()

        btn_row = QHBoxLayout()
        save_btn = _styled_button("Save", "PrimaryButton")
        save_btn.clicked.connect(self._submit)
        cancel_btn = _styled_button("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(save_btn)
        btn_row.addWidget(cancel_btn)
        layout.addLayout(btn_row)

        self._update_strength()

    def _open_generator(self):
        dlg = GeneratorDialog(self, on_use=self.password_input.setText)
        dlg.exec()

    def _update_strength(self):
        score = strength_score(self.password_input.text())
        label, color = strength_label(score)
        self.strength_lbl.setText(f"Strength: {label}")
        self.strength_lbl.setStyleSheet(f"color: {color}; font-weight: 600; font-size: 11px;")

    def _submit(self):
        site = self.site_input.text().strip()
        if not site:
            QMessageBox.warning(self, MISSING_INFO, "Site name is required.")
            return
        password = self.password_input.text()
        e = self.entry or Entry(id=None, site=site)
        e.site = site
        e.username = self.username_input.text().strip()
        e.email = self.email_input.text().strip()
        e.password = password
        e.category = self.category_input.currentText().strip() or "General"
        e.notes = self.notes_input.toPlainText()
        e.favorite = self.favorite_cb.isChecked()
        e.strength_score = strength_score(password)
        self.result_entry = e
        self.accept()


class SettingsDialog(QDialog):
    def __init__(self, manager: VaultManager, current_theme: str, auto_lock_enabled: bool,
                 auto_lock_minutes: int, hello_available: bool, hello_enabled: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setFixedSize(420, 480)
        self.manager = manager
        self.hello_available = hello_available

        self.new_theme = current_theme
        self.new_auto_lock_enabled = auto_lock_enabled
        self.new_auto_lock_minutes = auto_lock_minutes
        self.toggle_hello: bool | None = None  # None = no change
        self.change_password_requested = False
        self.regenerate_codes_requested = False

        layout = QVBoxLayout(self)

        theme_cb = QCheckBox("Dark theme")
        theme_cb.setChecked(current_theme == "dark")
        theme_cb.toggled.connect(lambda c: setattr(self, "new_theme", "dark" if c else "light"))
        layout.addWidget(theme_cb)

        lock_cb = QCheckBox("Enable auto-lock")
        lock_cb.setChecked(auto_lock_enabled)
        lock_cb.toggled.connect(lambda c: setattr(self, "new_auto_lock_enabled", c))
        layout.addWidget(lock_cb)

        minutes_row = QHBoxLayout()
        minutes_row.addWidget(QLabel("Lock after (minutes):"))
        minutes_spin = QSpinBox()
        minutes_spin.setRange(1, 60)
        minutes_spin.setValue(auto_lock_minutes)
        minutes_spin.valueChanged.connect(lambda v: setattr(self, "new_auto_lock_minutes", v))
        minutes_row.addWidget(minutes_spin)
        layout.addLayout(minutes_row)

        if hello_available:
            hello_cb = QCheckBox("Unlock with Windows Hello")
            hello_cb.setChecked(hello_enabled)
            hello_cb.toggled.connect(lambda c: setattr(self, "toggle_hello", c))
            layout.addWidget(hello_cb)
        else:
            layout.addWidget(QLabel("Windows Hello is not available on this device."))

        change_pwd_btn = _styled_button("Change Master Password")
        change_pwd_btn.clicked.connect(self._request_change_password)
        layout.addWidget(change_pwd_btn)

        regen_btn = _styled_button("Regenerate Recovery Codes")
        regen_btn.clicked.connect(self._request_regenerate_codes)
        layout.addWidget(regen_btn)

        layout.addStretch()
        btn_row = QHBoxLayout()
        save_btn = _styled_button("Save", "PrimaryButton")
        save_btn.clicked.connect(self.accept)
        close_btn = _styled_button("Close")
        close_btn.clicked.connect(self.reject)
        btn_row.addWidget(save_btn)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

    def _request_change_password(self):
        self.change_password_requested = True
        self.accept()

    def _request_regenerate_codes(self):
        self.regenerate_codes_requested = True
        self.accept()


class ChangeMasterPasswordDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Change Master Password")
        self.setFixedSize(380, 380)
        self.current_password: str | None = None
        self.new_password: str | None = None

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Current master password:"))
        self.current_input = QLineEdit()
        self.current_input.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.current_input)

        layout.addWidget(QLabel("New master password:"))
        self.new_input = QLineEdit()
        self.new_input.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.new_input)

        layout.addWidget(QLabel("Confirm new password:"))
        self.confirm_input = QLineEdit()
        self.confirm_input.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.confirm_input)

        self.validator = PasswordValidator(is_master_password=True)
        layout.addWidget(MasterPasswordFeedback(self.validator, self.new_input))

        layout.addStretch()
        btn_row = QHBoxLayout()
        save_btn = _styled_button("Save", "PrimaryButton")
        save_btn.clicked.connect(self._submit)
        cancel_btn = _styled_button("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(save_btn)
        btn_row.addWidget(cancel_btn)
        layout.addLayout(btn_row)

    def _submit(self):
        ok, msg = self.validator.validate(self.new_input.text())
        if not ok:
            QMessageBox.warning(self, "Weak Password", msg)
            return
        if self.new_input.text() != self.confirm_input.text():
            QMessageBox.warning(self, "Mismatch", "New passwords do not match.")
            return
        self.current_password = self.current_input.text()
        self.new_password = self.new_input.text()
        self.accept()


class RecoverAccountDialog(QDialog):
    """Forgot-password flow: recovery code + new master password."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Reset Master Password")
        self.setFixedSize(380, 340)
        self.recovery_code: str | None = None
        self.new_password: str | None = None

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Enter one of your unused recovery codes:"))
        self.code_input = QLineEdit()
        self.code_input.setPlaceholderText("XXXXX-XXXXX-XXXXX-XXXXX")
        layout.addWidget(self.code_input)

        layout.addWidget(QLabel("New master password:"))
        self.new_input = QLineEdit()
        self.new_input.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.new_input)

        layout.addWidget(QLabel("Confirm new password:"))
        self.confirm_input = QLineEdit()
        self.confirm_input.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.confirm_input)

        self.validator = PasswordValidator(is_master_password=True)
        layout.addWidget(MasterPasswordFeedback(self.validator, self.new_input))

        layout.addStretch()
        btn_row = QHBoxLayout()
        submit_btn = _styled_button("Reset Password", "PrimaryButton")
        submit_btn.clicked.connect(self._submit)
        cancel_btn = _styled_button("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(submit_btn)
        btn_row.addWidget(cancel_btn)
        layout.addLayout(btn_row)

    def _submit(self):
        if not self.code_input.text().strip():
            QMessageBox.warning(self, MISSING_INFO, "Enter a recovery code.")
            return
        ok, msg = self.validator.validate(self.new_input.text())
        if not ok:
            QMessageBox.warning(self, "Weak Password", msg)
            return
        if self.new_input.text() != self.confirm_input.text():
            QMessageBox.warning(self, "Mismatch", "Passwords do not match.")
            return
        self.recovery_code = self.code_input.text().strip()
        self.new_password = self.new_input.text()
        self.accept()
