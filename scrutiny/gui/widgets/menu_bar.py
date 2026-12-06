#    menu_bar.py
#        The window top menubar
#
#   - License : MIT - See LICENSE file
#   - Project : Scrutiny Debugger (github.com/scrutinydebugger/scrutiny-main)
#
#    Copyright (c) 2024 Scrutiny Debugger

__all__ = ['MenuBar']

import os
import functools

from PySide6.QtWidgets import QMenuBar, QMenu
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtCore import QObject, Signal, QKeyCombination, Qt

from scrutiny import sdk
from scrutiny.gui import assets
from scrutiny.gui.lang.translator import Translator, tr, global_translator
from scrutiny.gui.themes import scrutiny_get_theme

from pathlib import Path
from scrutiny.tools.typing import *


class MenuBar(QMenuBar):
    class _Signals(QObject):
        dashboard_open_click = Signal()
        dashboard_save_click = Signal()
        dashboard_save_as_click = Signal()
        dashboard_clear_click = Signal()
        dashboard_recent_open = Signal(str)

        server_firmwares_manage_click = Signal()
        server_upload_values_click = Signal()

        device_configure_click = Signal()
        info_about_click = Signal()
        info_user_guide_click = Signal()
        language_selected = Signal(str)  # LangCode.value

    _signals: _Signals
    _action_dashboard_open: QAction
    _action_dashboard_save: QAction
    _action_dashboard_save_as: QAction
    _action_dashboard_clear: QAction
    _action_server_manage_firmwares: QAction
    _action_server_upload_values: QAction
    _action_server_launch_local: QAction
    _action_device_configure: QAction
    _action_info_about: QAction
    _action_user_guide: QAction
    _recent_action: QAction
    _server_menu: QMenu

    def __init__(self, ) -> None:
        super().__init__()
        self._signals = self._Signals()
        dashboard_menu = self.addMenu(tr('Dashboard'))
        self._action_dashboard_open = dashboard_menu.addAction(tr("Open"), QKeySequence.StandardKey.Open)
        self._action_dashboard_open.triggered.connect(self._signals.dashboard_open_click)

        self._action_dashboard_save = dashboard_menu.addAction(tr("Save"), QKeySequence.StandardKey.Save)
        self._action_dashboard_save.triggered.connect(self._signals.dashboard_save_click)

        self._action_dashboard_save_as = dashboard_menu.addAction(tr("Save as"), QKeySequence.StandardKey.SaveAs)
        self._action_dashboard_save_as.triggered.connect(self._signals.dashboard_save_as_click)

        self._action_dashboard_clear = dashboard_menu.addAction(tr("Clear"))
        self._action_dashboard_clear.triggered.connect(self._signals.dashboard_clear_click)

        dashboard_menu.addSeparator()
        self._recent_action = dashboard_menu.addAction(tr("Recent"))

        self._server_menu = self.addMenu(tr("Server"))
        self._action_server_manage_firmwares = self._server_menu.addAction(tr("Manage Firmwares"))
        self._action_server_manage_firmwares.triggered.connect(self._signals.server_firmwares_manage_click)

        import_values_kshortcut = QKeyCombination(Qt.KeyboardModifier.ControlModifier, Qt.Key.Key_I)
        self._action_server_upload_values = self._server_menu.addAction(tr("Import values (.scval)"), import_values_kshortcut)
        self._action_server_upload_values.triggered.connect(self._signals.server_upload_values_click)

        info_menu = self.addMenu(tr("Info"))
        self._action_info_about = info_menu.addAction(tr("About this software"))
        self._action_info_about.triggered.connect(self._signals.info_about_click)
        self._action_user_guide = info_menu.addAction(tr("User Guide"))
        self._action_user_guide.triggered.connect(self._signals.info_user_guide_click)

        active_lang = global_translator.get_language()
        self._language_menu = self.addMenu(f"{tr('Language')} ({active_lang.value})")
        for lang_code, language in Translator.AVAILABLE_LANGUAGES.items():
            flag_icon = scrutiny_get_theme().load_tiny_icon(assets.Icons.get_flag_icon(lang_code))
            action = self._language_menu.addAction(flag_icon, f"{language.name} ({lang_code.value})")
            action.triggered.connect(functools.partial(self._language_action_triggered, lang_code.value))

    def warm_up_menus(self) -> None:
        """Force Qt to prepare menu rendering so the first real click is instant"""
        self._language_menu.show()
        self._language_menu.hide()

    def _language_action_triggered(self, lang_code_value: str) -> None:
        self._signals.language_selected.emit(lang_code_value)

    @property
    def signals(self) -> _Signals:
        return self._signals

    def set_dashboard_recents(self, history: List[Path]) -> None:
        """Add the list of recent loaded dashboard to Dashboard-->Recent"""
        menu = QMenu()
        count = 0

        def emit_recent_clicked(file: str) -> None:
            self._signals.dashboard_recent_open.emit(file)

        for path in history:
            if os.path.isfile(path):
                action = menu.addAction(str(path))
                action.triggered.connect(functools.partial(emit_recent_clicked, str(path)))
                count += 1

        self._recent_action.setMenu(menu)
        self._recent_action.setEnabled(count > 0)

    def update_enable_disable_state(self, server_state: sdk.ServerState, server_info: Optional[sdk.ServerInfo]) -> None:
        if server_state != sdk.ServerState.Connected:
            self._server_menu.setEnabled(False)
            self._action_server_manage_firmwares.setEnabled(False)
            self._action_server_upload_values.setEnabled(False)
        else:
            if server_info is not None:  # Should not be None generally. Protect against potential race condition since this comes from the client
                self._server_menu.setEnabled(True)
                self._action_server_manage_firmwares.setEnabled(True)

                if server_info.device_comm_state == sdk.DeviceCommState.ConnectedReady:
                    self._action_server_upload_values.setEnabled(True)
