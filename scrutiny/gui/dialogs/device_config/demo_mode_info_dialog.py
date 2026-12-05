#    demo_mode_info_dialog.py
#        A dialog explaining what the demo device is and what it does
#
#   - License : MIT - See LICENSE file
#   - Project : Scrutiny Debugger (github.com/scrutinydebugger/scrutiny-main)
#
#    Copyright (c) 2025 Scrutiny Debugger

__all__ = ['DemoModeInfoDialog']

from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout
from PySide6.QtCore import Qt

from scrutiny.tools.typing import *
from scrutiny import tools
from scrutiny.gui.lang.translator import tr

_TEXT = tr("_DEMO_DEVICE_INSTRUCTIONS")


class DemoModeInfoDialog(QDialog):

    content_label: QLabel

    @tools.copy_type(QDialog.__init__)
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

        self.setWindowTitle(tr("Demo device"))
        self.content_label = QLabel()
        self.content_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByKeyboard | Qt.TextInteractionFlag.TextSelectableByMouse)
        self.content_label.setTextFormat(Qt.TextFormat.MarkdownText)
        self.content_label.setText(_TEXT)
        self.content_label.setWordWrap(True)

        self.setMinimumSize(800, 600)

        font = self.content_label.font()
        font.setPixelSize(max(font.pixelSize(), 16))
        self.content_label.setFont(font)

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.content_label)

        self.setModal(True)
