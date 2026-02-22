#!/usr/bin/env python3
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from qt_compat import QtCore, QtGui, QtWidgets

from acma_backend import (
    DEFAULT_URL,
    _validate_identifier,
    check_sqlite_compatibility,
    check_sqlite_integrity,
)
from acma_constants import DEFAULT_IMPORT_STATE, DEFAULT_TABLE_PREFIX
from acma_gui_data_tabs import (
    ClassificationRelationshipsTab,
    ClientsTab,
    DevicesTab,
    LicencesTab,
    LinksTab,
    MicrowaveTab,
    MobileTab,
    SitesTab,
)
from acma_gui_map import LocalMapTab
from acma_gui_process import ProcessTab


@dataclass(frozen=True)
class UiTheme:
    name: str
    window_bg: str
    surface: str
    surface_alt: str
    text: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_pressed: str
    border: str
    selection_bg: str
    selection_text: str
    danger: str


_THEMES: Dict[str, UiTheme] = {
    "Harbor Light": UiTheme(
        name="Harbor Light",
        window_bg="#f4f7fb",
        surface="#ffffff",
        surface_alt="#eef3f9",
        text="#17212f",
        text_muted="#5f6f84",
        accent="#1f7ae0",
        accent_hover="#2a89f3",
        accent_pressed="#1565c0",
        border="#c9d5e4",
        selection_bg="#dcecff",
        selection_text="#102030",
        danger="#c0392b",
    ),
    "Graphite": UiTheme(
        name="Graphite",
        window_bg="#171a1f",
        surface="#21262d",
        surface_alt="#262d36",
        text="#e6edf5",
        text_muted="#a8b4c2",
        accent="#4ea1ff",
        accent_hover="#67b1ff",
        accent_pressed="#2c7fe0",
        border="#394351",
        selection_bg="#2e435f",
        selection_text="#f5f9ff",
        danger="#ff7666",
    ),
    "Sandstone": UiTheme(
        name="Sandstone",
        window_bg="#f7f2ec",
        surface="#fffdfa",
        surface_alt="#f2e8de",
        text="#2e241c",
        text_muted="#7a6858",
        accent="#cb6f34",
        accent_hover="#de8246",
        accent_pressed="#b65f28",
        border="#d7c8b8",
        selection_bg="#f7ddc7",
        selection_text="#2e241c",
        danger="#b84a3f",
    ),
    "Midnight Blue": UiTheme(
        name="Midnight Blue",
        window_bg="#111927",
        surface="#182234",
        surface_alt="#1d2a3f",
        text="#e4eefb",
        text_muted="#9db0c9",
        accent="#2d8cff",
        accent_hover="#4aa0ff",
        accent_pressed="#1f74da",
        border="#2c3f5b",
        selection_bg="#2a4670",
        selection_text="#f2f8ff",
        danger="#ff6f7f",
    ),
}
_DEFAULT_THEME_NAME = "Harbor Light"


def _theme_stylesheet(theme: UiTheme) -> str:
    return f"""
QWidget {{
  color: {theme.text};
  font-size: 10pt;
}}

QMainWindow, QDialog {{
  background: {theme.window_bg};
}}

QMenuBar {{
  background: {theme.surface};
  border-bottom: 1px solid {theme.border};
}}
QMenuBar::item {{
  background: transparent;
  padding: 6px 10px;
  border-radius: 4px;
}}
QMenuBar::item:selected {{
  background: {theme.surface_alt};
}}
QMenu {{
  background: {theme.surface};
  border: 1px solid {theme.border};
}}
QMenu::item {{
  padding: 6px 18px;
  border-radius: 4px;
}}
QMenu::item:selected {{
  background: {theme.selection_bg};
}}

QTabWidget::pane {{
  border: 1px solid {theme.border};
  background: {theme.surface};
  border-radius: 8px;
}}
QTabBar::tab {{
  background: {theme.surface_alt};
  border: 1px solid {theme.border};
  border-bottom: none;
  padding: 7px 12px;
  margin-right: 2px;
  border-top-left-radius: 6px;
  border-top-right-radius: 6px;
}}
QTabBar::tab:selected {{
  background: {theme.surface};
}}

QPushButton {{
  background: {theme.accent};
  color: #ffffff;
  border: 1px solid {theme.accent_pressed};
  border-radius: 6px;
  padding: 6px 10px;
  font-weight: 600;
}}
QPushButton:hover {{
  background: {theme.accent_hover};
}}
QPushButton:pressed {{
  background: {theme.accent_pressed};
}}
QPushButton:disabled {{
  background: {theme.surface_alt};
  color: {theme.text_muted};
  border-color: {theme.border};
}}

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTableView {{
  background: {theme.surface};
  border: 1px solid {theme.border};
  border-radius: 6px;
  selection-background-color: {theme.selection_bg};
  selection-color: {theme.selection_text};
}}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
  min-height: 26px;
  padding: 2px 6px;
}}
QPlainTextEdit, QTextEdit {{
  padding: 4px;
}}

QScrollBar:vertical {{
  background: {theme.surface_alt};
  width: 12px;
  margin: 2px;
  border: 1px solid {theme.border};
  border-radius: 6px;
}}
QScrollBar::handle:vertical {{
  background: {theme.accent};
  min-height: 24px;
  border-radius: 5px;
}}
QScrollBar::handle:vertical:hover {{
  background: {theme.accent_hover};
}}
QScrollBar::handle:vertical:pressed {{
  background: {theme.accent_pressed};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
  height: 0px;
  background: transparent;
  border: none;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
  background: transparent;
}}

QScrollBar:horizontal {{
  background: {theme.surface_alt};
  height: 12px;
  margin: 2px;
  border: 1px solid {theme.border};
  border-radius: 6px;
}}
QScrollBar::handle:horizontal {{
  background: {theme.accent};
  min-width: 24px;
  border-radius: 5px;
}}
QScrollBar::handle:horizontal:hover {{
  background: {theme.accent_hover};
}}
QScrollBar::handle:horizontal:pressed {{
  background: {theme.accent_pressed};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
  width: 0px;
  background: transparent;
  border: none;
}}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
  background: transparent;
}}

QHeaderView::section {{
  background: {theme.surface_alt};
  border: 1px solid {theme.border};
  padding: 4px 6px;
  font-weight: 600;
}}
QTableCornerButton::section {{
  background: {theme.surface_alt};
  border: 1px solid {theme.border};
}}

QGroupBox {{
  border: 1px solid {theme.border};
  border-radius: 8px;
  margin-top: 8px;
  padding-top: 10px;
  background: {theme.surface};
}}
QGroupBox::title {{
  subcontrol-origin: margin;
  left: 10px;
  padding: 0 4px;
  color: {theme.text_muted};
}}

QCheckBox {{
  spacing: 6px;
}}
QLabel {{
  background: transparent;
}}
QToolTip {{
  background: {theme.surface};
  color: {theme.text};
  border: 1px solid {theme.border};
}}
"""


class AcmaWindow(QtWidgets.QMainWindow):
    def __init__(
        self,
        defaults: Dict[str, object],
        startup_status: Optional[Callable[[str], None]] = None,
    ):
        super().__init__()
        self.setWindowTitle("ACMA Extract Manager")
        self.resize(1400, 900)
        self._map_startup_initialized = False
        self._data_gate_locked = False
        self._data_gate_reason = ""
        self._process_gate_locked = False
        self._process_gate_reason = ""
        self._settings = QtCore.QSettings("ACMA", "ACMA Extract Manager")
        self._current_theme_name = _DEFAULT_THEME_NAME
        self._theme_actions: Dict[str, QtGui.QAction] = {}
        self._startup_status = startup_status

        def _emit_startup(message: str) -> None:
            if self._startup_status:
                self._startup_status(message)

        self.tabs = QtWidgets.QTabWidget()
        self.setCentralWidget(self.tabs)

        _emit_startup("Preparing import and database controls...")
        self.process_tab = ProcessTab(defaults=defaults)
        self.process_tab.log_event("Application window initialized.", source="APP")
        _emit_startup("Building sites and clients views...")
        self.sites_tab = SitesTab(self.process_tab.get_db_settings)
        self.clients_tab = ClientsTab(self.process_tab.get_db_settings)
        _emit_startup("Building licence and device views...")
        self.licences_tab = LicencesTab(self.process_tab.get_db_settings)
        self.devices_tab = DevicesTab(self.process_tab.get_db_settings)
        _emit_startup("Building classification and network views...")
        self.classification_tab = ClassificationRelationshipsTab(self.process_tab.get_db_settings)
        self.mobile_tab = MobileTab(self.process_tab.get_db_settings)
        self.links_tab = LinksTab(self.process_tab.get_db_settings)
        self.microwave_tab = MicrowaveTab(self.process_tab.get_db_settings)
        _emit_startup("Preparing local map view...")
        self.map_tab = LocalMapTab(self.process_tab.get_db_settings)
        self.process_tab.process_completed.connect(self._refresh_views)
        self.process_tab.process_started.connect(self._on_process_started)
        self.process_tab.process_finished.connect(self._on_process_finished)

        self.tabs.addTab(self.process_tab, "Process")
        self.tabs.addTab(self.sites_tab, "Sites")
        self.tabs.addTab(self.clients_tab, "Clients")
        self.tabs.addTab(self.licences_tab, "Licences")
        self.tabs.addTab(self.devices_tab, "Devices")
        self.tabs.addTab(self.classification_tab, "Classification")
        self.tabs.addTab(self.mobile_tab, "Mobile")
        self.tabs.addTab(self.links_tab, "Links")
        self.tabs.addTab(self.microwave_tab, "Microwave")
        self.tabs.addTab(self.map_tab, "Map")
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self._build_menus()
        self._apply_saved_theme()
        _emit_startup("Checking for existing database...")
        QtCore.QTimer.singleShot(0, self._load_existing_db_on_open)

    def _log_event(self, message: str, *, level: str = "INFO", source: str = "APP") -> None:
        try:
            self.process_tab.log_event(message, level=level, source=source)
        except Exception:
            pass

    def _set_non_process_tabs_enabled(self, enabled: bool) -> None:
        for idx in range(self.tabs.count()):
            widget = self.tabs.widget(idx)
            if widget is self.process_tab:
                self.tabs.setTabEnabled(idx, True)
            else:
                self.tabs.setTabEnabled(idx, bool(enabled))

    def _apply_tab_gate_state(self) -> None:
        gate_locked = bool(self._data_gate_locked or self._process_gate_locked)
        self._set_non_process_tabs_enabled(not gate_locked)
        if gate_locked:
            process_idx = self.tabs.indexOf(self.process_tab)
            if process_idx >= 0:
                self.tabs.setCurrentIndex(process_idx)

    def _build_menus(self) -> None:
        view_menu = self.menuBar().addMenu("View")
        theme_menu = view_menu.addMenu("UI Theme")

        group = QtGui.QActionGroup(self)
        group.setExclusive(True)
        for name in _THEMES.keys():
            action = QtGui.QAction(name, self)
            action.setCheckable(True)
            action.triggered.connect(lambda checked, theme_name=name: self._on_theme_selected(theme_name, checked))
            group.addAction(action)
            theme_menu.addAction(action)
            self._theme_actions[name] = action

    def _apply_saved_theme(self) -> None:
        saved = str(self._settings.value("ui/theme_name", _DEFAULT_THEME_NAME) or _DEFAULT_THEME_NAME)
        self._apply_theme(saved, persist=False)

    def _on_theme_selected(self, theme_name: str, checked: bool) -> None:
        if not checked:
            return
        self._apply_theme(theme_name, persist=True)

    def _apply_theme(self, theme_name: str, *, persist: bool) -> None:
        selected_name = theme_name if theme_name in _THEMES else _DEFAULT_THEME_NAME
        theme = _THEMES[selected_name]
        app = QtWidgets.QApplication.instance()
        if app is None:
            return

        app.setStyle("Fusion")
        app.setStyleSheet(_theme_stylesheet(theme))

        palette = QtGui.QPalette()
        palette.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor(theme.window_bg))
        palette.setColor(QtGui.QPalette.ColorRole.WindowText, QtGui.QColor(theme.text))
        palette.setColor(QtGui.QPalette.ColorRole.Base, QtGui.QColor(theme.surface))
        palette.setColor(QtGui.QPalette.ColorRole.AlternateBase, QtGui.QColor(theme.surface_alt))
        palette.setColor(QtGui.QPalette.ColorRole.ToolTipBase, QtGui.QColor(theme.surface))
        palette.setColor(QtGui.QPalette.ColorRole.ToolTipText, QtGui.QColor(theme.text))
        palette.setColor(QtGui.QPalette.ColorRole.Text, QtGui.QColor(theme.text))
        palette.setColor(QtGui.QPalette.ColorRole.Button, QtGui.QColor(theme.accent))
        palette.setColor(QtGui.QPalette.ColorRole.ButtonText, QtGui.QColor("#ffffff"))
        palette.setColor(QtGui.QPalette.ColorRole.BrightText, QtGui.QColor(theme.danger))
        palette.setColor(QtGui.QPalette.ColorRole.Link, QtGui.QColor(theme.accent_hover))
        palette.setColor(QtGui.QPalette.ColorRole.Highlight, QtGui.QColor(theme.selection_bg))
        palette.setColor(QtGui.QPalette.ColorRole.HighlightedText, QtGui.QColor(theme.selection_text))
        app.setPalette(palette)

        self._current_theme_name = selected_name
        for name, action in self._theme_actions.items():
            action.blockSignals(True)
            action.setChecked(name == selected_name)
            action.blockSignals(False)

        if persist:
            self._settings.setValue("ui/theme_name", selected_name)
            self._log_event(f"UI theme switched to '{selected_name}'.", source="UI")

    def _apply_data_gate(self, *, locked: bool, reason: str = "") -> None:
        self._data_gate_locked = bool(locked)
        self._data_gate_reason = reason.strip()
        self._apply_tab_gate_state()

    def _apply_process_gate(self, *, locked: bool, reason: str = "") -> None:
        self._process_gate_locked = bool(locked)
        self._process_gate_reason = reason.strip()
        self._apply_tab_gate_state()

    def _on_process_started(self) -> None:
        self._apply_process_gate(
            locked=True,
            reason="Pipeline in progress. Complete or fail the run before leaving Process tab.",
        )

    def _on_process_finished(self) -> None:
        self._apply_process_gate(locked=False)

    def _check_db_compatibility(self, sqlite_path: Path, prefix: str) -> bool:
        compat = check_sqlite_compatibility(sqlite_path, prefix)
        warnings = compat.get("warnings", [])
        errors = compat.get("errors", [])
        if isinstance(warnings, list):
            for msg in warnings:
                self._log_event(f"[DB COMPAT WARNING] {msg}", level="WARNING", source="DB")
        if isinstance(errors, list):
            for msg in errors:
                self._log_event(f"[DB COMPAT ERROR] {msg}", level="ERROR", source="DB")

        if not bool(compat.get("compatible", False)):
            reason = (
                "Database compatibility check failed. Run the Process tab import/classification "
                "to align data with this app version."
            )
            self._apply_data_gate(locked=True, reason=reason)
            QtWidgets.QMessageBox.warning(
                self,
                "Database Upgrade Required",
                reason + "\n\nDetails:\n" + "\n".join([str(x) for x in (errors or [])][:12]),
            )
            return False

        self._apply_data_gate(locked=False)
        return True

    def _on_tab_changed(self, index: int) -> None:
        if index < 0:
            return
        widget = self.tabs.widget(index)
        if widget is self.map_tab:
            if self._map_startup_initialized:
                return
            self._map_startup_initialized = True
            self._log_event("Map tab first activation; initializing TAS view.", source="MAP")
            self.map_tab.set_state_filter(DEFAULT_IMPORT_STATE, fit_all=True)
            self.map_tab.refresh(silent=True)

    def _refresh_views(self) -> None:
        self._log_event("Refreshing all views after process completion.", source="UI")
        settings = self.process_tab.get_db_settings()
        sqlite_path = Path(settings["sqlite_path"])
        prefix = _validate_identifier(settings["db_table_prefix"], "db_table_prefix")
        if not sqlite_path.exists():
            self._log_event(f"SQLite DB missing during refresh: {sqlite_path}", level="ERROR", source="DB")
            self._apply_data_gate(locked=True, reason="SQLite DB not found. Run import from Process tab.")
            return
        if not self._check_db_compatibility(sqlite_path, prefix):
            return

        refresh_steps: List[Tuple[str, Callable[[], None]]] = [
            ("Sites", lambda: self.sites_tab.refresh()),
            ("Clients", lambda: self.clients_tab.refresh()),
            ("Licences", lambda: self.licences_tab.refresh(silent=True)),
            ("Devices", lambda: self.devices_tab.refresh(silent=True)),
            ("Mobile", lambda: self.mobile_tab.refresh(silent=True)),
            ("Classification", lambda: self.classification_tab.refresh(silent=True)),
            ("Links", lambda: self.links_tab.refresh(silent=True)),
            ("Microwave", lambda: self.microwave_tab.refresh(silent=True)),
            ("Map", lambda: self.map_tab.refresh(silent=True)),
        ]
        for label, fn in refresh_steps:
            try:
                fn()
                self._log_event(f"{label} tab refresh completed.", source="UI")
            except Exception as exc:
                self._log_event(f"{label} tab refresh failed: {exc}", level="ERROR", source="UI")

    def _load_existing_db_on_open(self) -> None:
        settings = self.process_tab.get_db_settings()
        sqlite_path = Path(settings["sqlite_path"])
        if not sqlite_path.exists():
            self._log_event(f"No existing SQLite DB at startup: {sqlite_path}", source="DB")
            return
        prefix = _validate_identifier(settings["db_table_prefix"], "db_table_prefix")
        self.process_tab.append_log(f"Existing SQLite DB found: {sqlite_path}", source="DB")
        check = check_sqlite_integrity(sqlite_path, prefix)
        errors = check.get("errors", [])
        warnings = check.get("warnings", [])
        if isinstance(errors, list):
            for msg in errors:
                self.process_tab.append_log(f"[DB ERROR] {msg}", level="ERROR", source="DB")
        if isinstance(warnings, list):
            for msg in warnings:
                self.process_tab.append_log(f"[DB WARNING] {msg}", level="WARNING", source="DB")

        issues: List[str] = []
        if isinstance(errors, list):
            issues.extend([f"Error: {x}" for x in errors])
        if isinstance(warnings, list):
            issues.extend([f"Warning: {x}" for x in warnings])
        if issues:
            QtWidgets.QMessageBox.warning(
                self,
                "Database Integrity Warning",
                "Problems were detected in the existing SQLite database:\n\n" + "\n".join(issues[:12]),
            )
            if isinstance(errors, list) and errors:
                self._apply_data_gate(
                    locked=True,
                    reason="Database integrity errors detected. Re-run import from Process tab.",
                )
                return
        if not self._check_db_compatibility(sqlite_path, prefix):
            return
        refresh_steps: List[Tuple[str, Callable[[], None]]] = [
            ("Loading sites...", lambda: self.sites_tab.refresh(silent=True)),
            ("Loading clients...", lambda: self.clients_tab.refresh(silent=True)),
            ("Loading licences...", lambda: self.licences_tab.refresh(silent=True)),
            ("Loading devices...", lambda: self.devices_tab.refresh(silent=True)),
            ("Loading classification relationships...", lambda: self.classification_tab.refresh(silent=True)),
            ("Loading mobile view...", lambda: self.mobile_tab.refresh(silent=True)),
            ("Loading links...", lambda: self.links_tab.refresh(silent=True)),
            ("Loading microwave links...", lambda: self.microwave_tab.refresh(silent=True)),
            ("Loading map data...", lambda: self.map_tab.refresh(silent=True)),
        ]
        progress = QtWidgets.QProgressDialog(
            "Loading existing database...",
            "",
            0,
            len(refresh_steps),
            self,
        )
        progress.setWindowTitle("Starting ACMA Extract Manager")
        progress.setCancelButton(None)
        progress.setAutoClose(True)
        progress.setMinimumDuration(0)
        progress.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
        progress.show()
        QtWidgets.QApplication.processEvents()
        for idx, (label, fn) in enumerate(refresh_steps, start=1):
            progress.setLabelText(label)
            progress.setValue(idx - 1)
            self.process_tab.append_log(label, source="DB_LOAD")
            QtWidgets.QApplication.processEvents()
            fn()
        progress.setValue(len(refresh_steps))
        QtWidgets.QApplication.processEvents()
        progress.close()
        self._log_event("Startup DB load completed.", source="DB_LOAD")


def _configure_qt_image_limits() -> Optional[int]:
    if not hasattr(QtGui, "QImageReader"):
        return None
    reader = QtGui.QImageReader
    if not hasattr(reader, "allocationLimit") or not hasattr(reader, "setAllocationLimit"):
        return None
    try:
        current = int(reader.allocationLimit())
    except Exception:
        current = 256
    # Keep a sensible floor above default so local high-res map backgrounds can load.
    target = max(current, 1024)
    try:
        reader.setAllocationLimit(target)
        return target
    except Exception:
        return None


def _build_startup_splash() -> Optional[QtWidgets.QSplashScreen]:
    try:
        pixmap = QtGui.QPixmap(720, 240)
        pixmap.fill(QtGui.QColor("#16324f"))
        painter = QtGui.QPainter(pixmap)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QtGui.QColor("#e7f0fa"))
        title_font = QtGui.QFont()
        title_font.setPointSize(18)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.drawText(24, 84, "ACMA Extract Manager")
        body_font = QtGui.QFont()
        body_font.setPointSize(10)
        painter.setFont(body_font)
        painter.setPen(QtGui.QColor("#bed3e8"))
        painter.drawText(24, 116, "Starting application and loading local data views...")
        painter.end()
        splash = QtWidgets.QSplashScreen(pixmap)
        splash.setWindowFlag(QtCore.Qt.WindowType.WindowStaysOnTopHint, True)
        splash.showMessage(
            "Initializing...",
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignBottom,
            QtGui.QColor("#f7fbff"),
        )
        return splash
    except Exception:
        return None


def launch_gui(
    *,
    url: str = DEFAULT_URL,
    zip_dir: str = "./acma_subset/raw",
    state: str = "TAS",
    force_download: bool = False,
    sqlite_dir: str = "./acma_subset",
    db_table_prefix: str = DEFAULT_TABLE_PREFIX,
) -> None:
    _configure_qt_image_limits()
    app = QtWidgets.QApplication(sys.argv)
    splash = _build_startup_splash()
    if splash:
        splash.show()
        QtWidgets.QApplication.processEvents()

    def _startup_status(message: str) -> None:
        if splash:
            splash.showMessage(
                message,
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignBottom,
                QtGui.QColor("#f7fbff"),
            )
            QtWidgets.QApplication.processEvents()

    _startup_status("Initializing interface...")
    window = AcmaWindow(
        defaults={
            "url": url,
            "zip_dir": zip_dir,
            "state": state,
            "force_download": force_download,
            "sqlite_dir": sqlite_dir,
            "db_table_prefix": db_table_prefix,
        },
        startup_status=_startup_status,
    )
    screen = app.primaryScreen()
    if screen is not None:
        available = screen.availableGeometry()
        target_w = max(1100, min(1600, int(available.width() * 0.96)))
        target_h = max(700, min(1000, int(available.height() * 0.96)))
        window.resize(target_w, target_h)
        frame = window.frameGeometry()
        frame.moveCenter(available.center())
        window.move(frame.topLeft())
    _startup_status("Opening main window...")
    window.show()
    if splash:
        splash.finish(window)
        QtWidgets.QApplication.processEvents()
    app.exec()


if __name__ == "__main__":
    launch_gui()
