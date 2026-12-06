#    gui.py
#        The highest level class to manipulate the GUI
#
#   - License : MIT - See LICENSE file
#   - Project : Scrutiny Debugger (github.com/scrutinydebugger/scrutiny-main)
#
#    Copyright (c) 2024 Scrutiny Debugger

__all__ = [
    'DEFAULT_SERVER_PORT',
    'SupportedTheme',
    'ScrutinyQtGUI',
]

import sys
import os
import ctypes
import logging
import enum

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication

import scrutiny
from scrutiny.gui.main_window import MainWindow
from scrutiny.gui import assets
from scrutiny.gui.core.qt import make_qt_app, cleanup_qt_app
from scrutiny.gui.tools.opengl import prepare_for_opengl
from scrutiny.gui.themes import scrutiny_set_theme, scrutiny_get_theme
from scrutiny.gui.lang.lang_code import LangCode
from dataclasses import dataclass

from scrutiny.tools.typing import *
from scrutiny.tools.signals import SignalExitHandler

from scrutiny.gui import DEFAULT_SERVER_PORT
from scrutiny import tools


class SupportedTheme(enum.Enum):
    Default = enum.auto()
    Fusion = enum.auto()


_DEFAULT_SCRUTINY_GUI_WATCH_UPDATE_RATE = 15
_DEFAULT_SCRUTINY_GUI_HMI_UPDATE_RATE = 15
_DEFAULT_SCRUTINY_GUI_SERVER_THROTTLING_RATE = 4000
_DEFAULT_SCRUTINY_GUI_MAX_GENERATED_VAR_PER_ELEMENT = 1024
_DEFAULT_SCRUTINY_GUI_MAX_TOTAL_GENERATED_VAR = 65536


class ScrutinyQtGUI:

    @dataclass(frozen=True)
    class Settings:
        debug_layout: bool = False
        auto_connect: bool = False
        opengl_enabled: bool = False
        start_local_server: bool = False
        local_server_port: int = DEFAULT_SERVER_PORT
        theme: SupportedTheme = SupportedTheme.Default
        lang: Optional[LangCode] = None

        SCRUTINY_GUI_WATCH_UPDATE_RATE: Optional[float] = _DEFAULT_SCRUTINY_GUI_WATCH_UPDATE_RATE
        SCRUTINY_GUI_HMI_UPDATE_RATE: Optional[float] = _DEFAULT_SCRUTINY_GUI_HMI_UPDATE_RATE
        SCRUTINY_GUI_SERVER_THROTTLING_RATE: int = _DEFAULT_SCRUTINY_GUI_SERVER_THROTTLING_RATE
        SCRUTINY_GUI_MAX_GENERATED_VAR_PER_ELEMENT: int = _DEFAULT_SCRUTINY_GUI_MAX_GENERATED_VAR_PER_ELEMENT
        SCRUTINY_GUI_MAX_TOTAL_GENERATED_VAR: int = _DEFAULT_SCRUTINY_GUI_MAX_TOTAL_GENERATED_VAR

    _instance: Optional["ScrutinyQtGUI"] = None
    _settings: Settings
    _exit_handler: Optional[SignalExitHandler]

    @classmethod
    def instance(cls) -> "ScrutinyQtGUI":
        if cls._instance is None:
            raise RuntimeError(f"No instance of {cls.__name__} is running")
        return cls._instance

    @property
    def settings(self) -> Settings:
        return self._settings

    def __init__(self,
                 debug_layout: bool = False,
                 auto_connect: bool = False,
                 opengl_enabled: bool = True,
                 start_local_server: bool = False,
                 local_server_port: int = DEFAULT_SERVER_PORT,
                 theme: SupportedTheme = SupportedTheme.Fusion,
                 lang: Optional[LangCode] = None
                 ) -> None:
        if self.__class__._instance is not None:
            raise RuntimeError(f"Only a single instance of {self.__class__.__name__} can run.")

        self.__class__._instance = self
        self._exit_handler = None
        logger = logging.getLogger(self.__class__.__name__)

        def read_update_rate_from_env(name: str, default_val: float) -> Optional[float]:
            val = tools.read_env_numeric(name, float, default=default_val, minval=0, maxval=None, logger=logger)
            assert val is not None
            if val == 0:
                return None
            elif val < 1:
                logger.warning(f"[{name}]: Update rate too small, clipped to 1 update/sec")
                return default_val
            return val

        SCRUTINY_GUI_WATCH_UPDATE_RATE = read_update_rate_from_env('SCRUTINY_GUI_WATCH_UPDATE_RATE', _DEFAULT_SCRUTINY_GUI_WATCH_UPDATE_RATE)
        SCRUTINY_GUI_HMI_UPDATE_RATE = read_update_rate_from_env('SCRUTINY_GUI_HMI_UPDATE_RATE', _DEFAULT_SCRUTINY_GUI_HMI_UPDATE_RATE)

        SCRUTINY_GUI_SERVER_THROTTLING_RATE = tools.read_env_numeric(
            name='SCRUTINY_GUI_SERVER_THROTTLING_RATE',
            vtype=int,
            default=_DEFAULT_SCRUTINY_GUI_SERVER_THROTTLING_RATE,
            minval=0,
            maxval=None,
            logger=logger)

        SCRUTINY_GUI_MAX_GENERATED_VAR_PER_ELEMENT = tools.read_env_numeric(
            name='SCRUTINY_GUI_MAX_GENERATED_VAR_PER_ELEMENT',
            vtype=int,
            default=_DEFAULT_SCRUTINY_GUI_MAX_GENERATED_VAR_PER_ELEMENT,
            minval=0,
            maxval=None,
            logger=logger)

        SCRUTINY_GUI_MAX_TOTAL_GENERATED_VAR = tools.read_env_numeric(
            name='SCRUTINY_GUI_MAX_TOTAL_GENERATED_VAR',
            vtype=int,
            default=_DEFAULT_SCRUTINY_GUI_MAX_TOTAL_GENERATED_VAR,
            minval=0,
            maxval=None,
            logger=logger)

        self._settings = self.Settings(
            debug_layout=debug_layout,
            auto_connect=auto_connect,
            opengl_enabled=opengl_enabled,
            local_server_port=local_server_port,
            start_local_server=start_local_server,
            theme=theme,
            lang=lang,
            SCRUTINY_GUI_WATCH_UPDATE_RATE=SCRUTINY_GUI_WATCH_UPDATE_RATE,
            SCRUTINY_GUI_HMI_UPDATE_RATE=SCRUTINY_GUI_HMI_UPDATE_RATE,
            SCRUTINY_GUI_SERVER_THROTTLING_RATE=SCRUTINY_GUI_SERVER_THROTTLING_RATE,
            SCRUTINY_GUI_MAX_GENERATED_VAR_PER_ELEMENT=SCRUTINY_GUI_MAX_GENERATED_VAR_PER_ELEMENT,
            SCRUTINY_GUI_MAX_TOTAL_GENERATED_VAR=SCRUTINY_GUI_MAX_TOTAL_GENERATED_VAR
        )

    def run(self, args: List[str]) -> int:
        logger = logging.getLogger(self.__class__.__name__)

        if sys.platform == "win32":
            # Tells windows that python process host another application. Enables the QT icon in the task bar
            # see https://stackoverflow.com/questions/1551605/how-to-set-applications-taskbar-icon-in-windows-7
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(u'scrutiny.gui.%s' % scrutiny.__version__)

        elif sys.platform == 'linux':
            # QtADS doesn't work well with Wayland. Works with X11.
            # https://github.com/githubuser0xFFFF/Qt-Advanced-Docking-System/issues/714
            is_wsl = 'microsoft' in os.uname().version.lower()

            if 'QT_QPA_PLATFORM' not in os.environ:
                logger.warning(
                    "Forcing usage of X11 windowing system because Wayland has known issues. Make sure to have libxcb and its component installed. Specify env QT_QPA_PLATFORM to change this behavior.")
                os.environ['QT_QPA_PLATFORM'] = 'xcb'
            else:
                platform = os.environ['QT_QPA_PLATFORM'].lower().strip()
                if platform == 'wayland':
                    logger.warning(
                        "There are known issues with Wayland windowing system and this software dependencies (QT & QT-ADS). Specifying QT_QPA_PLATFORM=xcb may solve display bugs.")

            if os.environ['QT_QPA_PLATFORM'] == 'xcb' and is_wsl:
                if 'DISPLAY' not in os.environ:
                    logger.warning(
                        "Using X11 on WSL. An improper X11 configuration may prevent this app from starting. Make sure you can run a basic application (e.g. xeyes).")

        from scrutiny.gui.lang.translator import set_lang, global_translator
        if self.settings.lang is not None:
            set_lang(self.settings.lang)

        active_lang = global_translator.get_language()
        app = make_qt_app(args, lang=active_lang)
        app.setDesktopFileName("scrutiny.gui")
        app.setAttribute(Qt.ApplicationAttribute.AA_DontShowIconsInMenus, False)  # Mac OS doesn't display the icon by default.

        if self._settings.theme == SupportedTheme.Default:
            from scrutiny.gui.themes.default_theme import DefaultTheme
            scrutiny_set_theme(app, DefaultTheme())
        elif self._settings.theme == SupportedTheme.Fusion:
            from scrutiny.gui.themes.fusion_theme import FusionTheme
            scrutiny_set_theme(app, FusionTheme())
        else:
            raise NotImplementedError("Unsupported theme")

        def exit_signal_callback() -> None:
            app.quit()

        self._exit_handler = SignalExitHandler(exit_signal_callback)

        app.setWindowIcon(scrutiny_get_theme().load_medium_icon(assets.Icons.ScrutinyLogo))
        app.setApplicationDisplayName("Scrutiny Debugger")
        app.setApplicationVersion(scrutiny.__version__)
        assets.initialize_fonts()

        window = MainWindow()

        # Signals are processed only when an event is being checked for.
        # This timer create an opportunity for signal handling every 500 msec
        check_signal_timer = QTimer()
        check_signal_timer.setInterval(500)
        check_signal_timer.start()
        check_signal_timer.timeout.connect(lambda: None)

        if self.settings.opengl_enabled:
            prepare_for_opengl(window)

        if self.settings.debug_layout:
            window.setStyleSheet("border:1px solid red")

        window.show()

        return app.exec()
