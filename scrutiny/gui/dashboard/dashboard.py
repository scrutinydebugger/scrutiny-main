#    dashboard.py
#        The Scrutiny Dashboard. Main feature allowing to display Components.
#        Uses Qt Advanced Docking System. Supports save/reload
#
#   - License : MIT - See LICENSE file
#   - Project : Scrutiny Debugger (github.com/scrutinydebugger/scrutiny-main)
#
#    Copyright (c) 2025 Scrutiny Debugger

__all__ = ['Dashboard']

import logging
from dataclasses import dataclass
import os
from uuid import uuid4
import json
from datetime import datetime
from pathlib import Path
import gc
import sys
import functools

from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QInputDialog, QLineEdit, QApplication
from PySide6.QtCore import Qt, QSize, QObject, Signal, QTimer
from PySide6.QtGui import QKeyEvent, QContextMenuEvent, QMouseEvent

import PySide6QtAds as QtAds
import shiboken6

import scrutiny
from scrutiny.gui.components.locals.base_local_component import ScrutinyGUIBaseLocalComponent
from scrutiny.gui.components.globals.base_global_component import ScrutinyGUIBaseGlobalComponent
from scrutiny.gui.components.base_component import ScrutinyGUIBaseComponent
from scrutiny.gui.components.globals.varlist.varlist_component import VarListComponent
from scrutiny.gui.components.globals.metrics.metrics_component import MetricsComponent
from scrutiny.gui.components.globals.math_builder.math_builder_component import MathBuilderComponent
from scrutiny.gui.component_app_interface import AbstractComponentAppInterface

from scrutiny.gui.dashboard import dashboard_file_format
from scrutiny.gui.app_settings import app_settings
from scrutiny.gui.core.persistent_data import gui_persistent_data
from scrutiny.gui.core.watchable_registry.watchable_registry import WatchableRegistry
from scrutiny.gui.core.watchable_registry.common import RegistryNodeType
from scrutiny.gui.core.watchable_registry.fqn import FQN
from scrutiny.gui.core.server_manager.server_manager import ServerManager

from scrutiny.gui.widgets.scrutiny_qmenu import ScrutinyQMenu

from scrutiny import tools
from scrutiny.gui.tools import prompt
from scrutiny.gui.lang.translator import tr
from scrutiny.gui.tools.opengl import prepare_for_opengl
from scrutiny.gui.tools.invoker import invoke_later
from scrutiny.gui.tools.shiboken_ref_keeper import ShibokenRefKeeper
from scrutiny.gui.themes import scrutiny_get_theme
from scrutiny.tools.typing import *
from scrutiny.gui import assets


if TYPE_CHECKING:
    from scrutiny.gui.main_window import MainWindow


class ComponentAppInterface(AbstractComponentAppInterface):
    """This class is a handle for the components to access the GUI application.
    A component should use this interface to do something else than managing itself,
    like accessing the watchable registry or making a request to the server"""

    _dashboard: "Dashboard"
    server_manager: ServerManager
    watchable_registry: WatchableRegistry

    def __init__(self, dashboard: "Dashboard", server_manager: ServerManager, watchable_registry: WatchableRegistry) -> None:
        self._dashboard = dashboard
        self.server_manager = server_manager
        self.watchable_registry = watchable_registry

    def reveal_source_from_fqn(self, fqn: str) -> None:
        self._dashboard.request_reveal_source_from_fqn(fqn)


class ScrutinyDockWidget(QtAds.CDockWidget):
    """An extension of the QT Advanced Docking System CDockWidget with some additional default behaviors"""

    @tools.copy_type(QtAds.CDockWidget.__init__)
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

        # When our tab is being shown, auto set the focus to the dock widget. Allow the user to do Ctrl+W, W, W, W
        self.tabWidget().activeTabChanged.connect(self._set_focus, Qt.ConnectionType.QueuedConnection)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        modifiers = event.modifiers()
        if modifiers == Qt.KeyboardModifier.ControlModifier:
            if event.key() == Qt.Key.Key_W:
                self.dockManager().removeDockWidget(self)
                event.accept()

        super().keyPressEvent(event)

    def _set_focus(self) -> None:
        if self.tabWidget().isActiveTab():
            self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)


@dataclass(slots=True)
class SplitterAndSizePair:
    splitter: QtAds.CDockSplitter
    sizes: List[int]


@dataclass(slots=True)
class BuildSplitterRecursiveMutableData:
    splitter_sizes: List[SplitterAndSizePair]


@dataclass(slots=True)
class BuildSplitterRecursiveImmutableData:
    name_suffix: str
    top_level: bool


def tab_context_menu(dock_widget: QtAds.CDockWidget,
                     rename: bool = True,
                     detach: bool = True,
                     pin_to: bool = True,
                     unpin: bool = True,
                     close: bool = True) -> ScrutinyQMenu:
    """Creates a context menu when the user for when the user right-click a tab."""
    menu = ScrutinyQMenu()
    dock_widget.setAsCurrentTab()
    component = cast(ScrutinyGUIBaseComponent, dock_widget.widget())
    is_autohide = dock_widget.dockAreaWidget().isAutoHide()    # Check dockarea. dock_widget.isautoHide is buggy. See bug #739

    if rename:
        if isinstance(component, ScrutinyGUIBaseLocalComponent):
            action_rename = menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.TextEdit), "Rename")

            def rename_slot() -> None:
                if dock_widget.isClosed():
                    return
                new_name, changed = QInputDialog.getText(dock_widget, "Rename tab", "New name",
                                                         echo=QLineEdit.EchoMode.Normal, text=dock_widget.windowTitle())
                if changed:
                    dock_widget.setWindowTitle(new_name)
            action_rename.triggered.connect(rename_slot)

    if detach:
        detach_action = menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.Window), "Detach")
        detach_action.triggered.connect(dock_widget.setFloating)

    if pin_to:
        pin_to_action = menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.Pin), "Pin to")
        pin_to_menu = ScrutinyQMenu(menu)
        pin_to_action.setMenu(pin_to_menu)
        pin_to_left_action = pin_to_menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.SidebarLeft), "Left")
        pin_to_right_action = pin_to_menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.SidebarRight), "Right")
        pin_to_top_action = pin_to_menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.SidebarTop), "Top")
        pin_to_bottom_action = pin_to_menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.SidebarBottom), "Bottom")

        def pin_left_slot() -> None:
            dock_widget.setAutoHide(True, QtAds.SideBarLeft)

        def pin_right_slot() -> None:
            dock_widget.setAutoHide(True, QtAds.SideBarRight)

        def pin_top_slot() -> None:
            dock_widget.setAutoHide(True, QtAds.SideBarTop)

        def pin_bottom_slot() -> None:
            dock_widget.setAutoHide(True, QtAds.SideBarBottom)

        pin_to_left_action.triggered.connect(pin_left_slot)
        pin_to_right_action.triggered.connect(pin_right_slot)
        pin_to_top_action.triggered.connect(pin_top_slot)
        pin_to_bottom_action.triggered.connect(pin_bottom_slot)

        if is_autohide:
            location = dock_widget.autoHideLocation()
            if location == QtAds.SideBarLeft:
                pin_to_left_action.setDisabled(True)
            if location == QtAds.SideBarRight:
                pin_to_right_action.setDisabled(True)
            if location == QtAds.SideBarTop:
                pin_to_top_action.setDisabled(True)
            if location == QtAds.SideBarBottom:
                pin_to_bottom_action.setDisabled(True)

    if unpin:
        if is_autohide:
            unpin_action = menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.Unpin), "Unpin")

            def unpin_slot() -> None:
                dock_widget.setAutoHide(False, QtAds.SideBarNone)
            unpin_action.triggered.connect(unpin_slot)

    if close:
        close_action = menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.RedX), "Close")

        def close_slot() -> None:
            if dock_widget.isClosed():
                return
            dock_area = dock_widget.dockAreaWidget()
            if dock_area is None:
                return
            dock_area.dockManager().removeDockWidget(dock_widget)
        close_action.triggered.connect(close_slot)

    return menu


class ScrutinyDockWidgetSideTab(QtAds.ads.CAutoHideTab):
    """Extension of the QT Advanced Docking system Side tab with custom context menu"""

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        event.accept()
        dock_widget = self.dockWidget()
        if dock_widget is None:
            return

        menu = tab_context_menu(dock_widget)
        if len(menu.actions()) > 0:
            menu.exec_and_disconnect_triggered(self.mapToGlobal(event.pos()))


class ScrutinyDockAreaTitleBar(QtAds.CDockAreaTitleBar):
    """Extension of QT Advanced docking system CDockAreaTitleBar to override some default behaviors that we don't want"""

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        pass    # No menu on the title bar. Remove the default "Close Group". Not necessary. Don't bloat the UI

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        pass    # Prevent default behavior that can detach a window


class ScrutinyDockWidgetTab(QtAds.CDockWidgetTab):
    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        # Force do nothing.
        # Prevent the default behavior of detaching the window.
        # a flag can prevent that behavior in 4.4.0
        # (https://github.com/githubuser0xFFFF/Qt-Advanced-Docking-System/commit/7245dced8452ad8aa62297b9a00d47ffe43c4a5e)
        # We don't have it in Python as of today
        pass

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        event.accept()
        dock_widget = self.dockWidget()
        if dock_widget is None:
            return

        menu = tab_context_menu(dock_widget)
        if len(menu.actions()) > 0:
            menu.exec_and_disconnect_triggered(self.mapToGlobal(event.pos()))


class CustomFactoryPython311Minus(QtAds.CDockComponentsFactory):
    """This class instruct QTads how to create the components used in the dashboard.
    Require additional handling because QTAds does not keep ownership of the element it creates. we need to manage the reference
    lifetime in python"""
    _shiboken_storage: ShibokenRefKeeper
    _shiboken_prune_timer: QTimer
    # No reference of the python object is kept in the PyQtADS layer.
    # If we don't store it here, python garbage collector will destroy it
    # QtAds thinks it has ownership and will use it blindly
    # QtAds will also delete the internal C++ object on widget deletion.
    # Periodic prunes of the storage will then delete the python object

    @tools.copy_type(QtAds.CDockComponentsFactory.__init__)
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._shiboken_storage = ShibokenRefKeeper()

        self._shiboken_prune_timer = QTimer()
        self._shiboken_prune_timer.setInterval(2000)
        self._shiboken_prune_timer.timeout.connect(self._shiboken_storage.prune)
        self._shiboken_prune_timer.start()

    def createDockWidgetTab(self, DockWidget: QtAds.CDockWidget) -> QtAds.CDockWidgetTab:
        tab = ScrutinyDockWidgetTab(DockWidget, None)
        self._shiboken_storage.insert(tab)  # Keep a reference. QtAds expect the factory to be the owner, but is not responsible to delete
        return tab

    def createDockAreaTitleBar(self, DockArea: QtAds.CDockAreaWidget) -> QtAds.CDockAreaTitleBar:
        titlebar = ScrutinyDockAreaTitleBar(DockArea)
        self._shiboken_storage.insert(titlebar)  # Keep a reference. QtAds expect the factory to be the owner, but is not responsible to delete
        return titlebar

    def createDockWidgetSideTab(self, DockWidget: QtAds.CDockWidget) -> QtAds.ads.CAutoHideTab:
        sidetab = ScrutinyDockWidgetSideTab(DockWidget)
        self._shiboken_storage.insert(sidetab)  # Keep a reference. QtAds expect the factory to be the owner, but is not responsible to delete
        return sidetab


class CustomFactoryPython312Plus(QtAds.CDockComponentsFactory):
    """This class instruct QTads how to create the components used in the dashboard."""

    def createDockWidgetTab(self, DockWidget: QtAds.CDockWidget) -> QtAds.CDockWidgetTab:
        return ScrutinyDockWidgetTab(DockWidget, None)

    def createDockAreaTitleBar(self, DockArea: QtAds.CDockAreaWidget) -> QtAds.CDockAreaTitleBar:
        return ScrutinyDockAreaTitleBar(DockArea)

    def createDockWidgetSideTab(self, DockWidget: QtAds.CDockWidget) -> QtAds.ads.CAutoHideTab:
        return ScrutinyDockWidgetSideTab(DockWidget)


if sys.version_info < (3, 12):
    CustomFactory = CustomFactoryPython311Minus
else:
    CustomFactory = CustomFactoryPython312Plus


class Dashboard(QWidget):
    """The main GUI dashboard"""
    class _Signals(QObject):
        active_file_changed = Signal()

    FILE_EXT = ".scdb"
    FILE_FORMAT_VERSION = 1
    MAX_FILE_SIZE_TO_LOAD = 64 * 1024 * 1024
    RECENT_HISTORY_SIZE = 10
    STORAGE_NAMESPACE = "dashboard"

    _main_window: "MainWindow"
    _dock_manager: QtAds.CDockManager
    _component_instances: Dict[str, ScrutinyGUIBaseComponent]
    _logger: logging.Logger
    _signals: _Signals
    _component_app_interface: ComponentAppInterface

    _active_file: Optional[Path]
    _factory: CustomFactory

    def __init__(self, main_window: "MainWindow") -> None:
        super().__init__(main_window)
        self._main_window = main_window
        self._active_file = None
        self._signals = self._Signals()
        self._component_app_interface = ComponentAppInterface(  # Glue code between dashboard and global services
            dashboard=self,
            server_manager=self._main_window.get_server_manager(),
            watchable_registry=self._main_window.get_watchable_registry()
        )

        self._logger = logging.getLogger(self.__class__.__name__)
        self._component_instances = {}

        dock_conainer = QWidget()

        QtAds.CDockManager.setConfigFlag(QtAds.CDockManager.OpaqueSplitterResize)
        QtAds.CDockManager.setConfigFlag(QtAds.CDockManager.FloatingContainerHasWidgetTitle)
        QtAds.CDockManager.setConfigFlag(QtAds.CDockManager.XmlCompressionEnabled, False)
        QtAds.CDockManager.setAutoHideConfigFlags(QtAds.CDockManager.DefaultAutoHideConfig)
        self._dock_manager = QtAds.CDockManager(dock_conainer)
        self._factory = CustomFactory()
        self._dock_manager.setComponentsFactory(self._factory)
        self._dock_manager.setStyleSheet("")

        def configure_new_window(win: QtAds.CFloatingDockContainer) -> None:
            flags = win.windowFlags()
            flags |= Qt.WindowType.WindowMinimizeButtonHint
            flags |= Qt.WindowType.WindowCloseButtonHint
            # Negate flags by forcing 32bits wide. Python keeps the same number of bit with operator~
            flags &= (0xFFFFFFFF ^ Qt.WindowType.WindowStaysOnTopHint)
            flags &= (0xFFFFFFFF ^ Qt.WindowType.FramelessWindowHint)
            win.setWindowFlags(flags)

        self._dock_manager.floatingWidgetCreated.connect(configure_new_window)
        self._dock_manager.dockWidgetAboutToBeRemoved.connect(self._destroy_widget)

        dock_vlayout = QVBoxLayout(dock_conainer)
        dock_vlayout.setContentsMargins(0, 0, 0, 0)
        dock_vlayout.addWidget(self._dock_manager)

        layout = QHBoxLayout(self)
        layout.addWidget(dock_conainer)


# region Public API


    @property
    def signals(self) -> _Signals:
        return self._signals

    def local_components_count(self) -> int:
        count = 0
        for component in self._component_instances.values():
            if isinstance(component, ScrutinyGUIBaseLocalComponent):
                count += 1
        return count

    def get_active_file(self) -> Optional[Path]:
        return self._active_file

    def read_history(self) -> List[Path]:
        """Read a list of recently opened files from the persistent storage"""
        ns = gui_persistent_data.get_namespace(self.STORAGE_NAMESPACE)
        history_as_str = ns.get_list_str('history', [])
        seen: Set[str] = set()
        history: List[Path] = []
        for path in history_as_str:
            if os.path.isfile(path) and path not in seen:
                seen.add(path)
                history.append(Path(path))

        if len(history) > self.RECENT_HISTORY_SIZE:
            history = history[0: self.RECENT_HISTORY_SIZE]
        return history

    def set_history(self, history: List[Path]) -> None:
        """Writes the list of recently opened files in the persistent storage"""
        seen: Set[Path] = set()
        history_str: List[str] = []
        for path in history:
            if os.path.isfile(path) and path not in seen:
                seen.add(path)
                history_str.append(str(path))

        if len(history_str) > self.RECENT_HISTORY_SIZE:
            history_str = history_str[0: self.RECENT_HISTORY_SIZE]
        ns = gui_persistent_data.get_namespace(self.STORAGE_NAMESPACE)
        ns.set_list_str('history', history_str)

    def create_or_show_global_component(self, component_class: Type[ScrutinyGUIBaseGlobalComponent], show: bool = True) -> Optional[QtAds.CDockWidget]:
        """Either create a new global component or highlight it if it already exists"""
        assert issubclass(component_class, ScrutinyGUIBaseGlobalComponent)
        dock_widget = self._dock_manager.findDockWidget(component_class.__name__)   # try to find

        # Create
        if dock_widget is None:    # Create
            dock_widget = self._create_new_component(component_class)
            if dock_widget is None:
                return None
            component = dock_widget.widget()
            assert component is not None
            auto_hide_container = self._dock_manager.addAutoHideDockWidget(QtAds.SideBarRight, dock_widget)
            auto_hide_container.setSize(component.sizeHint().width())

        if show:
            is_autohide = self._is_autohide(dock_widget)    # Use this to avoid QtADS bug

            # The user may have moved it, no assumption on type of container.
            if is_autohide:
                auto_hide_container = dock_widget.autoHideDockContainer()
                auto_hide_container.collapseView(False)
            # We could use dock_Widget.raise() too for both floating and tabbed.
            elif dock_widget.isFloating():
                floating_container = dock_widget.floatingDockContainer()
                floating_container.activateWindow()
            elif dock_widget.isTabbed():
                dock_widget.setAsCurrentTab()
            else:
                pass  # Alone in the main container or an unknown condition.

        return dock_widget

    def add_local_component(self, component_class: Type[ScrutinyGUIBaseLocalComponent]) -> Optional[QtAds.CDockWidget]:
        """Add a component to the dashboard. Called by the ComponentSidebar"""
        ads_dock_widget = self._create_new_component(component_class=component_class)
        if ads_dock_widget is not None:
            self._add_widget_to_default_location(ads_dock_widget)
        return ads_dock_widget

    def make_default_dashboard(self) -> None:
        self.clear()
        self.create_or_show_global_component(VarListComponent, show=False)
        self.create_or_show_global_component(MetricsComponent, show=False)
        self.create_or_show_global_component(MathBuilderComponent, show=False)
        self._set_active_file(None)

    def exit(self) -> None:
        self._dock_manager.deleteLater()

    def save(self, filepath: Path, exceptions: bool = False) -> None:
        """Export the actual dashboard to a file that can be reloaded later"""
        saved_component_list: List[ScrutinyGUIBaseComponent] = []
        try:
            dashboard_struct = dashboard_file_format.SerializableDashboard(
                main_container=dashboard_file_format.serialize_container(self._dock_manager, saved_component_list),
                windows=[],  # Added below
                file_version=1,
                scrutiny_version=scrutiny.__version__,
                metadata={
                    'created_on': datetime.now().astimezone().strftime(r'%Y-%m-%d %H:%M:%S')
                }
            )

            ads_floating_dock_containers = self._dock_manager.floatingWidgets()
            for ads_floating_dock_container in ads_floating_dock_containers:
                serializable_window = dashboard_file_format.serialize_floating_container(ads_floating_dock_container, saved_component_list)
                dashboard_struct.windows.append(serializable_window)

            dashboard_json = json.dumps(dashboard_struct.to_dict(), indent=None, separators=(',', ':'))

        except Exception as e:
            tools.log_exception(self._logger, e, "Internal error while saving the dashboard")
            prompt.exception_msgbox(title="Error while saving", exception=e, message="Internal error while saving the dashboard")
            if exceptions:
                raise e
            return

        try:
            with open(filepath, 'wb') as f:
                f.write(dashboard_json.encode('utf8'))
            self._set_active_file(filepath)
        except Exception as e:
            prompt.exception_msgbox(title="Failed to save dashboard", exception=e, message="Failed to save dashboard")
            tools.log_exception(self._logger, e, "Failed to save")
            if exceptions:
                raise e
            return

        for component in saved_component_list:
            try:
                component.saved()
            except Exception as e:
                tools.log_exception(self._logger, e, "Internal error while saving the dashboard")
                prompt.exception_msgbox(title="Error while saving", exception=e, message="Internal error while saving the dashboard")
                if exceptions:
                    raise e

    def save_with_prompt(self, exceptions: bool = False) -> None:
        """Save the active dashboard to a new file. Ask the user for the file"""
        filepath = prompt.get_save_filepath_from_last_save_dir(self.FILE_EXT)
        if filepath is None:
            return

        return self.save(filepath, exceptions)

    def save_active_or_prompt(self, exceptions: bool = False) -> None:
        """Save the active dashboard. Overwrite the active file or do a save_as if no dashboard is active (open) """
        if self._active_file is not None:
            if os.path.isfile(self._active_file):
                overwrite = prompt.warning_yes_no_question(
                    title=tr("File already exists"),
                    msg=tr("File {name} already exist. Overwrite?").format(name=self._active_file.name)
                )

                if overwrite:
                    self.save(self._active_file, exceptions)
                else:
                    self.save_with_prompt(exceptions)
        else:
            self.save_with_prompt(exceptions)

    def clear(self) -> None:
        """Removes everything from the dashboard.
        The ADS internal map maps object name to the widget. title is used if no object name is explicitly set before registration.
        Colliding names may cause this map to not return all the references, leaving some stray widget after clear.
        """
        self._component_app_interface.watchable_registry.clear_all_math_content()
        dock_widgets = self._dock_manager.dockWidgetsMap()
        for title, dock_widget in dock_widgets.items():
            self._dock_manager.removeDockWidget(dock_widget)

    def open_with_prompt(self, exceptions: bool = False) -> None:
        """Select a file form the filesystem and reload a dashboard from it"""
        filepath = prompt.get_open_filepath_from_last_save_dir(self.FILE_EXT)
        if filepath is None:
            return

        return self.open(filepath, exceptions)

    def open(self, filepath: Path, exceptions: bool = False) -> None:
        if not os.path.isfile(filepath):
            prompt.error_msgbox(tr("File not found"), tr("File {filepath} does not exist").format(filepath=filepath))
            if exceptions:
                raise FileNotFoundError(f"File {filepath} does not exist")
            return

        filesize = os.path.getsize(filepath)
        if filesize > self.MAX_FILE_SIZE_TO_LOAD:
            msg = tr("File {filepath} has a size of {filesize} bytes. This is unusual for a dashboard.\n Will not load. (max={max_size}).").format(
                filepath=filepath, filesize=filesize, max_size=self.MAX_FILE_SIZE_TO_LOAD)
            prompt.error_msgbox(tr("File too big"), msg)
            if exceptions:
                raise RuntimeError(msg)
            return

        self._restore_from_file(filepath, exceptions)

    def dock_manager(self) -> QtAds.CDockManager:
        return self._dock_manager

    def request_reveal_source_from_fqn(self, fqn: str) -> None:
        parsed_fqn = FQN.parse(fqn)
        if parsed_fqn.node_type.is_server_node():
            dock_widget = self.create_or_show_global_component(VarListComponent, show=True)
            if dock_widget is not None:
                varlist = cast(Optional[ScrutinyGUIBaseComponent], dock_widget.widget())
                assert isinstance(varlist, VarListComponent)
                varlist.reveal_fqn(fqn)
        elif parsed_fqn.node_type == RegistryNodeType.Math:
            dock_widget = self.create_or_show_global_component(MathBuilderComponent, show=True)
            if dock_widget is not None:
                math_builder = cast(Optional[ScrutinyGUIBaseComponent], dock_widget.widget())
                assert isinstance(math_builder, MathBuilderComponent)
                math_builder.reveal_fqn(fqn)
        else:
            raise TypeError(f"Unsupported node type: {parsed_fqn.node_type.name}")


# endregion

# region Internal


    def _is_autohide(self, dock_widget: QtAds.CDockWidget) -> bool:
        # Workaround for bug #739 : https://github.com/githubuser0xFFFF/Qt-Advanced-Docking-System/issues/739
        return dock_widget.dockAreaWidget().isAutoHide()     # Do not use dock_widget.isAutoHide(), see bug above

    def _set_active_file(self, filepath: Optional[Path]) -> None:
        changed = False
        if filepath != self._active_file:
            changed = True
        self._active_file = filepath

        if changed:
            if filepath is not None:
                history = self.read_history()
                history.insert(0, filepath)
                self.set_history(history)  # duplicates auto-removed
            self._signals.active_file_changed.emit()

    def _configure_new_dock_widget(self, widget: QtAds.CDockWidget) -> None:
        if app_settings().opengl_enabled:
            prepare_for_opengl(widget)

    def _create_new_component(self, component_class: Type[ScrutinyGUIBaseComponent]) -> Optional[QtAds.CDockWidget]:
        """Create a new component and initializes it
        :param component_class: The class that represent the component (inheriting ScrutinyGUIBaseComponent)
        """
        if issubclass(component_class, ScrutinyGUIBaseGlobalComponent):
            searched_widget = self._dock_manager.findDockWidget(component_class.__name__)
            if searched_widget is not None:
                raise RuntimeError(f"Global component {component_class.__name__} already exists")
            name = component_class.__name__

        elif issubclass(component_class, ScrutinyGUIBaseLocalComponent):
            def make_instance_name(component_class: Type[ScrutinyGUIBaseComponent], instance_number: int) -> str:
                return f'{component_class.__name__}_{instance_number}'

            instance_number = 0
            name = make_instance_name(component_class, instance_number)
            while name in self._component_instances:
                instance_number += 1
                name = make_instance_name(component_class, instance_number)
        else:
            raise NotImplementedError("Unknown component type")

        try:
            widget = component_class(
                main_window=self._main_window,
                instance_name=name,
                app_interface=self._component_app_interface
            )
        except Exception as e:
            tools.log_exception(self._logger, e, f"Failed to create a dashboard component of type {component_class.__name__}")
            return None

        dock_widget = ScrutinyDockWidget(self._dock_manager, component_class.get_name())
        self._configure_new_dock_widget(dock_widget)
        if widget.instance_name in self._dock_manager.dockWidgetsMap():
            self._logger.error(f"Duplicate dashboard instance name {widget.instance_name}.")
        dock_widget.setObjectName(widget.instance_name)  # Name required to be unique by QT ADS.
        dock_widget.setFeature(QtAds.CDockWidget.CustomCloseHandling, True)
        dock_widget.setWidget(widget)
        dock_widget.visibilityChanged.connect(widget.visibilityChanged)  # Pass down the event
        dock_widget.closeRequested.connect(functools.partial(self._dock_widget_close_requested_slot, dock_widget))

        try:
            self._logger.debug(f"Setuping component {widget.instance_name}")
            widget.setup()

        except Exception as e:
            tools.log_exception(
                self._logger, e, f"Exception while setuping component of type {component_class.__name__} (instance name: {widget.instance_name}).")
            with tools.SuppressException():
                widget.teardown()
            widget.deleteLater()
            dock_widget.deleteLater()
            return None

        def ready_if_not_deleted() -> None:
            # If the component is created but unused (deleted at func exit)
            if shiboken6.isValid(widget):
                self._logger.debug(f"Invoking ready() on {widget.instance_name}")
                widget.ready()

                # If the widget has been created by reloading a dashboard (.scdb)
                # There might be a pending state waiting to be reloaded.
                # The state may be attached after creation. So we make the check in the ready func.
                if widget.has_pending_state_to_reload():
                    component_name = f"\"{dock_widget.tabWidget().text()}\" (type={component_class.__name__})"
                    self._logger.debug(f"Reloading state of {widget.instance_name}")

                    with tools.LogException(self._logger, Exception, f"Failed to reload the state of component {component_name}"):
                        fully_valid = widget.reload_pending_state()
                        if not fully_valid:
                            self._logger.warning(f"State of component {component_name} was not fully reloaded. Some content was not valid")

        self._component_instances[name] = widget

        invoke_later(ready_if_not_deleted)

        return dock_widget

    def _create_placeholder_dock_widget(self, title: Optional[str] = None) -> QtAds.CDockWidget:
        # We use placeholder dock widget to trigger the creation of splitters and windows with QTAds.
        # There is no public API to create the layout without inserting a widget
        if title is None:
            title = "placeholder"
        dock_widget = QtAds.CDockWidget(self._dock_manager, title)
        dock_widget.setObjectName(uuid4().hex)
        self._configure_new_dock_widget(dock_widget)
        return dock_widget

    def _create_dock_widget_from_component_serialized(self, s_component: dashboard_file_format.SerializableComponent) -> Optional[QtAds.CDockWidget]:
        component_class = ScrutinyGUIBaseComponent.class_from_type_id(s_component.type_id)
        if component_class is None:
            self._logger.warning(f"Unknown dashboard component : id={s_component.type_id}")
            return None

        if issubclass(component_class, ScrutinyGUIBaseGlobalComponent):
            component_dock_widget = self.create_or_show_global_component(component_class)
        else:
            component_dock_widget = self._create_new_component(component_class)

        if component_dock_widget is not None:
            component_dock_widget.tabWidget().setText(s_component.title)
            component = cast(Optional[ScrutinyGUIBaseComponent], component_dock_widget.widget())
            assert component is not None

            component.attach_pending_state_to_reload(s_component.state)

        return component_dock_widget

    def _add_widget_to_default_location(self, dock_widget: QtAds.CDockWidget) -> None:
        component = cast(ScrutinyGUIBaseComponent, dock_widget.widget())
        if component is None:
            self._logger.error("Dock widget has no component widget")
            return

        if isinstance(component, ScrutinyGUIBaseGlobalComponent):
            self._dock_manager.addAutoHideDockWidget(QtAds.SideBarRight, dock_widget)
        else:
            add_to_focused_area = False
            focused_dock_widget = self._get_focused_dock_widget()
            if focused_dock_widget is not None:
                if not self._is_autohide(focused_dock_widget):    # Use this to avoid QtADS bug
                    add_to_focused_area = True
            if add_to_focused_area:
                assert focused_dock_widget is not None
                self._dock_manager.addDockWidgetTabToArea(dock_widget, focused_dock_widget.dockAreaWidget())
            else:
                self._dock_manager.addDockWidgetTab(QtAds.TopDockWidgetArea, dock_widget)

    def _get_focused_dock_widget(self) -> Optional[QtAds.CDockWidget]:
        widget = QApplication.focusWidget()
        while widget is not None:
            if isinstance(widget, QtAds.CDockWidget):
                return widget
            widget = cast(Optional[QWidget], widget.parent())
        return None

    def _destroy_widget(self, dock_widget: QtAds.CDockWidget) -> None:
        """Handle deletion of widget. Either when "close" is clicked or programmatically removed with dock_manager.removeDockWidget()"""
        component = dock_widget.widget()
        if component is None:
            return

        if not isinstance(component, ScrutinyGUIBaseComponent):
            return

        if component.instance_name in self._component_instances:
            del self._component_instances[component.instance_name]

        if not shiboken6.isValid(component):
            self._logger.warning("Cannot teardown widget, already deleted")
            return

        try:
            self._logger.debug(f"Tearing down component {component.instance_name}")
            component.teardown()
        except Exception as e:
            tools.log_exception(
                self._logger, e, f"Exception while tearing down component {component.__class__.__name__} (instance name: {component.instance_name})")

        gc.collect()
        invoke_later(functools.partial(self._check_referer_count, component))

    def _check_referer_count(self, component: ScrutinyGUIBaseComponent) -> None:
        if self._logger.isEnabledFor(logging.DEBUG):
            referer_count = len(gc.get_referrers(component))
            if referer_count > 2:
                self._logger.warning(
                    f"Component {component.instance_name} has {referer_count} referrer after teardown. Only 1 should remain.")

    def _dock_widget_close_requested_slot(self, dock_widget: QtAds.CDockWidget) -> None:
        component = cast(ScrutinyGUIBaseComponent, dock_widget.widget())
        must_remove = True
        if component.has_unsaved_changes():
            must_remove = prompt.warning_yes_no_question(
                tr("Tab \"{title}\" has unsaved change.\nAre you sure you want to close it?").format(title=dock_widget.windowTitle()),
                tr("Are you sure?"))

        if must_remove:
            self._dock_manager.removeDockWidget(dock_widget)    # Will invoke dockWidgetAboutToBeRemoved -> _destroy_widget()

# endregion

# region Restore
    def _restore_from_file(self, filepath: Path, exceptions: bool = False) -> None:
        """reload a dashboard from a file. Clears the actual dashboard"""
        try:
            with open(filepath, 'rb') as f:
                json_decoded = json.load(f)
                serialized_dashboard = dashboard_file_format.SerializableDashboard.from_dict(json_decoded)
        except Exception as e:
            prompt.exception_msgbox(title=tr("Failed to open dashboard"), exception=e,
                                    message=tr("Failed to parse the dashboard file. JSON is invalid"))
            tools.log_exception(self._logger, e, "Failed to open")
            if exceptions:
                raise e
            return

        self.clear()    # Also clear all math watchables
        self._restore_splitpane_recursive(serialized_dashboard.main_container.root_splitter)
        self._restore_sidebar_components(self._dock_manager, serialized_dashboard.main_container.sidebar_components)

        for window in serialized_dashboard.windows:
            placeholder = self._create_placeholder_dock_widget()
            ads_floating_container = self._dock_manager.addDockWidgetFloating(placeholder)
            ads_floating_container.resize(QSize(window.width, window.height))
            self._restore_splitpane_recursive(window.container.root_splitter, first_ads_dock_area=placeholder.dockAreaWidget())
            self._restore_sidebar_components(ads_floating_container.dockContainer(), window.container.sidebar_components)
            self._dock_manager.removeDockWidget(placeholder)

        self._set_active_file(filepath)

    def _restore_splitpane_recursive(self,
                                     s_splitter: dashboard_file_format.SerializableSplitter,
                                     first_ads_dock_area: Optional[QtAds.CDockAreaWidget] = None,
                                     mutable_data: Optional[BuildSplitterRecursiveMutableData] = None,
                                     immutable_data: Optional[BuildSplitterRecursiveImmutableData] = None
                                     ) -> None:
        """ Recreate a dashboard top level container by performing a series of AddDockWidget.

        We do not have access to internal ADS function to create splitters and containers, so we rely on a workaround
        that consist of adding a series of placeholders widget to create dock areas, fill the dock area then delete the placeholder.

        Mutable data is shared for each recursive call.
        Immutable data is copied for each sub call
        """

        # Top level. Create the data that passes down
        if mutable_data is None:
            mutable_data = BuildSplitterRecursiveMutableData(
                splitter_sizes=[]
            )
        if immutable_data is None:
            immutable_data = BuildSplitterRecursiveImmutableData(name_suffix="", top_level=True)

        # The area to add the widgets
        if s_splitter.orientation == dashboard_file_format.SplitterOrientation.VERTICAL:
            ads_area_direction = QtAds.BottomDockWidgetArea
        elif s_splitter.orientation == dashboard_file_format.SplitterOrientation.HORIZONTAL:
            ads_area_direction = QtAds.RightDockWidgetArea
        else:
            raise RuntimeError("Unknown splitter orientation")

        children_count = len(s_splitter.content)
        ads_dock_areas: List[QtAds.CDockAreaWidget] = []     # The areas that contains the placeholder that we create for this splitter
        placeholder_widgets: List[QtAds.CDockWidget] = []    # The placeholder that we create

        # First insert goes on top of the parent
        insert_dock_area = first_ads_dock_area
        insert_direction = QtAds.CenterDockWidgetArea

        # For each area in the splitter
        for i in range(children_count):

            # First, we create a placeholder and add it
            new_suffix = f"{immutable_data.name_suffix}_{i}"
            ads_placeholder_widget = self._create_placeholder_dock_widget(f"placeholder_{new_suffix}")
            placeholder_widgets.append(ads_placeholder_widget)

            if i > 0:
                # Lay out all subsequent siblings next to the last one added
                insert_dock_area = ads_dock_areas[-1]
                insert_direction = ads_area_direction

            ads_dock_area = self._dock_manager.addDockWidget(insert_direction, ads_placeholder_widget, insert_dock_area)
            ads_dock_areas.append(ads_dock_area)

        # We need to apply the splitter sizes at the very end because adding dock widgets causes containers to be deleted and recreated, which
        # resets the sizes of the parent splitter. We keep a reference of the splitter and the sizes that it needs and we apply when recursion is finished.
        if len(ads_dock_areas) > 0:
            area = ads_dock_areas[-1]
            splitter = self._find_parent_splitter(area)
            if splitter is not None:
                mutable_data.splitter_sizes.append(SplitterAndSizePair(splitter, s_splitter.sizes))
            else:
                self._logger.error(f"Cannot find the splitter containing area {area}. This may cause the dashboard sizes to be wrong")

        # Placeholder are laid out, the dock areas exists. Now fill the dock areas with either a splitter or a component.
        for i in range(children_count):
            s_child_node = s_splitter.content[i]
            new_suffix = f"{immutable_data.name_suffix}_{i}"
            if isinstance(s_child_node, dashboard_file_format.SerializableSplitter):
                new_immutable_data = BuildSplitterRecursiveImmutableData(
                    name_suffix=new_suffix,
                    top_level=False
                )
                self._restore_splitpane_recursive(s_child_node, ads_dock_areas[i], mutable_data=mutable_data, immutable_data=new_immutable_data)
            elif isinstance(s_child_node, dashboard_file_format.SerializableDockArea):
                current_widget: Optional[QtAds.CDockWidget] = None
                for s_dock_widget in s_child_node.dock_widgets:
                    component_dock_widget = self._create_dock_widget_from_component_serialized(s_dock_widget.component)
                    if component_dock_widget is None:
                        continue

                    self._dock_manager.addDockWidget(QtAds.CenterDockWidgetArea, component_dock_widget, ads_dock_areas[i])
                    if s_dock_widget.current_tab:
                        current_widget = component_dock_widget
                if current_widget is not None:
                    ads_dock_areas[i].setCurrentDockWidget(current_widget)

        # Required or segfault may happen after removing the placeholder.
        # I don't fully undertstand this failure mode.
        # Looks like  DockAreaTabBarPrivate::updateTabs() is called on a nullptr otherwise.
        # Possibly a weakness in QtADS or a documented behavior I have not seen.
        QApplication.processEvents()

        # Our splitter is fully created, remove the placeholders.
        for i in range(len(placeholder_widgets)):
            self._dock_manager.removeDockWidget(placeholder_widgets[i])
        placeholder_widgets.clear()

        # We're done creating/deleting containers and dock areas. Resizes every splitter now.
        if immutable_data.top_level:
            for splitter_size_pair in mutable_data.splitter_sizes:
                splitter_size_pair.splitter.setSizes(splitter_size_pair.sizes)

    def _restore_sidebar_components(self,
                                    dock_container: QtAds.CDockContainerWidget,
                                    s_sidebar_components: List[dashboard_file_format.SerializableSideBarComponent]
                                    ) -> None:
        """Reads a dict struct coming from a dashboard file and restore all the ADS autohide widgets (sidebar buttons).
        Done per container. Each window has a top container.
        """
        for s_sidebar_component in s_sidebar_components:    # For each sidebar component for that container
            component_dock_widget = self._create_dock_widget_from_component_serialized(s_sidebar_component.component)
            if component_dock_widget is None:   # None if the scrutiny component is unknown
                continue

            # Register to ADS
            ads_autohide_dock_container = self._dock_manager.addAutoHideDockWidgetToContainer(
                s_sidebar_component.sidebar_location.to_ads(),  # Where we add it (LEFT, RIGHT, TOP, BOTTOM)
                component_dock_widget,  # What we add
                dock_container          # On what container we add it
            )
            ads_autohide_dock_container.setSize(s_sidebar_component.size)   # vertical/horizontal handled internally

    def _find_parent_splitter(self, dock_area: QtAds.CDockAreaWidget) -> Optional[QtAds.CDockSplitter]:
        """Finds the splitter that owns a dock area"""
        parent = dock_area.parent()
        while parent is not None:
            if isinstance(parent, QtAds.CDockSplitter):
                return parent
            parent = parent.parent()
        return None
# endregion
