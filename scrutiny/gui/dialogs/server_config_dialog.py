#    server_config_dialog.py
#        A dialog to edit the connection parameter of the server and optionally start a local
#        server
#
#   - License : MIT - See LICENSE file
#   - Project : Scrutiny Debugger (github.com/scrutinydebugger/scrutiny-main)
#
#    Copyright (c) 2024 Scrutiny Debugger

__all__ = ['ServerConfigDialog']

import enum
import logging

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QWidget, QVBoxLayout, QPushButton, QHBoxLayout, QGroupBox, QFormLayout, QRadioButton, QComboBox
from PySide6.QtCore import Qt
from PySide6.QtGui import QIntValidator, QPixmap

from scrutiny.gui.widgets.validable_line_edit import ValidableLineEdit, IntValidableLineEdit
from scrutiny.gui.widgets.feedback_label import FeedbackLabel
from scrutiny.gui.widgets.log_viewer import LogViewer
from scrutiny.gui.themes import scrutiny_get_theme

from scrutiny.gui import DEFAULT_SERVER_PORT
from scrutiny.gui.tools.validators import IpPortValidator, NotEmptyValidator
from scrutiny.gui.core.server_manager.server_manager import ServerConfig
from scrutiny.gui.core.local_server_runner import LocalServerRunner
from scrutiny.gui.core.persistent_data import gui_persistent_data, AppPersistentData
from scrutiny.gui import assets
from scrutiny.gui.tools import prompt
from scrutiny.gui.lang.translator import tr
from scrutiny import tools

from scrutiny.tools.typing import *


class LocalServerStateLabel(QWidget):
    """A label that shows the state of the server with a colored icon (green/yellow/red)"""

    _indicator_label: QLabel
    """The label that hold the icon part"""
    _text_label: QLabel
    """The label that hold the text part"""

    ICON_RED: QPixmap
    ICON_YELLOW: QPixmap
    ICON_GREEN: QPixmap

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.ICON_RED = scrutiny_get_theme().load_tiny_icon_as_pixmap(assets.Icons.SquareRed)
        self.ICON_YELLOW = scrutiny_get_theme().load_tiny_icon_as_pixmap(assets.Icons.SquareYellow)
        self.ICON_GREEN = scrutiny_get_theme().load_tiny_icon_as_pixmap(assets.Icons.SquareGreen)

        self._indicator_label = QLabel()
        self._text_label = QLabel()
        layout = QHBoxLayout(self)
        layout.addWidget(self._indicator_label)
        layout.addWidget(self._text_label)
        layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        layout.setContentsMargins(0, 0, 0, 0)

    def set_state(self, state: LocalServerRunner.State, pid: Optional[int]) -> None:
        """Update the display based on the state of the runner"""
        if state == LocalServerRunner.State.STOPPED:
            text = tr("Stopped")
            icon = self.ICON_RED
        elif state == LocalServerRunner.State.STARTING:
            text = tr("Starting")
            icon = self.ICON_YELLOW
        elif state == LocalServerRunner.State.STARTED:
            text = tr("Running")
            if pid is not None:
                text += "\n" + tr("(PID: {pid})").format(pid=pid)
            icon = self.ICON_GREEN
        elif state == LocalServerRunner.State.STOPPING:
            text = tr("Stopping")
            icon = self.ICON_YELLOW
        else:
            raise NotImplementedError("Unknown local server state")

        self._indicator_label.setPixmap(icon)
        self._text_label.setText(text)


class LocalServerConfigurator(QWidget):
    """A widget meant for the user to start/stop a local instance of the Scrutiny server.
    Controls an appwide LocalServerRunner"""

    class PersistentDataKeys:
        LOCAL_PORT = 'local_port'

    _port: int
    """Port configured. Used for reloading the textbox on cancel"""
    _runner: LocalServerRunner
    """The local server runner that controls the subprocess"""
    _txt_port: IntValidableLineEdit
    """The port textbox"""
    _cmb_loglevel: QComboBox
    """Dropdown to select to log level"""
    _btn_start: QPushButton
    """Start button"""
    _btn_stop: QPushButton
    """Stop button"""
    _btn_clear_logs: QPushButton
    """Button to clear the log viewer"""
    _btn_save_logs: QPushButton
    """Button to save the log viewer content to a file"""
    _state_label: LocalServerStateLabel
    """The label that says Running/Stopped/Stopping/Starting with a colored icon"""
    _feedback_label: FeedbackLabel
    """A label that shows error (when the server exits by itself)"""
    _log_viewer: LogViewer
    """The log viewer box"""
    _persistent_data: AppPersistentData
    """Handle to the app persistent data"""
    _logger: logging.Logger
    """A logger object"""

    def __init__(self, parent: QWidget, runner: LocalServerRunner) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Local Server"))
        self._logger = logging.getLogger(self.__class__.__name__)
        self._runner = runner
        self._log_line_count = 0
        self._persistent_data = gui_persistent_data.get_namespace(self.__class__.__name__)

        main_vlayout = QVBoxLayout(self)
        top_menu = QWidget()
        top_menu_hlayout = QHBoxLayout(top_menu)
        top_menu_hlayout.setAlignment(Qt.AlignmentFlag.AlignLeft)

        self._state_label = LocalServerStateLabel(self)
        self._txt_port = IntValidableLineEdit(hard_validator=QIntValidator(0, 0xFFFF), soft_validator=IpPortValidator())

        self._cmb_loglevel = QComboBox(editable=False)
        self._cmb_loglevel.addItem(tr('Critical'), logging.CRITICAL)
        self._cmb_loglevel.addItem(tr('Error'), logging.ERROR)
        self._cmb_loglevel.addItem(tr('Warning'), logging.WARNING)
        self._cmb_loglevel.addItem(tr('Info'), logging.INFO)
        self._cmb_loglevel.addItem(tr('Debug'), logging.DEBUG)
        self._cmb_loglevel.setCurrentIndex(self._cmb_loglevel.findData(logging.INFO))
        self._cmb_loglevel.setMaximumSize(self._cmb_loglevel.sizeHint())

        self._txt_port.set_int_value(self._persistent_data.get_int(self.PersistentDataKeys.LOCAL_PORT, DEFAULT_SERVER_PORT))
        self._txt_port.setMaximumWidth(self._txt_port.sizeHint().width())

        self._feedback_label = FeedbackLabel()
        self._feedback_label.setVisible(False)

        self._btn_start = QPushButton(tr("Start"))
        self._btn_stop = QPushButton(tr("Stop"))
        self._btn_clear_logs = QPushButton(tr("Clear logs"))
        self._btn_save_logs = QPushButton(tr("Save logs"))
        self._log_viewer = LogViewer(self, 100)

        left_options_container = QWidget()
        left_options_container_formlayout = QFormLayout(left_options_container)
        left_options_container_formlayout.addRow(tr("Port"), self._txt_port)
        left_options_container_formlayout.addRow(tr("Log Level"), self._cmb_loglevel)
        left_options_container_formlayout.setContentsMargins(0, 0, 0, 0)
        left_options_container_formlayout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

        top_menu_hlayout.addWidget(left_options_container)
        top_menu_hlayout.addWidget(self._state_label)
        top_menu_hlayout.addWidget(self._btn_start)
        top_menu_hlayout.addWidget(self._btn_stop)

        clear_btn_container = QWidget()
        clear_hlayout = QHBoxLayout(clear_btn_container)
        clear_hlayout.addWidget(self._btn_save_logs)
        clear_hlayout.addWidget(self._btn_clear_logs)
        clear_hlayout.setAlignment(Qt.AlignmentFlag.AlignRight)

        main_vlayout.addWidget(top_menu)
        main_vlayout.addWidget(self._feedback_label)
        main_vlayout.addWidget(self._log_viewer)
        main_vlayout.addWidget(clear_btn_container)

        self.setTabOrder(self._txt_port, self._cmb_loglevel)
        self.setTabOrder(self._cmb_loglevel, self._btn_start)
        self.setTabOrder(self._btn_start, self._btn_stop)
        self.setTabOrder(self._btn_stop, self._log_viewer)
        self.setTabOrder(self._log_viewer, self._btn_save_logs)
        self.setTabOrder(self._btn_save_logs, self._btn_clear_logs)

        self._runner.signals.state_changed.connect(self.update_state)
        self._runner.signals.abnormal_termination.connect(self._abnormal_termination_slot)
        self._runner.signals.stdout.connect(self._log_viewer.add_line)
        self._runner.signals.stderr.connect(self._log_viewer.add_line)
        self._btn_start.pressed.connect(self._try_start)
        self._btn_stop.pressed.connect(self._try_stop)
        self._btn_clear_logs.pressed.connect(self._clear_logs)
        self._btn_save_logs.pressed.connect(self._save_logs)

        self.update_state(LocalServerRunner.State.STOPPED)

    def update_state(self, state: LocalServerRunner.State) -> None:
        """Called when the runner state changes"""
        self._state_label.set_state(state, pid=self._runner.get_process_id())
        self._txt_port.setEnabled(state == LocalServerRunner.State.STOPPED)
        self._btn_start.setEnabled(state == LocalServerRunner.State.STOPPED)
        self._btn_stop.setEnabled(state in (LocalServerRunner.State.STARTING, LocalServerRunner.State.STARTED))

    def runner(self) -> LocalServerRunner:
        """Return the local server runner"""
        return self._runner

    def _try_start(self) -> None:
        """Starts the runner if the port number is correct"""
        self.clear_error()
        self._txt_port.validate_expect_valid()
        port = self.get_ui_port()
        if port is None:
            return
        self._log_viewer.add_line('---------')
        self._runner.start(port, self._cmb_loglevel.currentData())

    def _try_stop(self) -> None:
        """Stops the runner"""
        self._runner.stop()

    def _clear_logs(self) -> None:
        self._log_viewer.clear()

    def _save_logs(self) -> None:
        filepath = prompt.get_save_filepath_from_last_save_dir('.log', tr('Save server logs'))
        if filepath is None:
            return

        try:
            with open(filepath, 'w') as f:
                lines = [line + '\n' for line in self._log_viewer.get_lines()]
                f.writelines(lines)
                prompt.success_msgbox(tr("Logs saved"), tr("Logs saved to {filepath}").format(filepath=filepath.absolute()))
        except Exception as e:
            tools.log_exception(self._logger, e, "Cannot save logs")
            prompt.exception_msgbox(e, tr("Failed to save logs"), tr("Cannot save logs to file {filepath}").format(filepath=filepath.absolute()))

    def _abnormal_termination_slot(self) -> None:
        """The running thread emits a signal if the subprocess exits without a request for it."""
        self.display_error(tr("Server exited abnormally"))

    def display_error(self, err: str) -> None:
        """Display an error message on the feedback label"""
        self._feedback_label.set_error(err)
        self._feedback_label.setVisible(True)

    def clear_error(self) -> None:
        """Clear the feedback label from its error message"""
        self._feedback_label.clear()
        self._feedback_label.setVisible(False)

    def is_running(self) -> bool:
        """Return True if the subprocess is alive and well"""
        return self._runner.get_state() == LocalServerRunner.State.STARTED

    def get_running_port(self) -> Optional[int]:
        """Return the port on which the subprocess is listening on. ``None`` if no subprocess is running"""
        return self._runner.get_port()

    def get_ui_port(self) -> Optional[int]:
        """Return the port number written in the UI textbox. ``None`` if the value is not a valid port number"""
        if self._txt_port.is_valid():
            return self._txt_port.get_int_value()
        return None

    def is_valid(self) -> bool:
        """Return True if the UI is in a valid state for connecting to the server. Require a valid port number and a running subprocess"""
        v1 = (self._txt_port.is_valid())
        v2 = (self._runner.get_state() == LocalServerRunner.State.STARTED)
        return v1 and v2

    def validate(self) -> bool:
        """Check if the widget is in a valid state for connection. Highlight in the UI what needs to be fixed in order to be valid."""
        self._txt_port.validate_expect_valid()

        if self._runner.get_state() != LocalServerRunner.State.STARTED:
            self.display_error(tr("Server not started"))
        else:
            self.clear_error()

        return self.is_valid()

    def set_normal_state(self) -> None:
        """Undo the visual feedback caused by ``validate``"""
        self._txt_port.set_default_state()

    def commit_ui_data(self) -> None:
        """Store the UI values into the persistent storage"""
        if self.is_valid():
            port = self.get_ui_port()
            assert port is not None
            self._persistent_data.set(self.PersistentDataKeys.LOCAL_PORT, port)

    def set_port(self, port: int) -> None:
        if port > 0 and port < 0xFFFF:
            self._txt_port.set_int_value(port)
            self.commit_ui_data()


class RemoteServerConfigurator(QWidget):
    """A widget to edit the connection parameters to a remote server"""

    class PersistentDataKeys:
        HOSTNAME = 'server_hostname'
        PORT = 'server_port'

    _hostname: str
    """The active hostname"""
    _port: int
    """The active port number """

    _hostname_textbox: ValidableLineEdit
    """The textbox for editing the hostname"""
    _port_textbox: IntValidableLineEdit
    """The hostname for editing the port number"""
    _persistent_data: AppPersistentData
    """A handle to a specific storage namespace"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._persistent_data = gui_persistent_data.get_namespace(self.__class__.__name__)
        self._hostname_textbox = ValidableLineEdit(soft_validator=NotEmptyValidator())
        self._port_textbox = IntValidableLineEdit(hard_validator=QIntValidator(0, 0xFFFF), soft_validator=IpPortValidator())

        self._hostname_textbox.textChanged.connect(self._hostname_textbox.validate_expect_not_wrong_default_slot)
        self._port_textbox.textChanged.connect(self._port_textbox.validate_expect_not_wrong_default_slot)

        self._hostname_textbox.setMaximumWidth(self._hostname_textbox.sizeHint().width())
        self._port_textbox.setMaximumWidth(self._port_textbox.sizeHint().width())

        hlayout = QFormLayout(self)
        hlayout.setAlignment(Qt.AlignmentFlag.AlignRight)
        hlayout.addRow(tr("Hostname: "), self._hostname_textbox)
        hlayout.addRow(tr("Port:  "), self._port_textbox)
        self.set_hostname(self._persistent_data.get_str(self.PersistentDataKeys.HOSTNAME, 'localhost'))
        self.set_port(self._persistent_data.get_int(self.PersistentDataKeys.PORT, DEFAULT_SERVER_PORT))

        self.setTabOrder(self._hostname_textbox, self._port_textbox)

    def get_port(self) -> int:
        """Returns the effective port number, not the one in the textbox."""
        return self._port

    def get_hostname(self) -> str:
        """Returns the effective hostname, not the one in the textbox"""
        return self._hostname

    def set_port(self, port: int) -> None:
        """Change the effective port number and update the port textbox too"""
        self._port = port
        self._port_textbox.set_int_value(port)

    def set_hostname(self, hostname: str) -> None:
        """Change the effective hostname number and update the hostname textbox too"""
        self._hostname = hostname
        self._hostname_textbox.setText(hostname)

    def reset(self) -> None:
        """Update the UI with the effective host/port. To be called when the user clicks Cancel"""
        self.set_hostname(self.get_hostname())
        self.set_port(self.get_port())

    def validate(self) -> bool:
        """Check if the UI is in a state that permit a connection to the server. Highlight the widgets that are preventing the valid state"""
        v1 = self._hostname_textbox.validate_expect_valid()
        v2 = self._port_textbox.validate_expect_valid()
        return v1 and v2

    def set_normal_state(self) -> None:
        """Undo the visual feedback caused by ``validate``"""
        self._hostname_textbox.set_default_state()
        self._port_textbox.set_default_state()

    def commit_ui_data(self) -> None:
        """Save the data from the UI into the persistent storage to reload the same content on next startup"""
        if self._port_textbox.is_valid() and self._hostname_textbox.is_valid():
            port = self._port_textbox.get_int_value()
            assert port is not None  # Validator is supposed to guarantee the validity of this
            self._hostname = self._hostname_textbox.text()
            self._port = port
            self._persistent_data.set(self.PersistentDataKeys.HOSTNAME, self._hostname)
            self._persistent_data.set(self.PersistentDataKeys.PORT, self._port)


class ServerConfigDialog(QDialog):
    """A dialog to edit the connection parameter of the server"""
    class PersistentDataKeys:
        SERVER_TYPE = 'server_type'

    class ServerType(enum.Enum):
        LOCAL = 'local'
        REMOTE = 'remote'

        def to_str(self) -> str:
            return self.value

        @classmethod
        def from_str(cls, v: str) -> Self:
            return cls(v)

    _radio_remote_server: QRadioButton
    """Radio button for "Remote" """
    _radio_local_server: QRadioButton
    """Radio button for "Local" """
    _remote_server_configurator: RemoteServerConfigurator
    """The widget shown when the user select "Remote" """
    _local_server_configurator: LocalServerConfigurator
    """The widget shown when the user select "Local" """
    _apply_callback: Callable[["ServerConfigDialog"], None]
    """A function to be called when the user click OK and the configuration is valid"""
    _buttons: QDialogButtonBox
    """The buttons"""
    _server_type: ServerType
    """The type of server configuration presently selected (Local or remote)"""
    _persistent_data: AppPersistentData
    """The configuration persistent across startup"""

    def __init__(self,
                 parent: QWidget,
                 apply_callback: Callable[["ServerConfigDialog"], None],
                 local_server_runner: LocalServerRunner) -> None:
        super().__init__(parent)
        self._persistent_data = gui_persistent_data.get_namespace(self.__class__.__name__)
        self.setWindowFlags(Qt.WindowType.WindowCloseButtonHint | Qt.WindowType.WindowTitleHint | Qt.WindowType.Dialog)
        self.setModal(True)
        self.setWindowTitle(tr("Server configuration"))
        self.setMinimumSize(200, 100)    # Default minimum size is too big for hte remote server case.
        self._apply_callback = apply_callback
        radio_btn_group = QGroupBox(tr("Server type"))
        radio_btn_group_hlayout = QHBoxLayout(radio_btn_group)
        radio_btn_group_hlayout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self._radio_remote_server = QRadioButton(tr("Remote Server"), radio_btn_group)
        self._radio_local_server = QRadioButton(tr("Local Server"), radio_btn_group)
        radio_btn_group_hlayout.addWidget(self._radio_local_server)
        radio_btn_group_hlayout.addWidget(self._radio_remote_server)

        self._remote_server_configurator = RemoteServerConfigurator(self)
        self._local_server_configurator = LocalServerConfigurator(self, local_server_runner)

        main_vlayout = QVBoxLayout(self)
        self._buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)  # cast is for mypy issue
        main_vlayout.setAlignment(Qt.AlignmentFlag.AlignTop)
        main_vlayout.addWidget(radio_btn_group)
        main_vlayout.addWidget(self._local_server_configurator)
        main_vlayout.addWidget(self._remote_server_configurator)
        main_vlayout.addWidget(self._buttons)

        self.setTabOrder(radio_btn_group, self._local_server_configurator)
        self.setTabOrder(self._local_server_configurator, self._remote_server_configurator)
        self.setTabOrder(self._remote_server_configurator, self._buttons)

        self._buttons.accepted.connect(self._btn_ok_click)
        self._buttons.rejected.connect(self._btn_cancel_click)

        self._radio_local_server.toggled.connect(self._radio_local_server_toggled_slot)
        self._radio_remote_server.toggled.connect(self._radio_remote_server_toggled_slot)

        server_type_str = self._persistent_data.get_str(self.PersistentDataKeys.SERVER_TYPE, self.ServerType.REMOTE.to_str())
        self.set_server_type(self.ServerType.from_str(server_type_str))
        if self._server_type == self.ServerType.LOCAL:
            self._radio_local_server.setChecked(True)
        elif self._server_type == self.ServerType.REMOTE:
            self._radio_remote_server.setChecked(True)
        else:
            raise NotImplementedError("Unknown server type")

    def reset(self) -> None:
        """Put back the values from the state variables into the UI. Called on Cancel"""
        self._remote_server_configurator.reset()

    def set_local_server_port(self, port: int) -> None:
        self._local_server_configurator.set_port(port)

    def _btn_ok_click(self) -> None:
        """Called on OK button"""
        self._apply_and_connect()

    def _apply_and_connect(self) -> None:
        """The user confirms his choice and want to connect to the configuration written in the UI"""
        self._remote_server_configurator.set_normal_state()
        self._local_server_configurator.set_normal_state()

        if self._use_local_server():
            valid_config = self._local_server_configurator.validate()
        else:
            valid_config = self._remote_server_configurator.validate()

        if valid_config:
            if not self._use_local_server():
                self._local_server_configurator.runner().stop()

            self.commit_ui_data()
            self._apply_callback(self)
            self.close()

    def commit_ui_data(self) -> None:
        """Save the state in the UI to the state variables and persistent storage"""
        if self._use_local_server():
            self._local_server_configurator.commit_ui_data()
        else:
            self._remote_server_configurator.commit_ui_data()

        self._persistent_data.set_str(self.PersistentDataKeys.SERVER_TYPE, self._server_type.to_str())

    def _btn_cancel_click(self) -> None:
        """Called on Cancel button"""
        self.reset()
        self.close()

    def _use_local_server(self) -> bool:
        return self._radio_local_server.isChecked()

    def get_config(self) -> Optional[ServerConfig]:
        """Return the configuration presently loaded in the state variables of this dialog.
        Returns ``None`` if the configuration is not valid.
        """
        if self._server_type == self.ServerType.LOCAL:
            port = self._local_server_configurator.get_running_port()
            if port is None:
                return None

            return ServerConfig(
                hostname='localhost',
                port=port
            )
        elif self._server_type == self.ServerType.REMOTE:
            port = self._remote_server_configurator.get_port()
            if port < 0 or port > 0xFFFF:
                return None

            return ServerConfig(
                hostname=self._remote_server_configurator.get_hostname(),
                port=self._remote_server_configurator.get_port()
            )
        else:
            raise NotImplementedError("Unsupported server connection type")

    def _radio_local_server_toggled_slot(self, checked: bool) -> None:
        """When Local radio button is clicked"""
        if checked:
            self.set_server_type(self.ServerType.LOCAL)

    def _radio_remote_server_toggled_slot(self, checked: bool) -> None:
        """When Remote radio button is clicked"""
        if checked:
            self.set_server_type(self.ServerType.REMOTE)

    def set_server_type(self, server_type: ServerType) -> None:
        """Change the type of server connection"""
        if server_type == self.ServerType.LOCAL:
            if not self._radio_local_server.isChecked():
                self._radio_local_server.setChecked(True)
            self._remote_server_configurator.setVisible(False)
            self._local_server_configurator.setVisible(True)
        elif server_type == self.ServerType.REMOTE:
            if not self._radio_remote_server.isChecked():
                self._radio_remote_server.setChecked(True)
            self._remote_server_configurator.setVisible(True)
            self._local_server_configurator.setVisible(False)
        else:
            raise NotImplementedError("Unsupported server type")
        self._server_type = server_type
        self.resize(self.sizeHint())
