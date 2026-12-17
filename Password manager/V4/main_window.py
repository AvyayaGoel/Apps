from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject, QTimer
from PyQt6.QtGui import QCloseEvent, QIcon, QGuiApplication, QAction
from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QGridLayout, QStackedWidget, QMessageBox,
    QSystemTrayIcon, QMenu, QFrame,
)

from constants import NAV_ITEMS, ICON_PATH, DEFAULT_AUTO_LOCK_MINUTES, TRASH_AUTO_PURGE_DAYS
from database import Entry, VaultDatabase
from dialogs import (
    EntryDialog, GeneratorPanel, SettingsDialog, ChangeMasterPasswordDialog,
    RecoveryCodesDialog,
)
from theme import build_stylesheet
from vault_manager import VaultManager, WrongPasswordError, VaultLockedError
from widgets import SidebarButton, FilterChip, Toast, EntryCard

NAV_ICONS = {
    "dashboard": "🏠", "vault": "🗄", "add_entry": "➕",
    "generator": "🎲", "trash": "🗑", "settings": "⚙",
}


class MainWindow(QMainWindow):
    def __init__(self, manager: VaultManager, hello_available: bool):
        super().__init__()
        self.manager = manager
        self.hello_available = hello_available
        self.theme = "dark"
        self.sidebar_expanded = True
        self.search_text = ""
        self.active_filter = "all"
        self._page_index: dict[str, int] = {}

        self.setWindowTitle(f"Password Manager V4 — {manager.current_name}")
        self.setWindowIcon(QIcon(ICON_PATH))
        self.resize(1080, 680)

        self._build_ui()
        self._build_tray()
        self.apply_theme()
        self.show_page("dashboard")

        self.auto_lock_enabled = True
        self.auto_lock_minutes = DEFAULT_AUTO_LOCK_MINUTES
        self._idle_timer = QTimer(self)
        self._idle_timer.timeout.connect(self._check_idle)
        self._idle_timer.start(5000)

        app_instance = QGuiApplication.instance()
        if app_instance is not None:
            app_instance.installEventFilter(self)

        self._db().purge_old_trash(TRASH_AUTO_PURGE_DAYS)

    # ------------------------------------------------------------------ #
    # Vault DB access helper
    # ------------------------------------------------------------------ #
    def _db(self) -> VaultDatabase:
        """`manager.db` is Optional at the type level (it's None before any
        vault is unlocked), but MainWindow only ever exists after a
        successful unlock. Centralize that guarantee in one place instead
        of asserting at every call site."""
        db = self.manager.db
        if db is None:
            raise VaultLockedError("No vault is currently unlocked.")
        return db

    # ------------------------------------------------------------------ #
    # UI construction
    # ------------------------------------------------------------------ #
    def _build_ui(self):
        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.sidebar = QWidget()
        self.sidebar.setObjectName("Sidebar")
        self.sidebar.setFixedWidth(210)
        side_layout = QVBoxLayout(self.sidebar)
        side_layout.setContentsMargins(10, 16, 10, 16)

        collapse_btn = QPushButton("☰")
        collapse_btn.setFixedWidth(36)
        collapse_btn.clicked.connect(self._toggle_sidebar)
        side_layout.addWidget(collapse_btn)

        self.nav_buttons: dict[str, SidebarButton] = {}
        for key, label in NAV_ITEMS:
            btn = SidebarButton(key, label, NAV_ICONS.get(key, "•"))
            btn.clicked.connect(lambda _, k=key: self.show_page(k))
            side_layout.addWidget(btn)
            self.nav_buttons[key] = btn
        side_layout.addStretch()

        lock_btn = QPushButton("🔒 Lock Now")
        lock_btn.clicked.connect(self.lock_now)
        side_layout.addWidget(lock_btn)

        root.addWidget(self.sidebar)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        pages = [
            ("dashboard", self._build_dashboard_page()),
            ("vault", self._build_vault_page()),
            ("add_entry", self._build_add_entry_page()),
            ("generator", self._build_generator_page()),
            ("trash", self._build_trash_page()),
            ("settings", self._build_settings_page()),
        ]
        for key, page in pages:
            self.stack.addWidget(page)
            self._page_index[key] = self.stack.indexOf(page)
        self.page_vault = pages[1][1]

        self.setCentralWidget(central)

    def _build_dashboard_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("<h2>Dashboard</h2>"))

        self.dashboard_stats = QLabel("")
        self.dashboard_stats.setWordWrap(True)
        layout.addWidget(self.dashboard_stats)

        quick_row = QHBoxLayout()
        add_btn = QPushButton("+ Add Entry")
        add_btn.setObjectName("PrimaryButton")
        add_btn.clicked.connect(self.open_add_entry_dialog)
        gen_btn = QPushButton("🎲 Generate Password")
        gen_btn.clicked.connect(lambda: self.show_page("generator"))
        vault_btn = QPushButton("🗄 Open Vault")
        vault_btn.clicked.connect(lambda: self.show_page("vault"))
        for w in (add_btn, gen_btn, vault_btn):
            quick_row.addWidget(w)
        layout.addLayout(quick_row)

        layout.addWidget(QLabel("<h3>Recently Updated</h3>"))
        self.dashboard_recent_container = QWidget()
        self.dashboard_recent_layout = QVBoxLayout(self.dashboard_recent_container)
        self.dashboard_recent_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.dashboard_recent_container)

        layout.addStretch()
        return page

    def _build_vault_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)

        top_row = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search your vault…")
        self.search_input.textChanged.connect(self._on_search_changed)
        top_row.addWidget(self.search_input)

        add_btn = QPushButton("+ Add Entry")
        add_btn.setObjectName("PrimaryButton")
        add_btn.clicked.connect(self.open_add_entry_dialog)
        top_row.addWidget(add_btn)
        layout.addLayout(top_row)

        chip_row = QHBoxLayout()
        self.chips: dict[str, FilterChip] = {}
        for key, label in [("all", "All"), ("favorites", "Favorites"), ("weak", "Weak Passwords")]:
            chip = FilterChip(key, label)
            chip.clicked.connect(lambda _, k=key: self._set_filter(k))
            chip_row.addWidget(chip)
            self.chips[key] = chip
        chip_row.addStretch()
        layout.addLayout(chip_row)

        self.grid_scroll = QScrollArea()
        self.grid_scroll.setWidgetResizable(True)
        self.grid_container = QWidget()
        self.grid_layout = QGridLayout(self.grid_container)
        self.grid_layout.setSpacing(14)
        self.grid_scroll.setWidget(self.grid_container)
        layout.addWidget(self.grid_scroll)

        self.active_filter = "all"
        self.chips["all"].set_active(True)

        return page

    def _build_add_entry_page(self):
        """Shown briefly behind the Add Entry dialog (which opens
        automatically on navigation) and whenever that dialog is canceled --
        so it carries real content instead of a single lonely button."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("<h2>Add Entry</h2>"))
        layout.addWidget(QLabel("Save a new site, app, or account to your vault."))

        btn = QPushButton("+ Open Add Entry Form")
        btn.setObjectName("PrimaryButton")
        btn.clicked.connect(self.open_add_entry_dialog)
        layout.addWidget(btn)

        tips = QLabel(
            "<b>Tips</b><br>"
            "• Use the <i>Generate</i> button on the form for a strong, unique password.<br>"
            "• Group related logins with the same Category so they're easy to filter later.<br>"
            "• Mark accounts you use daily as Favorites for quick access from the Vault page."
        )
        tips.setWordWrap(True)
        tips.setStyleSheet("color: gray;")
        layout.addWidget(tips)

        layout.addStretch()
        return page

    def _build_generator_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("<h2>Password Generator</h2>"))
        self.generator_panel = GeneratorPanel(page, copy_toast=lambda msg: Toast(self, msg))
        layout.addWidget(self.generator_panel)
        return page

    def _build_trash_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("<h2>Trash</h2>"))
        layout.addWidget(QLabel(f"Entries are permanently removed after {TRASH_AUTO_PURGE_DAYS} days."))
        self.trash_scroll = QScrollArea()
        self.trash_scroll.setWidgetResizable(True)
        self.trash_container = QWidget()
        self.trash_layout = QVBoxLayout(self.trash_container)
        self.trash_scroll.setWidget(self.trash_container)
        layout.addWidget(self.trash_scroll)
        return page

    def _build_settings_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("<h2>Settings</h2>"))

        self.settings_summary = QFrame()
        self.settings_summary.setObjectName("EntryCard")
        summary_layout = QVBoxLayout(self.settings_summary)
        self.settings_summary_label = QLabel("")
        self.settings_summary_label.setWordWrap(True)
        summary_layout.addWidget(self.settings_summary_label)
        layout.addWidget(self.settings_summary)

        btn = QPushButton("⚙ Open Settings")
        btn.setObjectName("PrimaryButton")
        btn.clicked.connect(self.open_settings_dialog)
        layout.addWidget(btn)

        layout.addStretch()
        return page

    def _build_tray(self):
        self.tray = QSystemTrayIcon(QIcon(ICON_PATH), self)
        menu = QMenu()
        show_action = QAction("Show", self)
        show_action.triggered.connect(self._show_from_tray)
        lock_action = QAction("Lock", self)
        lock_action.triggered.connect(self.lock_now)
        quit_action = QAction("Quit", self)
        quit_action.triggered.connect(self._quit)
        menu.addAction(show_action)
        menu.addAction(lock_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _show_from_tray(self) -> None:
        self.showNormal()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.showNormal()

    # ------------------------------------------------------------------ #
    # Navigation
    # ------------------------------------------------------------------ #
    def show_page(self, key: str):
        for k, btn in self.nav_buttons.items():
            btn.set_active(k == key)
        self.stack.setCurrentIndex(self._page_index[key])
        if key == "vault":
            self.refresh_vault_grid()
        elif key == "dashboard":
            self.refresh_dashboard()
        elif key == "trash":
            self.refresh_trash()
        elif key == "settings":
            self.refresh_settings_summary()
        elif key == "generator":
            self.generator_panel.generate()
        elif key == "add_entry":
            self.open_add_entry_dialog()

    def _toggle_sidebar(self):
        self.sidebar_expanded = not self.sidebar_expanded
        self.sidebar.setFixedWidth(210 if self.sidebar_expanded else 64)
        for btn in self.nav_buttons.values():
            btn.set_expanded(self.sidebar_expanded)

    # ------------------------------------------------------------------ #
    # Dashboard
    # ------------------------------------------------------------------ #
    def refresh_dashboard(self):
        entries = self._db().list_active()
        weak = [e for e in entries if e.strength_score < 50]
        favorites = [e for e in entries if e.favorite]
        self.dashboard_stats.setText(
            f"<p><b>{len(entries)}</b> saved entries &nbsp;•&nbsp; "
            f"<b>{len(weak)}</b> weak passwords &nbsp;•&nbsp; "
            f"<b>{len(favorites)}</b> favorites</p>"
        )

        _clear_layout(self.dashboard_recent_layout)
        recent = sorted(entries, key=lambda e: e.updated_at, reverse=True)[:5]
        if not recent:
            empty = QLabel("Nothing here yet — add your first entry to get started.")
            empty.setStyleSheet("color: gray;")
            self.dashboard_recent_layout.addWidget(empty)
        for entry in recent:
            row = QLabel(f"• {entry.site} — {entry.username or entry.email or '—'}")
            self.dashboard_recent_layout.addWidget(row)

    # ------------------------------------------------------------------ #
    # Vault grid
    # ------------------------------------------------------------------ #
    def _on_search_changed(self, text):
        self.search_text = text
        self.refresh_vault_grid()

    def _set_filter(self, key):
        self.active_filter = key
        for k, chip in self.chips.items():
            chip.set_active(k == key)
        self.refresh_vault_grid()

    def refresh_vault_grid(self):
        _clear_layout(self.grid_layout)

        entries = self._db().list_active(
            search=self.search_text,
            favorites_only=(self.active_filter == "favorites"),
            weak_only=(self.active_filter == "weak"),
        )

        cols = max(1, self.grid_scroll.viewport().width() // 280)
        for i, entry in enumerate(entries):
            card = EntryCard(entry, self.theme)
            card.copy_username.connect(self._copy_username)
            card.copy_password_sig.connect(self._copy_password)
            card.edit_requested.connect(self._edit_entry)
            card.delete_requested.connect(self._delete_entry)
            card.favorite_toggled.connect(self._toggle_favorite)
            self.grid_layout.addWidget(card, i // cols, i % cols)

        if not entries:
            empty = QLabel("No entries yet. Click '+ Add Entry' to get started.")
            empty.setStyleSheet("color: gray;")
            self.grid_layout.addWidget(empty, 0, 0)

    def _copy_username(self, entry_id: int):
        entry = self._find_entry(entry_id)
        if entry:
            self._copy_to_clipboard(entry.username or entry.email)
            Toast(self, "Copied username!")

    def _copy_password(self, entry_id: int):
        entry = self._find_entry(entry_id)
        if entry:
            self._copy_to_clipboard(entry.password)
            Toast(self, "Copied password!")

    def _copy_to_clipboard(self, text: str) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)

    def _find_entry(self, entry_id: int) -> Entry | None:
        for e in self._db().list_active():
            if e.id == entry_id:
                return e
        return None

    def _edit_entry(self, entry_id: int):
        entry = self._find_entry(entry_id)
        if not entry:
            return
        dlg = EntryDialog(self._db().categories(), entry=entry, parent=self)
        if dlg.exec() and dlg.result_entry:
            self._db().update_entry(dlg.result_entry)
            self.manager.save()
            self.refresh_vault_grid()

    def _delete_entry(self, entry_id: int):
        reply = QMessageBox.question(
            self, "Move to Trash", "Move this entry to Trash?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._db().soft_delete(entry_id)
            self.manager.save()
            self.refresh_vault_grid()

    def _toggle_favorite(self, entry_id: int, favorite: bool):
        self._db().set_favorite(entry_id, favorite)
        self.manager.save()
        self.refresh_vault_grid()

    def open_add_entry_dialog(self):
        dlg = EntryDialog(self._db().categories(), parent=self)
        if dlg.exec() and dlg.result_entry:
            self._db().add_entry(dlg.result_entry)
            self.manager.save()
            self.show_page("vault")

    # ------------------------------------------------------------------ #
    # Trash
    # ------------------------------------------------------------------ #
    def refresh_trash(self):
        _clear_layout(self.trash_layout)

        trashed = self._db().list_trash()
        if not trashed:
            self.trash_layout.addWidget(QLabel("Trash is empty."))
            return

        for entry in trashed:
            row = QHBoxLayout()
            row_widget = QWidget()
            row_widget.setLayout(row)
            row.addWidget(QLabel(f"{entry.site} ({entry.username})"))
            entry_id = entry.id
            restore_btn = QPushButton("Restore")
            restore_btn.clicked.connect(lambda _, eid=entry_id: self._restore_entry(eid))
            delete_btn = QPushButton("Delete Forever")
            delete_btn.setObjectName("DangerButton")
            delete_btn.clicked.connect(lambda _, eid=entry_id: self._hard_delete_entry(eid))
            row.addWidget(restore_btn)
            row.addWidget(delete_btn)
            self.trash_layout.addWidget(row_widget)

    def _restore_entry(self, entry_id):
        self._db().restore(entry_id)
        self.manager.save()
        self.refresh_trash()

    def _hard_delete_entry(self, entry_id):
        reply = QMessageBox.question(
            self, "Delete Forever", "This cannot be undone. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._db().hard_delete(entry_id)
            self.manager.save()
            self.refresh_trash()

    # ------------------------------------------------------------------ #
    # Settings
    # ------------------------------------------------------------------ #
    def refresh_settings_summary(self):
        entries = self._db().list_active()
        lock_status = (
            f"every {self.auto_lock_minutes} min" if self.auto_lock_enabled else "disabled"
        )
        hello_status = "not available on this device"
        if self.hello_available:
            hello_status = "enabled" if self.manager.hello_enabled else "available, not enabled"
        self.settings_summary_label.setText(
            f"<b>Vault:</b> {self.manager.current_name}<br>"
            f"<b>Entries:</b> {len(entries)}<br>"
            f"<b>Theme:</b> {self.theme.title()}<br>"
            f"<b>Auto-lock:</b> {lock_status}<br>"
            f"<b>Windows Hello:</b> {hello_status}"
        )

    def open_settings_dialog(self):
        dlg = SettingsDialog(
            self.manager, self.theme, self.auto_lock_enabled, self.auto_lock_minutes,
            self.hello_available, self.manager.hello_enabled, parent=self,
        )
        if not dlg.exec():
            return

        self.theme = dlg.new_theme
        self.auto_lock_enabled = dlg.new_auto_lock_enabled
        self.auto_lock_minutes = dlg.new_auto_lock_minutes
        self.apply_theme()

        if dlg.toggle_hello is True:
            try:
                self.manager.enable_windows_hello()
                QMessageBox.information(self, "Windows Hello", "Windows Hello unlock enabled.")
            except Exception as exc:  # noqa: BLE001 - surfaced to the user
                QMessageBox.warning(self, "Windows Hello", f"Could not enable: {exc}")
        elif dlg.toggle_hello is False:
            self.manager.disable_windows_hello()

        if dlg.change_password_requested:
            self._change_master_password()

        if dlg.regenerate_codes_requested:
            codes = self.manager.regenerate_recovery_codes()
            RecoveryCodesDialog(codes, parent=self).exec()

        self.refresh_settings_summary()

    def _change_master_password(self):
        dlg = ChangeMasterPasswordDialog(self)
        if not dlg.exec():
            return
        if not dlg.current_password or not dlg.new_password:
            return
        try:
            self.manager.change_master_password(dlg.current_password, dlg.new_password)
            QMessageBox.information(self, "Success", "Master password changed.")
        except WrongPasswordError as exc:
            QMessageBox.warning(self, "Error", str(exc))

    # ------------------------------------------------------------------ #
    # Theme
    # ------------------------------------------------------------------ #
    def apply_theme(self):
        app_instance = QGuiApplication.instance()
        if app_instance is not None:
            app_instance.setStyleSheet(build_stylesheet(self.theme))
        if self.stack.currentWidget() is self.page_vault:
            self.refresh_vault_grid()

    # ------------------------------------------------------------------ #
    # Auto-lock
    # ------------------------------------------------------------------ #
    def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:
        if a1 is not None and a1.type() in (
                QEvent.Type.MouseMove, QEvent.Type.KeyPress, QEvent.Type.MouseButtonPress,
        ):
            self.manager.touch()
        return super().eventFilter(a0, a1)

    def _check_idle(self):
        if not self.auto_lock_enabled:
            return
        if self.manager.idle_seconds() > self.auto_lock_minutes * 60:
            self.lock_now()

    def lock_now(self):
        try:
            self.manager.save()
        except VaultLockedError:
            pass
        self.hide()
        self.close()

    def _quit(self):
        try:
            self.manager.lock()
        finally:
            app_instance = QGuiApplication.instance()
            if app_instance is not None:
                app_instance.quit()

    def closeEvent(self, a0: QCloseEvent | None) -> None:
        try:
            self.manager.lock()
        except VaultLockedError:
            pass
        if a0 is not None:
            a0.accept()


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item is None:
            continue
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()
