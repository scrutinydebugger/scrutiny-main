#    main_window.py
#        The QT Main window object
#
#   - License : MIT - See LICENSE file
#   - Project : Scrutiny Debugger (github.com/scrutinydebugger/scrutiny-main)
#
#    Copyright (c) 2024 Scrutiny Debugger

__all__ = ['MainWindow']

import logging
from pathlib import Path

import scrutiny
from PySide6.QtWidgets import QWidget, QHBoxLayout
from PySide6.QtGui import QCloseEvent
from PySide6.QtCore import Qt, QRect
from PySide6.QtWidgets import QMainWindow, QApplication

from scrutiny.gui.core.persistent_data import gui_persistent_data
from scrutiny.gui.core.local_server_runner import LocalServerRunner
from scrutiny.gui.core.serializable_value_set import SerializableValueSet
from scrutiny.gui.app_settings import app_settings
from scrutiny.gui.tools.invoker import invoke_later
from scrutiny.gui.tools import prompt
from scrutiny.gui.lang.lang_code import LangCode
from scrutiny.gui.lang.translator import tr, global_translator, save_lang_preference

from scrutiny.gui.dialogs.about_dialog import AboutDialog
from scrutiny.gui.dialogs.server_sfd_manager_dialog import ServerSFDManagerDialog
from scrutiny.gui.widgets.component_sidebar import ComponentSidebar
from scrutiny.gui.widgets.status_bar import StatusBar
from scrutiny.gui.widgets.menu_bar import MenuBar
from scrutiny.gui.dialogs.server_config_dialog import ServerConfigDialog
from scrutiny.gui.dialogs.value_import_dialog import ValueImportDialog
from scrutiny.gui.dashboard.dashboard import Dashboard

from scrutiny.gui.components.locals.base_local_component import ScrutinyGUIBaseLocalComponent
from scrutiny.gui.components.globals.base_global_component import ScrutinyGUIBaseGlobalComponent
from scrutiny.gui.components.globals.varlist.varlist_component import VarListComponent
from scrutiny.gui.components.locals.watch.watch_component import WatchComponent
from scrutiny.gui.components.locals.continuous_graph.continuous_graph_component import ContinuousGraphComponent
from scrutiny.gui.components.locals.embedded_graph.embedded_graph_component import EmbeddedGraphComponent
from scrutiny.gui.components.locals.hmi.hmi_component import HMIComponent
from scrutiny.gui.components.globals.metrics.metrics_component import MetricsComponent
from scrutiny.gui.components.globals.math_builder.math_builder_component import MathBuilderComponent

from scrutiny.gui.core.user_messages_manager import UserMessagesManager
from scrutiny.gui.core.server_manager.server_manager import ServerManager
from scrutiny.gui.core.watchable_registry.watchable_registry import WatchableRegistry

from scrutiny import tools
from scrutiny.tools.typing import *


class MainWindow(QMainWindow):
    INITIAL_W = 1200
    INITIAL_H = 900

    ENABLED_GLOBALS_COMPONENTS: List[Type[ScrutinyGUIBaseGlobalComponent]] = [
        VarListComponent,
        MetricsComponent,
        MathBuilderComponent
    ]

    ENABLED_LOCAL_COMPONENTS: List[Type[ScrutinyGUIBaseLocalComponent]] = [
        WatchComponent,
        ContinuousGraphComponent,
        EmbeddedGraphComponent,
        HMIComponent
    ]

    _logger: logging.Logger

    _central_widget: QWidget

    _component_sidebar: ComponentSidebar
    _server_config_dialog: ServerConfigDialog
    _watchable_registry: WatchableRegistry
    _server_manager: ServerManager
    _menu_bar: MenuBar
    _status_bar: StatusBar
    _dashboard: Dashboard
    _local_server_runner: LocalServerRunner
    _server_sfd_manage_dialog: ServerSFDManagerDialog

    def __init__(self) -> None:
        super().__init__()

        self._logger = logging.getLogger(self.__class__.__name__)

        self.setWindowTitle(tr('Scrutiny Debugger'))
        self.setGeometry(self.centered(self.INITIAL_W, self.INITIAL_H))
        self.setWindowState(Qt.WindowState.WindowMaximized)

        self._watchable_registry = WatchableRegistry()
        self._server_manager = ServerManager(watchable_registry=self._watchable_registry)
        self._dashboard = Dashboard(self)
        self._local_server_runner = LocalServerRunner()

        self._make_main_zone()

        self._status_bar = StatusBar(self, server_manager=self._server_manager, local_server_runner=self._local_server_runner)
        self.setStatusBar(self._status_bar)

        self._menu_bar = MenuBar()
        self.setMenuBar(self._menu_bar)

        self._menu_bar.signals.info_about_click.connect(self.show_about)
        self._menu_bar.signals.info_user_guide_click.connect(self.show_user_guide)
        self._menu_bar.signals.dashboard_clear_click.connect(self._dashboard_clear_click)
        self._menu_bar.signals.dashboard_save_click.connect(self._dashboard_save_click)
        self._menu_bar.signals.dashboard_save_as_click.connect(self._dashboard_save_as_click)
        self._menu_bar.signals.dashboard_open_click.connect(self._dashboard_open_click)
        self._menu_bar.signals.dashboard_recent_open.connect(self._dashboard_recent_open_click)
        self._menu_bar.signals.server_firmwares_manage_click.connect(self.show_server_sfd_manage_dialog)
        self._menu_bar.signals.server_upload_values_click.connect(self._upload_value_set_file)
        self._menu_bar.signals.language_selected.connect(self._language_selected)

        self._menu_bar.set_dashboard_recents(self._dashboard.read_history())

        server_config_dialog = self._status_bar.get_server_config_dialog()

        self._server_sfd_manage_dialog = ServerSFDManagerDialog(server_manager=self._server_manager)
        UserMessagesManager.init()
        self._server_manager.signals.server_connected.connect(self._update_menubar_state)
        self._server_manager.signals.server_disconnected.connect(self._update_menubar_state)
        self._server_manager.signals.device_info_availability_changed.connect(self._update_menubar_state)
        self._server_manager.signals.device_ready.connect(self._update_menubar_state)
        self._server_manager.signals.device_disconnected.connect(self._update_menubar_state)

        self._update_menubar_state()

        if app_settings().start_local_server:
            port = app_settings().local_server_port
            server_config_dialog.set_local_server_port(port)
            server_config_dialog.set_server_type(ServerConfigDialog.ServerType.LOCAL)

            def start_local_server() -> None:
                self._local_server_runner.start(port)
            invoke_later(start_local_server)

        invoke_later(self._menu_bar.warm_up_menus, 500)  # Prevents lag when clicking the language menu

        if app_settings().auto_connect:
            invoke_later(self.start_server_manager)

    def centered(self, w: int, h: int) -> QRect:
        """Returns a rectangle centered in the screen of given width/height"""
        screen = self.screen()
        assert screen is not None
        return QRect(
            max((screen.geometry().width() - w), 0) // 2,
            max((screen.geometry().height() - h), 0) // 2,
            w, h)

    def show_about(self) -> None:
        dialog = AboutDialog()  # Modal
        dialog.setGeometry(self.centered(400, 200))
        dialog.exec()

    def show_user_guide(self) -> None:
        file = scrutiny.expected_user_guide_path()
        try:
            tools.open_file_or_raise(file)
        except FileNotFoundError as e:
            prompt.error_msgbox(tr("File not found"), tr("User guide missing. Expected to be at \"{file}\"").format(file=file))
        except Exception as e:
            prompt.exception_msgbox(e, tr("Failed to open user guide"), tr("Unexpected error while opening the manual"))

    def show_server_sfd_manage_dialog(self) -> None:
        if not self._server_sfd_manage_dialog.isVisible():
            self._server_sfd_manage_dialog.show()

    def _upload_value_set_file(self) -> None:
        filepath = prompt.get_open_filepath_from_last_save_dir(
            extension_with_dot=SerializableValueSet.DEFAULT_EXTENSION,
            title=tr("Open value set ({extension})").format(extension=SerializableValueSet.DEFAULT_EXTENSION)
        )
        if filepath is None:
            return

        value_set: Optional[SerializableValueSet] = None
        try:
            value_set = SerializableValueSet.from_file(filepath)
        except Exception as e:
            tools.log_exception(self._logger, e, "Failed to open value set file")
            prompt.exception_msgbox(e, tr("Failed to open"), tr("Failed to open {filepath}").format(filepath=filepath))
            return

        assert value_set is not None

        dialog = ValueImportDialog(value_set=value_set, server_manager=self._server_manager)
        dialog.exec()

    def _language_selected(self, lang_code_value: str) -> None:
        try:
            lang_code = LangCode(lang_code_value)
        except ValueError:
            return
        if lang_code == global_translator.get_language():
            return
        save_lang_preference(lang_code)
        language = global_translator.get_available_languages()[lang_code]
        message = global_translator.translate_with_lang(lang_code, "The language will be applied on the next startup.")
        prompt.success_msgbox(language.name, message)

    def _update_menubar_state(self) -> None:
        self._menu_bar.update_enable_disable_state(
            server_state=self._server_manager.get_server_state(),
            server_info=self._server_manager.get_server_info()
        )

    def _make_main_zone(self) -> None:
        self._central_widget = QWidget()
        self._central_widget.setContentsMargins(0, 0, 0, 0)
        self.setCentralWidget(self._central_widget)

        hlayout = QHBoxLayout(self._central_widget)
        hlayout.setContentsMargins(0, 0, 0, 0)
        hlayout.setSpacing(0)

        self._component_sidebar = ComponentSidebar(
            self,
            global_components=self.ENABLED_GLOBALS_COMPONENTS,
            local_components=self.ENABLED_LOCAL_COMPONENTS
        )
        self.addToolBar(Qt.ToolBarArea.LeftToolBarArea, self._component_sidebar)

        self._component_sidebar.insert_local_component.connect(self._dashboard.add_local_component)
        self._component_sidebar.show_global_component.connect(self._dashboard.create_or_show_global_component)

        hlayout.addWidget(self._dashboard)
        self._dashboard.make_default_dashboard()

        self._dashboard.signals.active_file_changed.connect(self._dashboard_active_file_changed_slot)

    def start_server_manager(self) -> None:
        """Start the server manager by emulating a click to the "connect" button """
        self._status_bar.update_content()  # Make sure the connect button is enabled if it can
        self._status_bar.emulate_connect_click()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._server_manager.exit()
        self._watchable_registry.clear()
        self._dashboard.exit()
        self._local_server_runner.stop()
        gui_persistent_data.save()  # Not supposed to raise
        super().closeEvent(event)

    def _dashboard_clear_click(self) -> None:
        self._dashboard.make_default_dashboard()

    def _dashboard_save_click(self) -> None:
        self._dashboard.save_active_or_prompt()

    def _dashboard_save_as_click(self) -> None:
        self._dashboard.save_with_prompt()

    def _save_before_open_question(self) -> None:
        if self._dashboard.local_components_count() > 0:
            require_save = prompt.yes_no_question(tr("Do you want to save the actual dashboard?"), tr("Save?"))
            if require_save:
                self._dashboard.save_with_prompt()

    def _dashboard_open_click(self) -> None:
        self._save_before_open_question()
        self._dashboard.open_with_prompt()

    def _dashboard_recent_open_click(self, filepath: str) -> None:
        self._save_before_open_question()
        self._dashboard.open(Path(filepath))

    def get_server_manager(self) -> ServerManager:
        return self._server_manager

    def get_watchable_registry(self) -> WatchableRegistry:
        return self._watchable_registry

    def _dashboard_active_file_changed_slot(self) -> None:
        file = self._dashboard.get_active_file()
        if file is None:
            self.setWindowTitle("")
        else:
            self.setWindowTitle(file.name)

        self._menu_bar.set_dashboard_recents(self._dashboard.read_history())
