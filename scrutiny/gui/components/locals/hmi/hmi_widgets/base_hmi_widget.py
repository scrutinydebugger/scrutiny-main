#    base_hmi_widget.py
#        Base class for every widgets part of a HMI component.
#
#   - License : MIT - See LICENSE file
#   - Project : Scrutiny Debugger (github.com/scrutinydebugger/scrutiny-main)
#
#    Copyright (c) 2026 Scrutiny Debugger

__all__ = ['BaseHMIWidget', 'WatchableValueType', 'HMIWidgetValueUpdateCallback']

from dataclasses import dataclass
import functools
import time
import logging
import enum

from PySide6.QtWidgets import QWidget, QGraphicsItem, QStyleOptionGraphicsItem
from PySide6.QtGui import QPainter, QPixmap, QIcon
from PySide6.QtCore import QSize, QRectF, QPointF, QObject, Qt, Signal, QTimer

from scrutiny.gui.app_settings import app_settings
from scrutiny.gui.widgets.watchable_line_edit import WatchableLineEdit
from scrutiny.gui.widgets.tooltip_form_layout import TooltipFormLayout
from scrutiny.gui.components.locals.hmi.hmi_edit_grid import HMIEditGrid
from scrutiny.gui.components.locals.hmi.hmi_theme import HMITheme
from scrutiny.gui.components.locals.hmi.common.hit_zones import BaseHitZone
from scrutiny.gui.core.watchable_registry.fqn import FQN
from scrutiny.gui.core.watchable_registry.common import RegistryNodeType
from scrutiny.gui.core.fqn_name_pair import FqnNamePair
from scrutiny.gui.core.watchable_registry.common import WatcherIdType, RegistryValueUpdate
from scrutiny.gui.core.watchable_registry.errors import WatchableRegistryNodeNotFoundError
from scrutiny.gui.component_app_interface import AbstractComponentAppInterface
from scrutiny.gui.tools.invoker import invoke_later
from scrutiny.gui.themes import scrutiny_get_theme
from scrutiny.gui import assets
from scrutiny.tools.global_counters import global_i64_counter
from scrutiny.tools.typing import *
from scrutiny.tools import validation
from scrutiny import tools
from scrutiny.gui.lang.translator import tr

T = TypeVar('T')

WatchableValueType: TypeAlias = Optional[Union[bool, float, int]]
HMIWidgetValueUpdateCallback: TypeAlias = Callable[[WatchableValueType], None]


class WatchableStateDict(TypedDict):
    fqn: str
    name: str


class ValueSlotStateDict(TypedDict):
    datatype: Literal['text', 'watchable']
    data: Union[str, WatchableStateDict]


class HandlePosition(enum.Enum):
    TOPLEFT = enum.auto()
    TOPMID = enum.auto()
    TOPRIGHT = enum.auto()
    MIDLEFT = enum.auto()
    MIDRIGHT = enum.auto()
    BOTTOMLEFT = enum.auto()
    BOTTOMMID = enum.auto()
    BOTTOMRIGHT = enum.auto()


@dataclass(init=False)
class ValueSlot:

    class _Signals(QObject):
        text_value_changed = Signal(object)

    @dataclass(frozen=True)
    class ValueOverride:
        value: Union[int, float, bool]
        override_id: int

    name: str
    """The name of the slot. used to generate a unique id and logging"""
    display_name: str
    """The name displayed in the library"""
    watchable_line_edit: WatchableLineEdit
    """The widget that the user can drop a watchable in"""
    watcher_id: str
    """A unique ID used to subscribe to value update"""
    last_value_received: WatchableValueType
    """Last value received"""
    last_value_drawn: WatchableValueType
    """Last value drawn. Used to avoid unnecessary redraw"""
    require_redraw: bool
    """A flag that indicate if a redraw of the HMI widget is required when the value of this slot changes"""
    value_update_callback: Optional[HMIWidgetValueUpdateCallback]
    """A callback to be called on value update. Mostly useful when require_redraw=``False``"""
    value_override: Optional[ValueOverride]
    """When set, overrides the watchable value reading with this value. Used to avoid visual glitches while writes are in progress"""
    _signals: _Signals
    """The QT signals"""
    _logger: logging.Logger
    """The logger"""

    def __init__(self,
                 name: str,
                 display_name: str,
                 value_update_callback: Optional[HMIWidgetValueUpdateCallback] = None,
                 require_redraw: bool = True,
                 allow_writable_only: bool = False
                 ) -> None:
        self.name = name
        self.display_name = display_name
        self.watchable_line_edit = WatchableLineEdit()
        supported_node_types = RegistryNodeType.all()
        if allow_writable_only:
            supported_node_types.remove(RegistryNodeType.Math)
        self.watchable_line_edit.set_allowed_types(supported_node_types)
        self.watcher_id = f'{name}{global_i64_counter()}'
        self.last_value_received = None
        self.last_value_drawn = None
        self.value_update_callback = value_update_callback
        self.require_redraw = require_redraw
        self.value_override = None
        self._signals = self._Signals()
        self._logger = logging.getLogger(self.__class__.__name__)

        self.watchable_line_edit.set_text_mode_enabled(not allow_writable_only)
        self.watchable_line_edit.textChanged.connect(self._text_changed_slot)

    @property
    def signals(self) -> _Signals:
        return self._signals

    def _text_changed_slot(self, text: str) -> None:
        """Called when the value is changed manually"""
        if self.watchable_line_edit.is_text_mode():
            val = self._read_text_val(text)
            self._signals.text_value_changed.emit(val)

    def _read_text_val(self, textval: str) -> WatchableValueType:
        """Convert a text value into a numerical value"""
        textval = textval.lower().strip()
        if textval == "true":
            return True
        if textval == "false":
            return False

        try:
            return int(textval)
        except ValueError:
            pass

        try:
            return float(textval)
        except ValueError:
            pass

        return None

    def is_configured(self) -> bool:
        """Returns ``True`` if a value can be obtained from the actual state of this slot"""
        if self.watchable_line_edit.is_text_mode():
            return self._read_text_val(self.watchable_line_edit.text()) is not None
        else:
            return self.watchable_line_edit.get_watchable() is not None

    def get_val(self) -> WatchableValueType:
        """Get the value of this slot, handles both text mode and watchable mode"""
        if self.watchable_line_edit.is_text_mode():
            return self._read_text_val(self.watchable_line_edit.text())
        else:
            if self.value_override is not None:
                return self.value_override.value
            return self.last_value_received

    def get_state_dict(self) -> ValueSlotStateDict:
        if self.watchable_line_edit.is_watchable_mode():
            watchable = self.watchable_line_edit.get_watchable()
            assert watchable is not None
            return {
                'datatype': 'watchable',
                'data': {
                    'name': watchable.name,
                    'fqn': watchable.fqn
                }
            }
        else:
            return {
                'datatype': 'text',
                'data': self.watchable_line_edit.text()
            }

    def load_state_dict(self, state: ValueSlotStateDict) -> None:
        validation.assert_dict_key(state, 'datatype', str)

        if state['datatype'] == 'text':
            validation.assert_dict_key(state, 'data', str)

            self.watchable_line_edit.set_text_mode()
            self.watchable_line_edit.setText(cast(str, state['data']))
        elif state['datatype'] == 'watchable':
            validation.assert_dict_key(state, 'data', dict)
            validation.assert_dict_key(state, 'data.fqn', str)
            validation.assert_dict_key(state, 'data.name', str)

            data = cast(WatchableStateDict, state['data'])
            parsed_fqn = FQN.parse(data['fqn'])
            self.watchable_line_edit.set_watchable_mode(
                name=data['name'],
                node_type=parsed_fqn.node_type,
                string_id=parsed_fqn.string_id
            )
        else:
            raise ValueError(f"Unsupported data type {state['datatype']}")


class EditSelectFrame(QGraphicsItem):
    """The overlay with handles that can be dragged for resizing a widget. Drawn over the real widget in edit mode"""
    RESIZE_HANDLE_HW = 6
    HALF_RESIZE_HANDLE_HW = RESIZE_HANDLE_HW / 2

    def boundingRect(self) -> QRectF:
        # Return the bounding rect of the parent. Follow the widget size
        return self.parentItem().boundingRect()

    def resize_handles_coordinates(self) -> Dict[HandlePosition, QRectF]:
        """Returns the position of every resize handles relative to this widget position"""
        handle_size = QSize(self.RESIZE_HANDLE_HW, self.RESIZE_HANDLE_HW)
        size = self.parentItem().boundingRect().size()
        w = size.width()
        h = size.height()
        left_x = 0
        mid_x = w / 2 - self.HALF_RESIZE_HANDLE_HW
        right_x = w - self.RESIZE_HANDLE_HW
        top_y = 0
        mid_y = h / 2 - self.HALF_RESIZE_HANDLE_HW
        bottom_y = h - self.RESIZE_HANDLE_HW

        return {
            HandlePosition.TOPLEFT: QRectF(QPointF(left_x, top_y), handle_size),
            HandlePosition.TOPMID: QRectF(QPointF(mid_x, top_y), handle_size),
            HandlePosition.TOPRIGHT: QRectF(QPointF(right_x, top_y), handle_size),
            HandlePosition.MIDLEFT: QRectF(QPointF(left_x, mid_y), handle_size),
            HandlePosition.MIDRIGHT: QRectF(QPointF(right_x, mid_y), handle_size),
            HandlePosition.BOTTOMLEFT: QRectF(QPointF(left_x, bottom_y), handle_size),
            HandlePosition.BOTTOMMID: QRectF(QPointF(mid_x, bottom_y), handle_size),
            HandlePosition.BOTTOMRIGHT: QRectF(QPointF(right_x, bottom_y), handle_size),
        }

    def paint(self, painter: QPainter, option: QStyleOptionGraphicsItem, widget: Optional[QWidget] = None) -> None:
        text_color = HMITheme.Color.select_frame_border()
        painter.setPen(text_color)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(self.boundingRect())
        painter.setBrush(text_color)
        handles = self.resize_handles_coordinates()
        for handle in handles.values():
            painter.drawRect(handle)


class SelectionOverlay(QGraphicsItem):
    """The colored overlay drawn over the real widget when selected"""

    def boundingRect(self) -> QRectF:
        return self.parentItem().boundingRect()

    def paint(self, painter: QPainter, option: QStyleOptionGraphicsItem, widget: Optional[QWidget] = None) -> None:
        highlight_color = HMITheme.Color.highlight_overlay()
        highlight_color.setAlpha(0x66)

        painter.setPen(highlight_color)
        painter.setBrush(highlight_color)
        painter.drawRect(self.boundingRect())


class BaseHMIWidget(QGraphicsItem):
    MAX_DRAW_RATE = 15
    """A throttling for the draw rate. Make sure we don't continually redraw if the server streams too fast"""
    MAX_DRAW_RATE_NANOSEC = int(round((1 / MAX_DRAW_RATE) * 1e9))

    HMI_COMPONENT_UPDATE_RATE: Optional[float]
    """The update rate requested to the server when subscribing to a watchable."""

    class _Signals(QObject):
        modified = Signal()

    _vslots: List[ValueSlot]
    """The value list of value slots. Each of them represent an input value passed to the draw function"""
    _app: AbstractComponentAppInterface
    """A reference to the app interface to access the watchable registry."""
    _need_redraw: bool
    """A flag used to implement the redraw throttling"""
    _pending_redraw: bool
    """A flag used to implement the redraw throttling"""
    _redraw_timer: QTimer
    """Timer used to implement the redraw throttling without closures"""
    _last_draw_timestamp_ns: int
    """Timestamp of the last draw() call"""
    _parent_constructor_called: bool
    """A flag to print a proper log when"""
    _size: QSize
    """Size of the HMI widget"""
    _logger: logging.Logger
    """The logger"""
    _signals: _Signals
    """Signals emitted by this widget"""
    _selection_overlay: SelectionOverlay
    """The overlay displayed on top of this widget when selected"""
    _selected: bool
    """A flag indicating if we should display the selection_overlay"""
    _edit_select_frame: EditSelectFrame
    """The overlay displayed around a widget in edit mode"""
    _edit_mode: bool
    """A flag indicating if we should render as Edit mode"""
    _vslot_config_widget: QWidget
    """The widget containing the ValueSlots widget. To be shown when editing this HMI widget"""
    _vslot_config_widget_layout: TooltipFormLayout
    """The layout containing _vslot_config_widget"""
    _instance_id: int
    """A monotonic unique number assigned to the HMI widget"""
    _del_callback: List[Callable[[], None]]
    """A list of callbacks to call when this object is garbage collected."""
    _hit_zone: Optional[BaseHitZone]
    """Object used for knowing if a position is on a visible section of the drawing. Like QT Shape(), but owned and used by the Workzone"""

    def __init__(self, app: AbstractComponentAppInterface) -> None:
        super().__init__()
        self.HMI_COMPONENT_UPDATE_RATE = app_settings().SCRUTINY_GUI_HMI_UPDATE_RATE
        self._instance_id = global_i64_counter()
        self._vslots = []
        self._app = app
        self._need_redraw = False
        self._pending_redraw = False
        self._last_draw_timestamp_ns = time.perf_counter_ns()
        self._redraw_timer = QTimer()
        self._redraw_timer.setSingleShot(True)
        self._redraw_timer.setInterval(int(self.MAX_DRAW_RATE_NANOSEC // 1e6))
        self._redraw_timer.timeout.connect(self._on_redraw_timer)
        self._parent_constructor_called = True
        self._del_callback = []
        self._size = QSize(128, 128)
        self._logger = logging.getLogger(self.__class__.__name__)
        self._signals = self._Signals()
        self._selected = False
        self._selection_overlay = SelectionOverlay(self)
        self._edit_select_frame = EditSelectFrame(self)
        self._edit_select_frame.setZValue(100000)
        self._selection_overlay.setZValue(self._edit_select_frame.zValue() - 1)
        self._hit_zone = None
        self.set_selected(False)
        self.set_edit_mode(False)

        self._vslot_config_widget = QWidget()
        self._vslot_config_widget_layout = TooltipFormLayout(self._vslot_config_widget)

        self.set_size(self.default_size())

        # Make sure we do not redraw the full widget when a child element is redrawn.
        # Will prevent draw loops.
        self.setCacheMode(self.CacheMode.ItemCoordinateCache)

    @property
    def instance_id(self) -> int:
        return self._instance_id

    @property
    def signals(self) -> _Signals:
        return self._signals

    @classmethod
    def get_unique_name(cls) -> str:
        return cls._read_class_prop('_UNIQUE_NAME', str)

    @classmethod
    def get_display_name(cls) -> str:
        return tr(cls._read_class_prop('_DISPLAY_NAME', str))

    @classmethod
    def get_icon_as_pixmap(cls) -> QPixmap:
        icon = cls._read_class_prop('_ICON', assets.Icons)
        return scrutiny_get_theme().load_medium_icon_as_pixmap(icon)

    @classmethod
    def get_icon(cls) -> QIcon:
        icon = cls._read_class_prop('_ICON', assets.Icons)
        return scrutiny_get_theme().load_medium_icon(icon)

    @classmethod
    def _read_class_prop(cls, propname: str, t: Type[T]) -> T:
        if not hasattr(cls, propname):
            raise RuntimeError(f"Class {cls.__name__} has not defined \"{propname}\" ")
        v = getattr(cls, propname)
        if not isinstance(v, t):
            raise RuntimeError(f"Class {cls.__name__} has defined \"{propname}\" of the wrong type. expected {t.__name__}")
        return v

    def add_del_callback(self, fn: Callable[[], None]) -> None:
        self._del_callback.append(fn)

    def min_width(self) -> int:
        return HMIEditGrid.GRID_SPACING

    def min_height(self) -> int:
        return HMIEditGrid.GRID_SPACING

    @classmethod
    def default_size(cls) -> QSize:
        return QSize(128, 128)

    def set_size(self, size: QSize) -> None:
        self.prepareGeometryChange()
        self._size = size
        self.update()

    def get_size(self) -> QSize:
        return self._size

    def set_edit_mode(self, val: bool) -> None:
        self._edit_mode = val
        self._edit_select_frame.setVisible(val)
        self.update()

    def set_selected(self, val: bool) -> None:
        self._selected = val
        self._selection_overlay.setVisible(val)
        self.update()

    def toggle_selected(self) -> None:
        self.set_selected(not self.is_selected())

    def is_selected(self) -> bool:
        return self._selected

    def declare_value_slot(self,
                           name: str,
                           display_name: str,
                           value_update_callback: Optional[HMIWidgetValueUpdateCallback] = None,
                           require_redraw: bool = True,
                           allow_writable_only: bool = False,
                           tooltip: Optional[str] = None) -> None:
        """Function to be called by the extension of this base class.
        Add a value slot, allowing the user to specify a text value or drag a watchable on it.
        The values are given to the draw function.

        :param display_name: The name shown in the config widget
        :param value_update_callback: An optional callback that can be called each time a new value is received
        :param require_redraw: When ``False``, ``draw()`` is not called when the value changes. Expect to use ``value_update_callback`` when ``False``
        :param allow_writable_only: When ``True``, only writable watchable can be given. (Prevent constants and Math )
        :param tooltip: An optional tooltip to display when hovering the value slot label

        """
        if not (hasattr(self, '_parent_constructor_called')):
            raise RuntimeError("Parent constructor not called")
        used_names = set([vslot.name for vslot in self._vslots])
        if name in used_names:
            raise ValueError(f"Duplicate watchable slot with name {name}")

        vslot = ValueSlot(
            name=name,
            display_name=display_name,
            value_update_callback=value_update_callback,
            require_redraw=require_redraw,
            allow_writable_only=allow_writable_only,
        )

        self._vslots.append(vslot)
        self._vslot_config_widget_layout.add_row_tooltip(vslot.display_name, vslot.watchable_line_edit, tooltip)

        watchable_val_update_slot = functools.partial(self._watchable_update_callback, vslot)
        self._app.watchable_registry.register_watcher(vslot.watcher_id, watchable_val_update_slot, self._unwatch_callback)

        configured_slot = functools.partial(self._vslot_configured_with_watchable_slot, vslot)
        vslot.watchable_line_edit.signals.watchable_dropped.connect(configured_slot)

        config_cleared_slot = functools.partial(self._vslot_config_cleared_slot, vslot)
        vslot.watchable_line_edit.signals.watchable_cleared.connect(config_cleared_slot)

        text_val_update_slot = functools.partial(self._text_update_callback, vslot)
        vslot.signals.text_value_changed.connect(text_val_update_slot)

    def write_value_slot(self,
                         name: str,
                         value: Union[bool, float, int, str],
                         callback: Optional[Callable[[Optional[Exception]], None]] = None
                         ) -> bool:
        """Method meant to be used by an sub class to write a Value Slot.
        If the write succeed, the ValueSlot value will be updated even if no
        new value is received from the server. Avoid visual glitches"""
        vslot = self._get_vslot_by_name_or_raise(name)
        watchable = vslot.watchable_line_edit.get_watchable()   # Responsibility of the caller to block math elements
        if watchable is None:
            return False

        if callback is None:
            callback = lambda *args, **kwargs: None

        # When we write, we place a temporary override on the value given to the HMI widget
        # so it reads what has been written. The override is removed when the write completes.
        # The override is removed after the write is complete (failed or not) only if there is no new write happening,
        # we used a monotonic ID to determine that.
        # If the write is successful, the override value becomes the permanent value before removing it (until next update from server)
        try:
            override: Optional[ValueSlot.ValueOverride] = None
            if not isinstance(value, str):
                override = ValueSlot.ValueOverride(value=value, override_id=global_i64_counter())
                if vslot.value_update_callback is not None:
                    vslot.value_update_callback(value)
                callback = functools.partial(self._write_callback_wrapper, vslot, override.override_id, callback)
            self._app.server_manager.qt_write_watchable_value(watchable.fqn, value, callback)
            vslot.value_override = override
        except Exception as e:
            tools.log_exception(self._logger, e, f"Failed to write value on slot: {vslot.name}")
            return False

        return True

    def destroy(self) -> None:
        """Cleanup function"""
        self._redraw_timer.stop()

        for vslot in self._vslots:
            self._app.watchable_registry.unregister_watcher(vslot.watcher_id)    # Will unwatch all
            vslot.signals.text_value_changed.disconnect()
            vslot.watchable_line_edit.textChanged.disconnect()
            vslot.watchable_line_edit.signals.watchable_dropped.disconnect()
            vslot.watchable_line_edit.signals.watchable_cleared.disconnect()
            vslot.watchable_line_edit.setParent(None)
            vslot.value_update_callback = None

        self._vslots.clear()

        for obj in self._vslot_config_widget.children():
            if isinstance(obj, QWidget):
                obj.setParent(None)

        self._vslot_config_widget.setParent(None)
        config_widget = self.get_config_widget()
        if config_widget is not None:
            config_widget.setParent(None)

        self._need_redraw = False

    def boundingRect(self) -> QRectF:
        return QRectF(QPointF(0, 0), self._size)

    def try_watch_all_vslots(self) -> None:
        """Try to resubscribe to the server for every watchable associated with the declared ValueSlots."""
        for vslot in self._vslots:
            watchable = vslot.watchable_line_edit.get_watchable()
            if watchable is not None:
                self._try_watch(vslot, watchable.fqn)

    def unwatch_all_vslots(self) -> None:
        """Unsubscribe every watchable associated with the declared ValueSlots."""
        for vslot in self._vslots:
            watchable = vslot.watchable_line_edit.get_watchable()
            if watchable is not None:
                self._unwatch_vslot(vslot, watchable.fqn)

    def get_implementation_config_dict(self) -> Dict[str, Any]:
        return {}

    def apply_implementation_config_dict(self, d: Dict[str, Any]) -> bool:
        return False

    def get_value_slots_state(self) -> Dict[str, ValueSlotStateDict]:
        return {vslot.name: vslot.get_state_dict() for vslot in self._vslots}

    def apply_value_slots_state(self, state: Dict[str, ValueSlotStateDict]) -> bool:
        all_good = True
        for name, vslot_state_dict in state.items():
            try:
                validation.assert_type(name, 'name', str)
                validation.assert_type(vslot_state_dict, 'vslot_state_dict', dict)
                vslot = self._get_vslot_by_name_or_raise(name)
                vslot.load_state_dict(vslot_state_dict)  # Can raise
            except Exception as e:
                tools.log_exception(self._logger, e, "Invalid ValueSlot config", str_level=logging.WARNING)
                all_good = False
        return all_good

    def configure_vslot_constant(self, name: str, val: Union[bool, int, float, str]) -> None:
        vslot = self._get_vslot_by_name_or_raise(name)
        vslot.watchable_line_edit.set_text_mode()
        vslot.watchable_line_edit.setText(str(val))
        self._slot_value_update_callback(vslot, vslot.get_val())

    def configure_vslot_watchable(self, name: str, fqn: str, watchable_name: str) -> None:
        vslot = self._get_vslot_by_name_or_raise(name)
        parsed = FQN.parse(fqn)
        vslot.watchable_line_edit.set_watchable_mode(
            node_type=parsed.node_type,
            string_id=parsed.string_id,
            name=watchable_name
        )
        self._vslot_configured_with_watchable_slot(vslot, fqn)

    def emulate_vslot_watchable_value_update(self, name: str, value: Union[bool, float, int]) -> None:
        vslot = self._get_vslot_by_name_or_raise(name)
        if not vslot.watchable_line_edit.is_watchable_mode():
            raise RuntimeError("ValueSot must be in watchable mode to set a value")

        self._slot_value_update_callback(vslot, value)

    def get_vslot_watchable(self, name: str) -> Optional[FqnNamePair]:
        vslot = self._get_vslot_by_name_or_raise(name)
        if not vslot.watchable_line_edit.is_watchable_mode():
            raise RuntimeError("ValueSlot is not in watchable mode")
        return vslot.watchable_line_edit.get_watchable()

    def hit_test(self, pos: QPointF) -> bool:
        if self._hit_zone is None:
            return self.boundingRect().contains(pos)
        else:
            return self._hit_zone.hit_test(pos)

    def invalidate_save(self) -> None:
        self._signals.modified.emit()

# region Private
    def _set_hit_zone(self, zone: Optional[BaseHitZone]) -> None:
        """To be called by child HMI widget"""
        self._hit_zone = zone

    def _write_callback_wrapper(self,
                                vslot: ValueSlot,
                                override_id: int,
                                original_callback: Callable[[Optional[Exception]], None],
                                error: Optional[Exception]) -> None:
        """Callback used to update the ValueSlot value after a successful write. Clear the temporary override
        if this callback is the consequence of the last write done (checked by monotonic ID matching)"""
        if vslot.value_override is not None:
            if vslot.value_override.override_id == override_id:
                if error is None and not isinstance(vslot.value_override.value, str):
                    vslot.last_value_received = vslot.value_override.value

                vslot.value_override = None

        original_callback(error)

    def _get_vslot_by_name(self, name: str) -> Optional[ValueSlot]:
        for vslot in self._vslots:
            if vslot.name == name:
                return vslot
        return None

    def _get_vslot_by_name_or_raise(self, name: str) -> ValueSlot:
        vslot = self._get_vslot_by_name(name)
        if vslot is None:
            raise KeyError(f"No ValueSlot with name {name} in widget of type {self.get_unique_name()}")
        return vslot

    def _slot_value_update_callback(self, vslot: ValueSlot, val: WatchableValueType) -> None:
        """The callback invoked when a ValueSlot value changes"""

        if vslot.value_update_callback is not None:
            if not tools.strict_eq(val, vslot.last_value_received):  # Updated in this function
                vslot.value_update_callback(val)

        if not tools.strict_eq(val, vslot.last_value_drawn):    # Updated in draw()
            if vslot.require_redraw:
                invoke_later(self._redraw_if_allowed)

        vslot.last_value_received = val

    def _text_update_callback(self, vslot: ValueSlot, value: WatchableValueType) -> None:
        """When the ValueSlot is assigned a text value"""
        self._slot_value_update_callback(vslot, value)
        self.invalidate_save()

    def _watchable_update_callback(self, vslot: ValueSlot, watcher_id: WatcherIdType, updates: List[RegistryValueUpdate]) -> None:
        """When the ValueSlot is assigned a value from the server stream"""
        self._slot_value_update_callback(vslot, updates[-1].sdk_update.value)

    def _unwatch_callback(self, watcher_id: Union[str, int], server_path: str, registry_id: int) -> None:
        """Callback invoked when we unsubscribe to a watchable"""
        for vslot in self._vslots:
            if vslot.watcher_id == watcher_id:
                vslot.last_value_received = None
                invoke_later(self._redraw_if_allowed)
                break

    def _vslot_configured_with_watchable_slot(self, vslot: ValueSlot, fqn: str) -> None:
        """When the user drops a watchable on a ValueSlot"""
        self._try_watch(vslot, fqn)
        self.invalidate_save()

    def _vslot_config_cleared_slot(self, vslot: ValueSlot, fqn: str) -> None:
        """When the user removes watchable on a ValueSlot"""
        self._unwatch_vslot(vslot, fqn)
        self.invalidate_save()

    def _try_watch(self, vslot: ValueSlot, fqn: str) -> None:
        """Try to subscribe to the WatchableRegistry (and the server)"""
        try:
            self._app.watchable_registry.watch_fqn(vslot.watcher_id, fqn, self.HMI_COMPONENT_UPDATE_RATE)
            vslot.watchable_line_edit.set_watchable_available(True)
        except WatchableRegistryNodeNotFoundError:
            vslot.watchable_line_edit.set_watchable_available(False)

    def _unwatch_vslot(self, vslot: ValueSlot, fqn: str) -> None:
        """Unsubscribe the watchable of a value slot"""
        # We have a watcher per ValueSlot. No need to cherry pick the unwatch. Just unwatch all
        self._app.watchable_registry.unwatch_all(vslot.watcher_id)

    def _get_slot_by_name(self, name: str) -> ValueSlot:
        for vslot in self._vslots:
            if vslot.name == name:
                return vslot

        raise ValueError(f"No watchable slot with name {name}")

    def get_slot_config_widget(self) -> Optional[QWidget]:
        if len(self._vslots) == 0:
            return None

        return self._vslot_config_widget

    def get_vslot_val_by_name(self, name: str) -> WatchableValueType:
        vslot = self._get_vslot_by_name_or_raise(name)
        return vslot.get_val()

    def _get_vslot_vals_for_draw(self) -> Dict[str, Optional[WatchableValueType]]:
        """Read and returns the actual values of each ValueSlot"""

        def compute_single(vslot: ValueSlot) -> Optional[WatchableValueType]:
            if vslot.watchable_line_edit.is_text_mode():
                vslot.last_value_drawn = vslot.get_val()
            else:
                watchable = vslot.watchable_line_edit.get_watchable()
                if watchable is None:
                    return None

                if not self._app.watchable_registry.is_watchable_fully_available_fqn(watchable.fqn):
                    return None

                vslot.last_value_drawn = vslot.get_val()

            return vslot.last_value_drawn

        return {vslot.name: compute_single(vslot) for vslot in self._vslots}

    def _on_redraw_timer(self) -> None:
        """Callback for the redraw timer."""
        self._pending_redraw = False
        if self._need_redraw:   # Maybe a redraw already occurred in between. Ignore if it happened
            self._redraw_if_allowed()

    def _redraw_later(self) -> None:
        """Request to redraw after a fixed delay"""
        if not self._pending_redraw:    # Prevent stacking redraw requests
            self._pending_redraw = True
            self._redraw_timer.start()

    def _redraw_if_allowed(self) -> None:
        """Try to trigger a call to ``draw()``. If throttled, the draw() request will be remembered and retriggered letter"""
        updated = False
        self._need_redraw = True    # Flag used

        dt_ns = time.perf_counter_ns() - self._last_draw_timestamp_ns
        if dt_ns > self.MAX_DRAW_RATE_NANOSEC:
            self.update()
            updated = True

        if not updated:
            self._redraw_later()

    def resize_handles_coordinates(self) -> Dict[HandlePosition, QRectF]:
        return self._edit_select_frame.resize_handles_coordinates()

# endregion

    def paint(self, painter: QPainter, option: QStyleOptionGraphicsItem, widget: Optional[QWidget] = None) -> None:
        self._pending_redraw = False
        self._need_redraw = False

        values = self._get_vslot_vals_for_draw()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        self.draw(values, self._edit_mode, painter)

        self._last_draw_timestamp_ns = time.perf_counter_ns()

    def left_mouse_down(self, pos: QPointF) -> Qt.CursorShape:
        return Qt.CursorShape.ArrowCursor

    def left_mouse_up(self, pos: Optional[QPointF]) -> Qt.CursorShape:
        return Qt.CursorShape.ArrowCursor

    def mouse_move(self, pos: QPointF) -> Qt.CursorShape:
        return Qt.CursorShape.ArrowCursor

    def setZValue(self, val: float) -> None:
        super().setZValue(val)
        self.invalidate_save()

# region Abstracts methods

    def draw(self,
             values: Dict[str, WatchableValueType],
             edit_mode: bool,
             painter: QPainter
             ) -> None:
        raise NotImplementedError("draw() must be overridden")

    def valid_size(self, size: QSize) -> bool:
        return size.width() >= HMIEditGrid.GRID_SPACING and size.height() >= HMIEditGrid.GRID_SPACING

    def get_config_widget(self) -> Optional[QWidget]:
        return None

# endregion

    def __del__(self) -> None:
        self._logger.debug(f"Deleting HMI widget of type {self.get_unique_name()}")
        for cb in self._del_callback:
            cb()
