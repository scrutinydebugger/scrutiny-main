#    watchable_line_edit.py
#        A textbox that can be manually edited or filled with a watchable element by drag&drop
#
#   - License : MIT - See LICENSE file
#   - Project : Scrutiny Debugger (github.com/scrutinydebugger/scrutiny-main)
#
#    Copyright (c) 2025 Scrutiny Debugger

__all__ = ['WatchableLineEdit']

import enum
from dataclasses import dataclass

from PySide6.QtWidgets import QLineEdit
from PySide6.QtGui import (QDragEnterEvent, QDropEvent, QKeyEvent, QAction, QMouseEvent, QIcon,
                           QPaintEvent, QPainter, QColor, QResizeEvent)
from PySide6.QtCore import Qt, QSize, QPoint, QRect, QObject, Signal

from scrutiny.gui.core.scrutiny_drag_data import WatchableListDescriptor
from scrutiny.gui.core.watchable_registry.fqn import FQN
from scrutiny.gui.core.watchable_registry.common import RegistryNodeType
from scrutiny.gui.core.fqn_name_pair import FqnNamePair
from scrutiny.gui.themes import scrutiny_get_theme_prop, ScrutinyThemeProperties, scrutiny_get_theme
from scrutiny.gui.tools import nodetype_2_icon
from scrutiny.gui import assets

from scrutiny import tools
from scrutiny.gui.lang.translator import tr
from scrutiny.tools.typing import *


class WatchableLineEdit(QLineEdit):

    class _Signals(QObject):
        watchable_dropped = Signal(str)
        watchable_cleared = Signal(str)

    class DictState(TypedDict):
        mode: Literal['text', 'watchable']
        text_content: str
        watchable_fqn: str
        watchable_name: str

    class Mode(enum.Enum):
        TEXT = enum.auto()
        WATCHABLE = enum.auto()

    CLEAR_ICON_MARGIN = 2
    CLEAR_ZONE_MARGIN = 2

    _mode: Mode
    _watchable_icon_action: Optional[QAction]
    _clear_icon: QIcon
    _clear_being_clicked: bool
    _mouse_over_clear_button: bool
    _text_mode_enabled: bool
    _loaded_watchable: Optional[FqnNamePair]
    _signals: _Signals
    _allowed_node_types: List[RegistryNodeType]

    @tools.copy_type(QLineEdit.__init__)
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._mode = self.Mode.TEXT
        self._watchable_icon_action = None
        self._clear_icon = scrutiny_get_theme().load_tiny_icon(assets.Icons.RedX)
        self._clear_being_clicked = False
        self._mouse_over_clear_button = False
        self._text_mode_enabled = True
        self._loaded_watchable = None
        self._signals = self._Signals()
        self.setAcceptDrops(True)
        self.set_text_mode_enabled(True)
        self._allowed_node_types = [t for t in RegistryNodeType]    # all of them

    @property
    def signals(self) -> _Signals:
        return self._signals

    def set_allowed_types(self, node_types: List[RegistryNodeType]) -> None:
        self._allowed_node_types = node_types.copy()

        if self.is_watchable_mode():
            watchable = self.get_watchable()
            if watchable is not None:
                node_type = FQN.parse(watchable.fqn).node_type
                if node_type not in self._allowed_node_types:
                    self.set_text_mode()

    def set_text_mode_enabled(self, val: bool) -> None:
        """Allow or disable text value. When disabled, only drag&drop of watchable is possible"""
        if val:
            self.setPlaceholderText(tr("Drag or Value"))
        else:
            self.setPlaceholderText(tr("Drag"))

        self._text_mode_enabled = val
        if self._mode == self.Mode.TEXT:
            readonly = not self._text_mode_enabled
            self.setReadOnly(readonly)
            self._update_cursor()

    def _clear_button_geometry(self) -> Tuple[QRect, QRect]:
        """Returns the rectangle that sets the boundary of the clear button (red X on the right)"""
        zone_size = QSize(self.height() - 2 * self.CLEAR_ZONE_MARGIN, self.height() - 2 * self.CLEAR_ZONE_MARGIN)
        zone_topleft = QPoint(self.width() - zone_size.width() - self.CLEAR_ZONE_MARGIN, self.CLEAR_ZONE_MARGIN)

        icon_size = QSize(zone_size.width() - 2 * self.CLEAR_ICON_MARGIN, zone_size.height() - 2 * self.CLEAR_ICON_MARGIN)
        icon_topleft = QPoint(zone_topleft.x() + self.CLEAR_ICON_MARGIN, zone_topleft.y() + self.CLEAR_ICON_MARGIN)

        return (QRect(zone_topleft, zone_size), QRect(icon_topleft, icon_size))

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        watchables = WatchableListDescriptor.from_mime(event.mimeData())
        if watchables is not None:
            if len(watchables.data) == 1:
                parsed = FQN.parse(watchables.data[0].fqn)
                if parsed.node_type in self._allowed_node_types:
                    event.accept()
                else:
                    event.ignore()
                    return
        super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        emit_drop_fqn: Optional[str] = None
        watchables = WatchableListDescriptor.from_mime(event.mimeData())
        if watchables is not None:
            if len(watchables.data) == 1:
                watchable = watchables.data[0]
                parsed_fqn = FQN.parse(watchable.fqn)
                self.set_watchable_mode(node_type=parsed_fqn.node_type, string_id=parsed_fqn.string_id, name=watchable.text)
                emit_drop_fqn = watchable.fqn
        super().dropEvent(event)

        if emit_drop_fqn is not None:
            self._signals.watchable_dropped.emit(emit_drop_fqn)

    def set_watchable_mode(self, node_type: RegistryNodeType, string_id: str, name: str, available: bool = True) -> None:
        """Sets this widget in watchable mode. in this mode, it display the watchable name with an icon and text edition
        is not possible. Only the clear button can alter it."""
        for action in list(self.actions()):  # Remove any previous left icon
            self.removeAction(action)
        watchable_icon = scrutiny_get_theme().load_tiny_icon(nodetype_2_icon(node_type))
        self._watchable_icon_action = self.addAction(watchable_icon, QLineEdit.ActionPosition.LeadingPosition)
        self.setText(name)
        self.setReadOnly(True)
        self._mode = self.Mode.WATCHABLE
        self._adjust_watchable_mode_margins()
        self._loaded_watchable = FqnNamePair(
            fqn=FQN.make(node_type, string_id),
            name=name)
        self.set_watchable_available(available)
        self._update_cursor()

    def set_watchable_available(self, available: bool) -> None:
        if not self.is_watchable_mode():
            raise ValueError("Cannot call set_watchable_available when in text mode")

        self._set_style_available(available)

    def _set_style_available(self, available: bool) -> None:
        font = self.font()
        font.setStrikeOut(not available)
        self.setFont(font)

    def _adjust_watchable_mode_margins(self) -> None:
        margins = self.textMargins()
        click_rect, icon_rect = self._clear_button_geometry()
        margins.setRight(click_rect.width())
        self.setTextMargins(margins)

    def _update_cursor(self) -> None:
        if self._mode == self.Mode.WATCHABLE:
            if self._mouse_over_clear_button:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)
        elif self._mode == self.Mode.TEXT:
            if self._text_mode_enabled:
                self.setCursor(Qt.CursorShape.IBeamCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)

    def set_text_mode(self) -> None:
        """Sets this widget in text mode. In this mode, this widget behaves like a normal QLineEdit (if text_mode is allowed)"""
        if self._mode == self.Mode.WATCHABLE:
            watchable = self.get_watchable()
            assert self._watchable_icon_action is not None
            self.removeAction(self._watchable_icon_action)
            self.setText("")
            readonly = not self._text_mode_enabled
            self.setReadOnly(readonly)
            margins = self.textMargins()
            margins.setRight(0)
            self.setTextMargins(margins)
            self._mode = self.Mode.TEXT
            self._mouse_over_clear_button = False
            self._clear_being_clicked = False
            self._loaded_watchable = None
            self._update_cursor()

            if watchable is not None:
                self._signals.watchable_cleared.emit(watchable.fqn)
        self._set_style_available(True)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._mode == self.Mode.WATCHABLE:
            if event.key() == Qt.Key.Key_Delete or event.key() == Qt.Key.Key_Backspace:
                self.set_text_mode()
        super().keyPressEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)

        if self._mode == self.Mode.WATCHABLE:
            HOVERED_COLOR = scrutiny_get_theme_prop(ScrutinyThemeProperties.WATCHABLE_LINE_EDIT_CLEAR_BTN_HOVER_COLOR)
            PRESSED_COLOR = scrutiny_get_theme_prop(ScrutinyThemeProperties.WATCHABLE_LINE_EDIT_CLEAR_BTN_PRESSED_COLOR)

            click_rect, icon_rect = self._clear_button_geometry()
            pixmap = self._clear_icon.pixmap(icon_rect.size())
            painter = QPainter(self)

            background_color: Optional[QColor] = None
            if self.underMouse():
                if self._clear_being_clicked:
                    background_color = PRESSED_COLOR
                elif self._mouse_over_clear_button:
                    background_color = HOVERED_COLOR

            if background_color is not None:
                painter.setPen(background_color)
                painter.setBrush(background_color)
                painter.drawRect(click_rect)

            icon_topleft = icon_rect.topLeft()
            if self._clear_being_clicked:
                icon_topleft += QPoint(1, 1)

            painter.drawPixmap(icon_topleft, pixmap)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._mode == self.Mode.WATCHABLE:
            click_rect, icon_rect = self._clear_button_geometry()
            self._mouse_over_clear_button = click_rect.contains(event.pos())

        self._update_cursor()
        self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        super().mousePressEvent(event)
        if self._mode == self.Mode.WATCHABLE:
            click_rect, icon_rect = self._clear_button_geometry()
            if click_rect.contains(event.pos()):
                self._clear_being_clicked = True
                self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        super().mouseReleaseEvent(event)
        if self._mode == self.Mode.WATCHABLE and self._clear_being_clicked:
            click_rect, icon_rect = self._clear_button_geometry()
            if click_rect.contains(event.pos()):
                self.set_text_mode()

        self._clear_being_clicked = False
        self.update()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self.is_watchable_mode():
            self._adjust_watchable_mode_margins()

    def get_watchable(self) -> Optional[FqnNamePair]:
        return self._loaded_watchable

    def is_text_mode(self) -> bool:
        return self._mode == self.Mode.TEXT

    def is_watchable_mode(self) -> bool:
        return self._mode == self.Mode.WATCHABLE

    def set_default_state(self) -> None:
        scrutiny_get_theme().set_default_state(self)

    def set_error_state(self) -> None:
        scrutiny_get_theme().set_error_state(self)

    def get_state(self) -> DictState:
        """Export state to a dict"""
        if self.is_text_mode():
            return {
                'mode': 'text',
                'text_content': self.text(),
                'watchable_fqn': "",
                'watchable_name': ""
            }
        elif self.is_watchable_mode():
            assert self._loaded_watchable is not None
            return {
                'mode': 'watchable',
                'text_content': "",
                'watchable_fqn': self._loaded_watchable.fqn,
                'watchable_name': self._loaded_watchable.name
            }
        else:
            raise NotImplementedError(f"Unknown mode for {self.__class__.__name__}")

    def load_state(self, v: DictState) -> None:
        """Reload state from a dict."""
        try:
            assert 'mode' in v

            if v['mode'] == 'text':
                assert 'text_content' in v
                assert isinstance(v['text_content'], str)

                self.set_text_mode()
                self.setText(v['text_content'])
            elif v['mode'] == 'watchable':
                assert 'watchable_fqn' in v
                assert 'watchable_name' in v
                assert isinstance(v['watchable_fqn'], str)
                assert isinstance(v['watchable_name'], str)

                try:
                    parsed = FQN.parse(v['watchable_fqn'])
                except Exception:
                    return
                self.set_watchable_mode(parsed.node_type, parsed.path, v['watchable_name'])
            else:
                return
        except AssertionError:
            raise ValueError("Invalid state dictionary")

    def clear(self) -> None:
        self.set_default_state()
        self.set_text_mode()
        super().clear()
