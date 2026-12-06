#    qt.py
#        A single entry point that initialize all the Scrutiny QT tools that the GUI relies
#        on
#
#   - License : MIT - See LICENSE file
#   - Project : Scrutiny Debugger (github.com/scrutinydebugger/scrutiny-main)
#
#    Copyright (c) 2025 Scrutiny Debugger

__all__ = ['make_qt_app', 'cleanup_qt_app']

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QLocale, QLibraryInfo, QTranslator
from scrutiny.gui.core.threads import QT_THREAD_NAME
from scrutiny.gui.lang.lang_code import LangCode
from scrutiny.tools.thread_enforcer import register_thread
from scrutiny.gui.tools.invoker import CrossThreadInvoker
from scrutiny.tools.typing import *
import os


def make_qt_app(args: List[str], lang: LangCode = LangCode.English) -> QApplication:
    register_thread(QT_THREAD_NAME)
    loc = QLocale.c()   # Forces C-style environment. Decimal points are "."
    # Prevent showing/interpreting commas as group separator
    loc.setNumberOptions(QLocale.NumberOption.RejectGroupSeparator | QLocale.NumberOption.OmitGroupSeparator)
    QLocale.setDefault(loc)

    # Suppress a warning
    qt_font_dir = os.path.join(QLibraryInfo.path(QLibraryInfo.LibraryPath.DataPath), 'lib', 'fonts')
    try:
        os.makedirs(qt_font_dir, exist_ok=True)
    except OSError:
        pass

    app = QApplication(args)
    app.aboutToQuit.connect(cleanup_qt_app)
    CrossThreadInvoker.init()

    # Load Qt's built-in translations for native dialogs (color picker, file dialog, etc.)
    qt_translator = QTranslator(app)
    translations_path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    qt_translator.load(f"qtbase_{lang.value}", translations_path)
    app.installTranslator(qt_translator)

    return app


def cleanup_qt_app() -> None:
    # Saw a segfault that looked like a race condition in the MimeData
    #  destructor. This can fix.
    QApplication.clipboard().clear()
