#    continuous_graph_component.py
#        A component that makes a real time graphs of the values streamed by the server
#
#   - License : MIT - See LICENSE file
#   - Project : Scrutiny Debugger (github.com/scrutinydebugger/scrutiny-main)
#
#    Copyright (c) 2025 Scrutiny Debugger

__all__ = ['ContinuousGraphComponent']

from datetime import datetime
import functools
import math
from pathlib import Path
from dataclasses import dataclass
import logging

from PySide6.QtGui import QContextMenuEvent, QKeyEvent, QIcon
from PySide6.QtWidgets import (QHBoxLayout, QSplitter, QWidget, QVBoxLayout,
                               QPushButton, QFormLayout, QSpinBox, QLineEdit, QLabel)
from PySide6.QtCore import Qt, QPointF, QTimer, QRectF
from PySide6.QtCharts import QLineSeries

from scrutiny import sdk
from scrutiny import tools
from scrutiny.tools import validation
from scrutiny.gui import assets
from scrutiny.gui.app_settings import app_settings
from scrutiny.gui.tools import prompt
from scrutiny.gui.tools.invoker import invoke_later, invoke_in_qt_thread
from scrutiny.gui.core.export_chart_csv import export_chart_csv_threaded, make_csv_headers
from scrutiny.gui.core.watchable_registry.common import RegistryValueUpdate, RegistryNodeType
from scrutiny.gui.core.watchable_registry.errors import WatchableRegistryNodeNotFoundError
from scrutiny.gui.core.watchable_registry.fqn import FQN
from scrutiny.gui.widgets.feedback_label import FeedbackLabel
from scrutiny.gui.widgets.graph_signal_tree import GraphSignalTree, ChartSeriesWatchableStandardItem, AxisContent
from scrutiny.gui.dialogs.chart_range_edit_dialog import ChartRangeEditDialog
from scrutiny.gui.widgets.base_chart import (
    ScrutinyLineSeries, ScrutinyValueAxisWithMinMax, ScrutinyChartView, ScrutinyChart,
    ScrutinyChartToolBar, XValuesData, GridConfiguration)
from scrutiny.gui.widgets.scrutiny_qmenu import ScrutinyQMenu
from scrutiny.gui.components.locals.base_local_component import ScrutinyGUIBaseLocalComponent
from scrutiny.gui.components.locals.continuous_graph.csv_logging_menu import CsvLoggingMenuWidget
from scrutiny.gui.components.locals.continuous_graph.realtime_line_series import RealTimeScrutinyLineSeries
from scrutiny.gui.components.locals.continuous_graph.graph_statistics import GraphStatistics
from scrutiny.gui.core.persistent_data import gui_persistent_data
from scrutiny.gui.themes import scrutiny_get_theme
from scrutiny.sdk.listeners.csv_logger import CSVLogger
from scrutiny.gui.components.common import chart_mixins
from scrutiny.gui.lang.translator import tr

from scrutiny.tools.typing import *


class State:

    class Watchable(TypedDict):
        fqn: str
        text: str

    class AxisContent(TypedDict):
        text: str
        signals: List["State.Watchable"]

    class ComponentState(TypedDict):
        signals: List["State.AxisContent"]
        graph_width_sec: int
        csv_logging: CsvLoggingMenuWidget.SerializableState
        grid_config: GridConfiguration.SerializableDict


@dataclass(slots=True)
class ContinuousGraphState:
    acquiring: bool
    """We are subscribed to new data update. Data are being actively streamed by the server and points are logged"""
    paused: bool
    """Values are still streamed by the server and logged in memory but are not displayed on the graph allowing the user to inspect."""
    has_content: bool
    """Indicates that the graph is non-empty."""
    use_opengl: bool
    """Indicates that we are using opengl. Coming from an application wide parameter"""
    chart_toolbar_wanted: bool
    """Indicates that the user wants to see the chart toolbar"""

    def autoscale_enabled(self) -> bool:
        return self.acquiring and not self.paused and self.has_content

    def has_non_moving_content(self) -> bool:
        if not self.has_content:
            return False

        if self.acquiring and not self.paused:
            return False

        return True

    def has_moving_content(self) -> bool:
        if not self.has_content:
            return False

        return self.acquiring and not self.paused

    def should_use_decimated_data(self) -> bool:
        return self.has_moving_content()

    def allow_save_csv(self) -> bool:
        return self.has_non_moving_content()

    def allow_save_image(self) -> bool:
        return self.has_non_moving_content()

    def allow_zoom(self) -> bool:
        return self.has_non_moving_content()

    def allow_drag(self) -> bool:
        return self.has_non_moving_content()

    def must_lock_signal_tree(self) -> bool:
        return self.has_content

    def require_flush_on_resolution_change(self) -> bool:
        return not self.paused

    def should_display_overlay(self) -> bool:
        return self.has_content

    def enable_clear_button(self) -> bool:
        return self.has_content and not self.acquiring

    def enable_pause_button(self) -> bool:
        return self.acquiring

    def enable_startstop_button(self) -> bool:
        return True

    def can_display_toolbar(self) -> bool:
        return self.has_non_moving_content()

    def hide_chart_toolbar(self) -> None:
        self.chart_toolbar_wanted = False

    def allow_chart_toolbar(self) -> None:
        self.chart_toolbar_wanted = True

    def must_display_toolbar(self) -> bool:
        return self.can_display_toolbar() and self.chart_toolbar_wanted

    def allow_display_callout(self) -> bool:
        return self.has_non_moving_content()

    def enable_reset_zoom_button(self) -> bool:
        return self.has_content

    def enable_showhide_stats_button(self) -> bool:
        return self.has_content

    def enable_csv_logging_menu(self) -> bool:
        return not self.acquiring

    def enable_edit_range_menu(self) -> bool:
        return self.has_non_moving_content()


class ContinuousGraphComponent(ScrutinyGUIBaseLocalComponent):
    instance_name: str

    _NAME = "Continuous Graph"
    _TYPE_ID = 'continuous_graph'

    DEFAULT_GRAPH_MAX_WIDTH = 30
    MAX_SIGNALS = 32
    Y_AXIS_MARGIN = 0.02

    _state: ContinuousGraphState
    """The state variable used to change the behavior of the component """
    _chartview: ScrutinyChartView
    """The QT chartview"""
    _chart_toolbar: ScrutinyChartToolBar
    """The toolbar that let the user control the zoom"""
    _x1val_label: QLabel
    """The label above the signal tree that shows the X1 value when moving the chart cursor"""
    _x2val_label: QLabel
    """The label above the signal tree that shows the X2 value when moving the chart cursor"""
    _xdiffval_label: QLabel
    """The label above the signal tree that shows the Delta X value when moving the chart cursor"""
    _signal_tree: GraphSignalTree
    """The right menu with axis and signal"""
    _btn_start_stop: QPushButton
    """The start/stop button"""
    _btn_pause: QPushButton
    """The Pause button"""
    _btn_clear: QPushButton
    """The "clear" button"""
    _spinbox_graph_max_width: QSpinBox
    """Spinbox to select the X-size of the graph in the GUI"""
    _csv_log_menu: CsvLoggingMenuWidget
    """The widget with all the configurations for the CSV logger"""
    _feedback_label: FeedbackLabel
    """A label to report error to the user"""
    _registryid2series: Dict[int, RealTimeScrutinyLineSeries]
    """A dictionary mapping server_id associated with ValueUpdates broadcast by the server to their respective signal (a tree item, which has a reference to the chart series) """
    _first_val_dt: Optional[datetime]
    """The server timestamp of the first value gotten. Used to offset the ValueUpdates timestamps to 0"""
    _graph_maintenance_timer: QTimer
    """A timer to periodically remove data and do some non-real time computation"""
    _graph_max_width: float
    """The maximum width of the X-Axis (max-min). Used to delete expired data"""
    _y_minmax_recompute_index: int
    """A persistent index used to recompute the minmax of all the Y series in round robin fashion. Used this index to reduce the CPU load by doing 1 series per call"""
    _x_resolution: float
    """The actual X resolution in sec. This value is given to the series decimator"""
    _stats: GraphStatistics
    """Graph statistics displayed to the user in real time"""
    _yaxes: List[ScrutinyValueAxisWithMinMax]
    """All the Y-Axes defined by the user"""
    _graph_sfd: Optional[sdk.SFDInfo]
    """The Scrutiny Firmware Description loaded when starting the acquisition"""
    _graph_device_info: Optional[sdk.DeviceInfo]
    """The details about the device when starting the acquisition"""
    _last_decimated_flush_paint_in_progress: bool
    """A flag indicated that the repaint event following a data flush has not been completed yet.
    Used for auto-throttling of the repaint rate when the CPU is overloaded"""
    _csv_logger: Optional[CSVLogger]
    """The CSV logger that will save value update to disk in real time. Runs in the UI thread."""
    _teared_down: bool
    """Flag indicating that we have torn down the component"""

    @classmethod
    def get_icon(cls) -> QIcon:
        return scrutiny_get_theme().load_medium_icon(assets.Icons.ContinuousGraph)

    def setup(self) -> None:
        self._registryid2series = {}

        self._yaxes = []
        self._x_resolution = 0
        self._graph_sfd = None
        self._graph_device_info = None
        self._last_decimated_flush_paint_in_progress = False
        self._csv_logger = None
        self._first_val_dt = None
        self._y_minmax_recompute_index = 0
        self._teared_down = False

        self._state = ContinuousGraphState(
            acquiring=False,
            paused=False,
            has_content=False,
            use_opengl=app_settings().opengl_enabled,
            chart_toolbar_wanted=True
        )

        def make_right_side() -> QWidget:
            right_side = QWidget()
            right_side_layout = QVBoxLayout(right_side)

            self._x1val_label = QLabel()
            self._x2val_label = QLabel()
            self._xdiffval_label = QLabel()

            # Series on continuous graph don't have their X value aligned.
            # We can only show the value next to each point, not all together in the tree
            self._signal_tree = GraphSignalTree(self.app.watchable_registry)
            self._signal_tree.setMinimumWidth(self._signal_tree.sizeHint().width())
            self._signal_tree.signals.selection_changed.connect(self._selection_changed_slot)

            self._btn_start_stop = QPushButton("")
            self._btn_start_stop.clicked.connect(self._btn_start_stop_slot)
            self._btn_pause = QPushButton(tr("Pause"))
            self._btn_pause.clicked.connect(self._btn_pause_slot)
            self._btn_clear = QPushButton(tr("Clear"))
            self._btn_clear.clicked.connect(self._btn_clear_slot)

            param_widget = QWidget()
            param_layout = QFormLayout(param_widget)

            self._spinbox_graph_max_width = QSpinBox()
            self._spinbox_graph_max_width.setMaximum(600)
            self._spinbox_graph_max_width.setMinimum(0)
            self._spinbox_graph_max_width.setValue(self.DEFAULT_GRAPH_MAX_WIDTH)
            self._spinbox_graph_max_width.valueChanged.connect(self._spinbox_graph_max_width_changed_slot)
            self._spinbox_graph_max_width.setKeyboardTracking(False)

            param_layout.addRow(tr("Graph width (s)"), self._spinbox_graph_max_width)

            self._feedback_label = FeedbackLabel()
            self._graph_maintenance_timer = QTimer()
            self._graph_maintenance_timer.setInterval(1000)
            self._graph_maintenance_timer.timeout.connect(self._graph_maintenance_timer_slot)
            self._csv_log_menu = CsvLoggingMenuWidget()

            start_pause_line = QWidget()
            start_pause_line_layout = QHBoxLayout(start_pause_line)
            start_pause_line_layout.setContentsMargins(0, 0, 0, 0)
            start_pause_line_layout.addWidget(self._btn_start_stop)
            start_pause_line_layout.addWidget(self._btn_pause)

            right_side_layout.addWidget(self._x1val_label)
            right_side_layout.addWidget(self._x2val_label)
            right_side_layout.addWidget(self._xdiffval_label)
            right_side_layout.addWidget(self._signal_tree)
            right_side_layout.addWidget(self._csv_log_menu)
            right_side_layout.addWidget(param_widget)
            right_side_layout.addWidget(start_pause_line)
            right_side_layout.addWidget(self._btn_clear)
            right_side_layout.addWidget(self._feedback_label)

            right_side.setTabOrder(self._signal_tree, self._csv_log_menu)
            right_side.setTabOrder(self._csv_log_menu, param_widget)
            right_side.setTabOrder(param_widget, start_pause_line)
            right_side.setTabOrder(start_pause_line, self._btn_clear)

            return right_side

        def make_left_side() -> QWidget:
            chart = ScrutinyChart()
            xaxis = ScrutinyValueAxisWithMinMax()
            xaxis.setTitleText(tr("Time [s]"))
            xaxis.setTitleVisible(True)
            xaxis.deemphasize()   # Default state

            chart.addAxis(xaxis, Qt.AlignmentFlag.AlignBottom)
            self._stats = GraphStatistics(chart)
            self._stats.overlay().setPos(0, 0)

            self._chartview = ScrutinyChartView()
            self._chartview.setChart(chart)
            self._chartview.signals.context_menu_event.connect(self._chart_context_menu_slot)
            self._chartview.signals.paint_finished.connect(self._paint_finished_slot)
            self._chartview.signals.zoombox_selected.connect(self._chartview_zoombox_selected_slot)
            self._chartview.signals.key_pressed.connect(self._chartview_key_pressed_slot)
            self._chartview.set_interaction_mode(ScrutinyChartView.InteractionMode.SELECT_ZOOM)

            self._chart_toolbar = ScrutinyChartToolBar(self._chartview)

            left_side = QWidget()
            left_side_layout = QVBoxLayout(left_side)
            left_side_layout.setContentsMargins(0, 0, 0, 0)
            left_side_layout.addWidget(self._chartview)

            return left_side

        right_side = make_right_side()
        left_side = make_left_side()

        splitter = QSplitter()
        splitter.setOrientation(Qt.Orientation.Horizontal)
        splitter.setContentsMargins(0, 0, 0, 0)
        splitter.setHandleWidth(5)
        splitter.addWidget(left_side)
        splitter.addWidget(right_side)
        splitter.setCollapsible(0, False)  # Cannot collapse the graph
        splitter.setCollapsible(1, True)  # Can collapse the right menu
        splitter.setObjectName("MainSplitter")

        layout = QHBoxLayout(self)
        layout.addWidget(splitter)

        self._chartview.configure_chart_cursor(self._signal_tree, self._update_xval)

        # App integration
        self.app.watchable_registry.signals.content_changed.connect(self._registry_changed_slot)
        self.app.watchable_registry.register_watcher(self.instance_name, self._val_update_callback, self._unwatch_callback)
        self._apply_internal_state()

    def ready(self) -> None:
        """Called when the component is inside the dashboard and its dimensions are computed"""
        # Make the right menu as small as possible. Only works after the widget is loaded. we need the ready() function for that
        splitter = self.findChild(QSplitter, "MainSplitter")
        assert splitter is not None
        splitter.setSizes([self.width(), self._signal_tree.minimumWidth()])
        self._apply_internal_state()

    def teardown(self) -> None:
        """Called when the component is removed from the dashboard"""
        self.stop_acquisition()
        self.clear_graph()
        self._chartview.teardown()  # Break the ties with the treeview
        self.app.watchable_registry.unregister_watcher(self._watcher_id())
        self._teared_down = True

    def get_state(self) -> Dict[Any, Any]:
        def axis_content_to_state(v: AxisContent) -> State.AxisContent:
            return {
                'text': v.axis_name,
                'signals': [
                    {'fqn': signal_item.fqn, 'text': signal_item.text()} for signal_item in v.signal_items
                ]
            }

        signals = [axis_content_to_state(sig) for sig in self._signal_tree.get_signals()]

        state: State.ComponentState = {
            'signals': signals,
            'graph_width_sec': self._spinbox_graph_max_width.value(),
            'csv_logging': self._csv_log_menu.get_state(),
            'grid_config': self._chartview.chart().get_grid_config().to_serializable_dict()
        }

        return cast(Dict[Any, Any], state)

    def load_state(self, state_untyped: Dict[Any, Any]) -> bool:
        state = cast(State.ComponentState, state_untyped)
        fully_valid = True

        log_and_suppress_exceptions = tools.LogException(
            logger=self.logger,
            exc=Exception,
            msg="Invalid state to reload",
            str_level=logging.WARNING,
            suppress_exception=True)

        with log_and_suppress_exceptions:
            validation.assert_dict_key(state, 'csv_logging', dict)
            if self._csv_log_menu.load_state(state["csv_logging"]) == False:
                fully_valid = False

        with log_and_suppress_exceptions:
            validation.assert_dict_key(state, 'graph_width_sec', int)
            self._spinbox_graph_max_width.setValue(state['graph_width_sec'])

        with log_and_suppress_exceptions:
            validation.assert_dict_key(state, 'signals', list)
            signal_tree_model = self._signal_tree.real_model()
            signal_tree_model.removeRows(0, signal_tree_model.rowCount())
            try:
                for axis_content in state['signals']:
                    validation.assert_dict_key(axis_content, 'text', str)
                    validation.assert_dict_key(axis_content, 'signals', list)
                    axis_item = signal_tree_model.add_axis(axis_content["text"])

                    for signal in axis_content["signals"]:
                        validation.assert_dict_key(signal, 'fqn', str)
                        validation.assert_dict_key(signal, 'text', str)
                        parsed = FQN.parse(signal["fqn"])
                        series_item = ChartSeriesWatchableStandardItem(
                            fqn=signal["fqn"],
                            node_type=parsed.node_type,
                            text=signal["text"]
                        )
                        axis_item.appendRow(signal_tree_model.make_watchable_item_row(series_item))
            except Exception as e:
                signal_tree_model.removeRows(0, signal_tree_model.rowCount())
                self.logger.warning(f"Invalid signal list. {e}")
                raise e

            self._signal_tree.update_all_availabilities()

        if 'grid_config' in state:
            with log_and_suppress_exceptions:
                grid_config = GridConfiguration.from_serializable_dict(state['grid_config'])
                self._chartview.chart().set_grid_config(grid_config)

        if log_and_suppress_exceptions.exception_logged:
            fully_valid = False

        return fully_valid

    def visibilityChanged(self, visible: bool) -> None:
        """Called when the dashboard component is either hidden or showed"""
        if not self._teared_down:
            self._chartview.setEnabled(visible)

    # region Controls

    def clear_graph(self) -> None:
        """Delete the graph content and reset the state to of the component to a vanilla state"""
        self._chartview.chart().hide_mouse_callout()
        self._chart_toolbar.disable_chart_cursors()
        self._chartview.chart().removeAllSeries()
        self._clear_stats_and_hide()
        self._signal_tree.detach_all_chart_elements()

        for yaxis in self._yaxes:
            with tools.SuppressException():
                self._chartview.chart().removeAxis(yaxis)

        self._registryid2series.clear()
        xaxis = self._get_x_axis()
        xaxis.setRange(0, 1)
        xaxis.clear_minmax()
        self._yaxes.clear()
        self._state.has_content = False
        self._first_val_dt = None
        self._graph_sfd = None
        self._graph_device_info = None
        self._last_decimated_flush_paint_in_progress = False

    def stop_acquisition(self) -> None:
        """Stop an ongoing acquisition"""
        self._stop_periodic_graph_maintenance()     # Not required anymore
        self.app.watchable_registry.unwatch_all(self._watcher_id())  # Stops to flow of values
        self._state.acquiring = False
        self._state.paused = False

        if self._csv_logger is not None:
            self._csv_logger.stop()
            self._csv_logger = None

        if not self._feedback_label.is_error():
            self._feedback_label.clear()    # Remove CSV saving message

        self._chartview.setDisabled(True)   # Disable while we do lots of operations on the graph

        for series in self._all_series():
            series.stop_decimator()         # Flush pending data to the output. Not necessary, future proofing here
            # When stopped, the user wants to see everything.CPU can handle a single draw. Require all data for CSV export.
            series.flush_full_dataset()

        self._recompute_xaxis_minmax_and_delete_old_data()              # Doesn't change the range, just finds the min/max
        self._round_robin_recompute_single_series_min_max(full=True)    # Update a single series at a time to reduce the load on the CPU
        self._update_yaxes_minmax_based_on_series_minmax()              # Recompute min/max. Only way to shrink the scale reliably.

        self.disable_repaint_rate_measurement()
        self._chartview.setEnabled(True)
        self._maybe_enable_opengl_drawing(False)    # Required for callout to work
        self._apply_internal_state()

    def start_acquisition(self) -> None:
        """Start a graph acquisition"""
        if self._state.acquiring:
            return

        if self._spinbox_graph_max_width.value() == 0:
            self._report_error(tr("Invalid graph width"))
            return

        self._graph_max_width = float(self._spinbox_graph_max_width.value())    # User input
        try:
            if self._csv_log_menu.require_csv_logging():
                if not self._csv_log_menu.check_conflicts():
                    return

            self.clear_graph()
            signals = self._signal_tree.get_signals()   # Read the tree on the right menu
            if len(signals) == 0:
                self._report_error(tr("No signals"))
                return

            if len(signals) > self.MAX_SIGNALS:
                self._report_error(tr("Too many signals. Max={max}").format(max=self.MAX_SIGNALS))
                return

            self._get_x_axis().setRange(0, 1)
            for axis in signals:    # For each axes
                yaxis = ScrutinyValueAxisWithMinMax()
                axis.axis_item.attach_axis(yaxis)
                yaxis.setTitleText(axis.axis_name)
                yaxis.setTitleVisible(True)
                self._yaxes.append(yaxis)
                self._chartview.chart().addAxis(yaxis, Qt.AlignmentFlag.AlignRight)

                for signal_item in axis.signal_items:   # For each watchable under that axis
                    try:
                        # We will use that server ID to lookup the right chart series on value update broadcast by the server
                        # update_rate=None means as fast as possible
                        registry_id = self.app.watchable_registry.watch_fqn(self._watcher_id(), signal_item.fqn, update_rate=None)
                    except WatchableRegistryNodeNotFoundError as e:
                        self._report_error(tr("Signal {name} is not available.").format(name=signal_item.text()))
                        self.app.watchable_registry.unwatch_all(self._watcher_id())
                        self.clear_graph()
                        return

                    series = RealTimeScrutinyLineSeries(self)
                    self._chartview.chart().addSeries(series)
                    signal_item.attach_series(series)
                    signal_item.show_series()
                    self._registryid2series[registry_id] = series  # The main lookup
                    series.setName(signal_item.text())
                    series.attachAxis(self._get_x_axis())
                    series.attachAxis(yaxis)

                    # Click is used to make a line bold when we click. # Hovered to display a callout (only when the graph paused/stopped)
                    series.clicked.connect(functools.partial(self._series_clicked_slot, signal_item))
                    series.hovered.connect(functools.partial(self._series_hovered_slot, signal_item))

            # Latch the device details and loaded SFD so that we can write the info into CSV output, even if it disconnect during the acquisition
            self._graph_sfd = self.app.server_manager.get_loaded_sfd()
            self._graph_device_info = self.app.server_manager.get_device_info()

            # Create the continuous CSV logger if required
            self._csv_logger = None
            if self._csv_log_menu.require_csv_logging():
                try:
                    self._csv_logger = self._csv_log_menu.make_csv_logger(logging_logger=self.logger)
                    self._configure_and_start_csv_logger()
                    gui_persistent_data.global_namespace().set_last_save_dir(self._csv_logger.get_folder())
                except Exception as e:
                    self._csv_logger = None
                    self._report_error(tr("Cannot start CSV logging. {error}").format(error=e))
                    self.app.watchable_registry.unwatch_all(self._watcher_id())
                    self.clear_graph()
                    return

            # Everything went well. Update state variables
            self._state.has_content = True
            self._state.paused = False
            self._state.acquiring = True

            self._first_val_dt = None
            self._last_decimated_flush_paint_in_progress = False
            self._maybe_enable_opengl_drawing(True)   # Reduce CPU usage a lot
            self._change_x_resolution(0)    # 0 mean no decimation
            self.update_emphasize_state()
            self.enable_repaint_rate_measurement()

            # Put toolbar in default state
            self._state.allow_chart_toolbar()
            self._chart_toolbar.disable_chart_cursors()

            self._start_periodic_graph_maintenance()
            self._clear_feedback()
            self._apply_internal_state()
            self.show_stats()
        except Exception as e:
            tools.log_exception(self.logger, e, "Failed to start the acquisition")
            self._report_error(str(e))
            self.stop_acquisition()

    def pause(self) -> None:
        """Pause the real time graph. Flush non-decimated background data buffer to the QChart and prevent further updates."""
        if self._state.paused:
            return

        for series in self._all_series():
            series.flush_full_dataset()
        self.disable_repaint_rate_measurement()
        self._maybe_enable_opengl_drawing(False)
        self._latch_all_axis_range()
        self._state.paused = True
        self._apply_internal_state()

    def unpause(self) -> None:
        """Unpause the real time graph. Flush decimated background data buffer to the QChart and update periodically"""
        if not self._state.paused:
            return

        for series in self._all_series():
            series.flush_decimated()
        self._last_decimated_flush_paint_in_progress = True
        self.enable_repaint_rate_measurement()
        self._maybe_enable_opengl_drawing(True)
        self._state.paused = False
        self._apply_internal_state()

    def update_emphasize_state(self) -> None:
        """Read the items in the SignalTree object (right menu with axis) and update the size/boldness of the graph series
        based on wether they are selected or not"""
        emphasized_yaxes_id: Set[int] = set()

        def series_callback(series: QLineSeries, selected: bool) -> None:
            series2 = cast(RealTimeScrutinyLineSeries, series)
            if selected:
                series2.emphasize()
                yaxis = self._get_series_yaxis(series2)
                emphasized_yaxes_id.add(id(yaxis))
            else:
                series2.deemphasize()

        self._signal_tree.apply_on_series(series_callback)

        for axis in self._yaxes:
            if id(axis) in emphasized_yaxes_id:
                axis.emphasize()
            else:
                axis.deemphasize()

    def auto_scale_xaxis(self) -> None:
        """Sets the scale of the X-Axis based on the save min/max"""
        xaxis = self._get_x_axis()
        max_x = xaxis.maxval()
        min_x = xaxis.minval()
        if max_x is not None and min_x is not None:
            if max_x > min_x + self._graph_max_width:
                min_x = max_x - self._graph_max_width
            if max_x == min_x:
                xaxis.setRange(min_x, max_x + 1)
            else:
                xaxis.setRange(min_x, max_x)

    # endregion Control

    # region Internal

    def _update_xval(self, data: XValuesData) -> None:
        self._x1val_label.setText(tr("Time [s] (x1) : {val}").format(val="%g" % data.x1val))
        self._x1val_label.setVisible(data.x1enabled)

        self._x2val_label.setText(tr("Time [s] (x2) : {val}").format(val="%g" % data.x2val))
        self._x2val_label.setVisible(data.x2enabled)

        delta = abs(data.x1val - data.x2val)
        self._xdiffval_label.setText(tr("Δx : {val}").format(val="%g" % delta))
        self._xdiffval_label.setVisible(data.x1enabled and data.x2enabled)

    def _get_x_axis(self) -> ScrutinyValueAxisWithMinMax:
        haxes = self._chartview.chart().axes(Qt.Orientation.Horizontal)
        assert len(haxes) == 1
        return cast(ScrutinyValueAxisWithMinMax, haxes[0])

    def _latch_all_axis_range(self) -> None:
        self._get_x_axis().latch_range()
        for yaxis in self._yaxes:
            yaxis.latch_range()

    def _reload_all_latched_ranges(self) -> None:
        self._get_x_axis().reload_latched_range()
        for yaxis in self._yaxes:
            yaxis.reload_latched_range()

    def _configure_and_start_csv_logger(self) -> None:
        """Start the CSV logger. Will accept incoming value update afterward. Expect that the CSV logger object is created beforehand"""
        self.logger.debug("Trying to start the CSV logger")
        assert self._csv_logger is not None
        columns: List[CSVLogger.ColumnDescriptor] = []

        # Reverse lookup of the server id / item map.
        # We do that just so the columns in the CSV file is in the same order as the right menu
        # Right-click -> Save to CSV also follow the same ordering. We want the 2 CSV files to be identical
        def get_registry_id_from_series(arg: RealTimeScrutinyLineSeries) -> int:
            for registry_id, series in self._registryid2series.items():
                if series is arg:
                    return registry_id
            raise KeyError(f"Could not find the server ID for series: {arg.name()}")

        # Creates the list of columns following the same order as the export_to_csv feature
        signals = self._signal_tree.get_signals()
        for axis in signals:
            for signal_item in axis.signal_items:
                series = cast(RealTimeScrutinyLineSeries, signal_item.series())
                columns.append(CSVLogger.ColumnDescriptor(
                    signal_id=str(get_registry_id_from_series(series)),
                    name=signal_item.text(),
                    fullpath=signal_item.fqn
                ))

        columns.sort(key=lambda x: x.name)
        self._csv_logger.define_columns(columns)
        self._csv_logger.set_file_headers(make_csv_headers(device=self._graph_device_info, sfd=self._graph_sfd))
        self._csv_logger.start()

    def _registry_changed_slot(self, node_types: List[RegistryNodeType]) -> None:
        """Called when the server manager has finished making a change to the registry"""
        self._signal_tree.update_all_availabilities()
        if self._state.acquiring and self._signal_tree.has_unavailable_signals():
            # If a we loose a signal while acquiring, stop everything.
            self.stop_acquisition()

    def _flush_decimated_to_dirty_series(self) -> None:
        """Flush the decimated data buffer of all series marked as dirty. They're dirty when new data is available in
        the decimator decimated buffer (not the input buffer)"""
        for series in self._all_series():
            if series.is_dirty():
                series.flush_decimated()
                self._last_decimated_flush_paint_in_progress = True

    def _get_series_yaxis(self, series: RealTimeScrutinyLineSeries) -> ScrutinyValueAxisWithMinMax:
        """Return the Y-Axis tied to a series"""
        return cast(ScrutinyValueAxisWithMinMax, self._chartview.chart().axisY(series))

    def _all_series(self) -> Generator[RealTimeScrutinyLineSeries, None, None]:
        """Return the list of all series in the graph"""
        yield from self._registryid2series.values()

    def _maybe_enable_opengl_drawing(self, val: bool) -> None:
        """Enable OpenGL drawing for real time graph, only if the app is running with OpenGL enabled"""
        if self._state.use_opengl:
            for series in self._all_series():
                series.setUseOpenGL(val)
            # Forces redraw.
            self._chartview.setDisabled(True)
            self._chartview.setDisabled(False)

    def _change_x_resolution(self, resolution: float) -> None:
        """Change the decimator resolution of all series, directly affecting the decimation factor."""
        self._x_resolution = resolution
        for series in self._all_series():
            series.set_x_resolution(resolution)
        if self._state.require_flush_on_resolution_change():
            self._flush_decimated_to_dirty_series()
        self.update_stats()

    def enable_repaint_rate_measurement(self) -> None:
        self._stats.repaint_rate.enable()

    def disable_repaint_rate_measurement(self) -> None:
        self._stats.repaint_rate.disable()

    def update_stats(self) -> None:
        """Update the stats displayed at the top left region of the graph
        :param use_decimated: When ``True``, the decimated buffer is used. When ``False``
            the full dataset is used, giving an effective decimation ratio of 1x and no points hidden.
        """
        self._stats.repaint_rate.update()
        self._stats.opengl = self._state.use_opengl
        self._stats.decimation_factor = 0
        self._stats.visible_points = 0
        self._stats.total_points = 0
        all_series = list(self._all_series())
        if self._state.should_use_decimated_data():
            # The decimator is active, we want to show stats about the decimated dataset to the user
            nb_series = len(all_series)
            if nb_series > 0:
                per_series_weight = 1 / nb_series
                for series in all_series:
                    self._stats.decimation_factor += series.decimation_factor() * per_series_weight
                    self._stats.visible_points += series.count_decimated_points()
                    self._stats.total_points += series.count_all_points()
        else:
            # The decimator is not active (graph paused or stopped). We're showing the full dataset
            self._stats.decimation_factor = 1               # No points hidden
            total_points = 0
            for series in all_series:
                total_points += series.count_all_points()  # No points hidden
            self._stats.visible_points = total_points       # No points hidden
            self._stats.total_points = total_points         # No points hidden

        if self._state.should_display_overlay():
            self._stats.update_overlay()

    def _clear_stats_and_hide(self) -> None:
        """Make the stats overlay go away and reset all the numbers to their default value"""
        self._stats.clear()
        self._stats.hide_overlay()

    def show_stats(self) -> None:
        """Display the stats overlay"""
        self._stats.show_overlay()

    def _apply_internal_state(self) -> None:
        """Update all the widgets based on our internal state variables"""
        if self._state.acquiring:
            self._btn_start_stop.setText(tr("Stop"))
        else:
            self._btn_start_stop.setText(tr("Start"))

        if self._state.paused:
            self._btn_pause.setText(tr("Unpause"))
        else:
            self._btn_pause.setText(tr("Pause"))

        self._btn_start_stop.setEnabled(self._state.enable_startstop_button())
        self._btn_pause.setEnabled(self._state.enable_pause_button())
        self._btn_clear.setEnabled(self._state.enable_clear_button())
        self._chartview.allow_zoom(self._state.allow_zoom())
        self._chartview.allow_drag(self._state.allow_drag())
        self._csv_log_menu.setEnabled(self._state.enable_csv_logging_menu())
        self.update_stats()

        if self._state.must_lock_signal_tree():
            self._signal_tree.lock()
        else:
            self._signal_tree.unlock()

        if self._state.must_display_toolbar():
            self._chart_toolbar.show()
        else:
            self._chart_toolbar.hide()

    def _watcher_id(self) -> str:
        return self.instance_name

    def _report_error(self, msg: str) -> None:
        self._feedback_label.set_error(msg)

    def _report_info(self, msg: str) -> None:
        self._feedback_label.set_info(msg)

    def _clear_feedback(self) -> None:
        self._feedback_label.clear()

    def _val_update_callback(self, watcher_id: Union[str, int], value_updates: List[RegistryValueUpdate]) -> None:
        """Invoked when we have new data available"""
        if not self._state.has_content:  # We don't check for acquiring just in case an extra value was in transit when we stop.
            self.logger.error("Received value updates when no graph was ready")
            return

        if self._first_val_dt is None:
            self._first_val_dt = value_updates[0].sdk_update.update_timestamp   # precise to the microsecond. Coming from the server

        tstart = self._first_val_dt

        def get_x(val: RegistryValueUpdate) -> float:    # A getter to get the relative timestamp
            return (val.sdk_update.update_timestamp - tstart).total_seconds()

        if self._csv_logger is not None:
            try:
                updates = [x.sdk_update for x in value_updates]
                signal_ids = [str(x.registry_id) for x in value_updates]
                self._csv_logger.write(updates, signal_ids)
            except Exception as e:
                tools.log_exception(self.logger, e, "CSV logger failed to write")
                self._report_error(tr("Error while logging CSV. \n {error}").format(error=e))
                self._csv_logger.stop()
                self._csv_logger = None

        try:
            for value_update in value_updates:
                if value_update.sdk_update.value is None:
                    continue
                xval = get_x(value_update)
                yval = float(value_update.sdk_update.value)

                series = self._registryid2series[value_update.registry_id]
                yaxis = self._get_series_yaxis(series)
                series.add_point(QPointF(xval, yval))
                self._get_x_axis().update_minmax(xval)
                yaxis.update_minmax(yval)   # Can only grow
                if self._state.autoscale_enabled():
                    yaxis.autoset_range(margin_ratio=self.Y_AXIS_MARGIN)

            if self._state.autoscale_enabled():
                self.auto_scale_xaxis()

            if not self._state.paused and not self._last_decimated_flush_paint_in_progress:
                self._flush_decimated_to_dirty_series()

        except KeyError as e:
            tools.log_exception(self.logger, e, "Received a value update from a watchable that maps to no valid series in the chart")
            self.stop_acquisition()
        except Exception as e:
            tools.log_exception(self.logger, e, f"Error when receiving data for the chart")
            self.stop_acquisition()

    def _unwatch_callback(self, watcher_id: Union[str, int], server_path: str, registry_id: int) -> None:
        # Should we do something? User feedback if the watchable is not available anymore maybe?
        pass

    def _start_periodic_graph_maintenance(self) -> None:
        self._y_minmax_recompute_index = 0
        self._graph_maintenance_timer.start()

    def _stop_periodic_graph_maintenance(self) -> None:
        self._graph_maintenance_timer.stop()

    def _round_robin_recompute_single_series_min_max(self, full: bool) -> None:
        """Compute a series min/max values.
        if full=``False``, does only 1 series per call to reduce the load on the CPU. Does all if full=``True``"""
        sorted_ids = sorted(list(self._registryid2series.keys()))
        all_series = [self._registryid2series[server_id] for server_id in sorted_ids]

        if full:
            self._y_minmax_recompute_index = 0
        nb_loop = len(all_series) if full else 1

        for i in range(nb_loop):
            if self._y_minmax_recompute_index < len(all_series):
                series = all_series[self._y_minmax_recompute_index]
                series.recompute_minmax()

            self._y_minmax_recompute_index += 1
            if self._y_minmax_recompute_index >= len(all_series):
                self._y_minmax_recompute_index = 0

    def _update_yaxes_minmax_based_on_series_minmax(self) -> None:
        """Recompute the min/max values of an axis using the minmax values of each series.
        series.recompute_minmax() must be called prior to this method"""
        allseries = list(self._all_series())
        for yaxis in self._yaxes:
            yaxis.clear_minmax()
            for series in allseries:
                if id(yaxis) in [id(axis) for axis in series.attachedAxes()]:
                    minv, maxv = series.y_min(), series.y_max()
                    if minv is not None:
                        yaxis.update_minmax(minv)
                    if maxv is not None:
                        yaxis.update_minmax(maxv)

    def _compute_new_decimator_resolution(self) -> None:
        """Compute a decimator resolution to have ~1pt per pixel. Maybe a little more to spare the CPU."""
        w = self._chartview.chart().size().width()
        xaxis = self._get_x_axis()
        xspan = xaxis.max() - xaxis.min()
        sec_per_pixel = xspan / w
        resolution = 2 * sec_per_pixel        # When full, the decimator produces 2 points per time slice. (min/max
        resolution = 1.5 * resolution         # Heuristic to reduce the CPU load. Result is visually acceptable
        resolution = round(resolution, 2)   # Avoid constantly recomputing the decimated data
        self._change_x_resolution(resolution)

    def _recompute_xaxis_minmax_and_delete_old_data(self) -> None:
        """Delete old data, then recompute the X-Axis min/max values without touching the effective chart range"""
        # X axis maintenance (span shrink)
        new_max_f = -math.inf

        for series in self._all_series():
            last_x = series.get_last_x()
            if last_x is None:
                continue    # Means series is empty.
            new_max_f = max(new_max_f, last_x)

        if not math.isfinite(new_max_f):
            return

        new_min_x = math.inf
        lower_x_bound_for_deletion = new_max_f - self._graph_max_width  # wanted lower bound
        for series in self._all_series():
            series.delete_up_to_x_without_flushing(lower_x_bound_for_deletion)   # Does not affect the chart. Just the internal buffer
            first_x = series.get_first_x()

            if first_x is not None:
                new_min_x = min(new_min_x, first_x)  # Reduce the axis lower bound to the series lower bound

        if math.isfinite(new_min_x):
            xaxis = self._get_x_axis()
            xaxis.set_minval(new_min_x)
            xaxis.set_maxval(new_max_f)

    # endregion Internal

    # region SLOTS
    def _chartview_key_pressed_slot(self, event: QKeyEvent) -> None:
        """Chartview Event forwarded through a signal"""
        if event.key() == Qt.Key.Key_Escape:
            self._signal_tree.clearSelection()

    def _chartview_zoombox_selected_slot(self, zoombox: QRectF) -> None:
        """When the chartview emit a zoombox_selected signal. Coming from either a wheel event or a selection of zoom with a rubberband"""
        if not self._state.allow_zoom():
            return
        self._chartview.chart().hide_mouse_callout()

        # When we are paused, we want the zoom to stay within the range of that was latched when pause was called.
        # When not pause, saturate to min/max values
        saturate_to_latched_range = True if self._state.paused else False
        self._get_x_axis().apply_zoombox_x(zoombox, saturate_to_latched_range=saturate_to_latched_range)
        selected_axis_items = self._signal_tree.get_selected_axes(include_if_signal_is_selected=True)
        selected_axis_ids = [id(item.axis()) for item in selected_axis_items]
        for yaxis in self._yaxes:
            if id(yaxis) in selected_axis_ids or len(selected_axis_ids) == 0:
                # Y-axis is not bound by the value. we leave the freedom to the user to unzoom like crazy
                # We rely on the capacity to reset the zoom to come back to something reasonable if the user gets lost
                yaxis.apply_zoombox_y(zoombox)
        self._chartview.update()

    def _reset_zoom_slot(self) -> None:
        """Right-click -> Reset zoom"""
        self._chartview.chart().hide_mouse_callout()
        if self._state.paused:
            # Latched when paused. guaranteed to be unzoomed because zoom is not allowed when not
            self._reload_all_latched_ranges()
        else:
            self._get_x_axis().autoset_range()
            for yaxis in self._yaxes:
                yaxis.autoset_range(margin_ratio=self.Y_AXIS_MARGIN)
        self._chartview.update()

    def _paint_finished_slot(self) -> None:
        """Used to throttle the update rate if the CPU can't follow. Prevent any chart update while repaint is in progress"""
        self._stats.repaint_rate.add_data(1)

        def set_paint_not_in_progress() -> None:
            self._last_decimated_flush_paint_in_progress = False
            if not self._state.paused:
                self._flush_decimated_to_dirty_series()

        invoke_later(set_paint_not_in_progress)

    def _btn_clear_slot(self) -> None:
        """Slot when "clear" is clicked"""
        self.clear_graph()
        self._clear_feedback()
        self._apply_internal_state()

    def _btn_pause_slot(self) -> None:
        """Slot when "pause" is clicked"""
        if self._state.paused:
            self.unpause()
        else:
            self.pause()

    def _btn_start_stop_slot(self) -> None:
        """Slot when "start/stop" is clicked"""
        if self._state.acquiring:
            self.stop_acquisition()
        else:
            self.start_acquisition()

    def _selection_changed_slot(self) -> None:
        """When the user selected/deselected a signal in the right menu"""
        self.update_emphasize_state()

    def _series_clicked_slot(self, signal_item: ChartSeriesWatchableStandardItem, point: QPointF) -> None:
        """When the user clicked a line on the graph. We make it bold and select the matching item in the right menu"""
        self._signal_tree.select_item(signal_item)

    def _graph_maintenance_timer_slot(self) -> None:
        """Periodic callback meant to prune the graph and recompute the range of the axis.
        Done periodically to reduce the strain on the CPU"""
        if not self._state.acquiring:
            return

        self._compute_new_decimator_resolution()
        self._recompute_xaxis_minmax_and_delete_old_data()

        all_series = list(self._all_series())
        nb_series = len(all_series)
        nb_loop = nb_series // 6 + 1    # If there is lot of series, we update more at the time. Axes will reduce their range in max 6 second because of this
        for i in range(nb_loop):
            self._round_robin_recompute_single_series_min_max(full=False)  # Update a single series at a time to reduce the load on the CPU
            self._update_yaxes_minmax_based_on_series_minmax()  # Recompute min/max. Only way to shrink the scale reliably.
        self.update_stats()    # Recompute the stats and display

        if self._csv_logger is not None:
            filepath = self._csv_logger.get_actual_filename()
            if filepath is not None:
                self._report_info(tr("Writing: {filename}").format(filename=filepath.name))

    def _series_hovered_slot(self, signal_item: ChartSeriesWatchableStandardItem, point: QPointF, state: bool) -> None:
        """Called by QtChart when the mouse is over a point of a series. state=``True`` when the mouse enter the point. ``False`` when it leaves"""
        self._chartview.chart().update_mouse_callout_state(
            series=cast(ScrutinyLineSeries, signal_item.series()),
            visible=state and self._state.allow_display_callout(),
            val_point=point,
            signal_name=signal_item.text()
        )

    def _spinbox_graph_max_width_changed_slot(self, val: int) -> None:
        """When the user changed the max width spinbox"""
        if val == 0:
            scrutiny_get_theme().set_error_state(self._spinbox_graph_max_width)
            return
        scrutiny_get_theme().set_default_state(self._spinbox_graph_max_width)

        self._graph_max_width = val
        if self._state.autoscale_enabled():
            self.auto_scale_xaxis()

        # QT Selects the textbox when the value is changed. We add a clear action at the end of the event loop
        def deselect_spinbox() -> None:
            child = cast(Optional[QLineEdit], self._spinbox_graph_max_width.findChild(QLineEdit))
            if child is not None:
                child.deselect()
                child.clearFocus()
        invoke_later(deselect_spinbox)

    def _chart_context_menu_slot(self, chartview_event: QContextMenuEvent) -> None:
        """Slot called when the user right click the chartview. Create a context menu and display it.
        This event is forwarded by the chartview through a signal."""
        context_menu = ScrutinyQMenu()

        context_menu.addSection(tr("Zoom"))

        # Reset zoom
        reset_zoom_action = context_menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.Zoom100), tr("Reset zoom"))
        reset_zoom_action.triggered.connect(self._reset_zoom_slot)
        reset_zoom_action.setEnabled(self._state.enable_reset_zoom_button())

        context_menu.addSection(tr("Visibility"))
        # Chart stats overlay
        if self._stats.is_overlay_allowed():
            show_hide_stats = context_menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.EyeBar), tr("Hide stats"))
            show_hide_stats.triggered.connect(self._stats.disallow_overlay)
        else:
            show_hide_stats = context_menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.Eye), tr("Show stats"))
            show_hide_stats.triggered.connect(self._stats.allow_overlay)

        show_hide_stats.setEnabled(self._state.enable_showhide_stats_button())

        # Chart toolbar
        if self._chart_toolbar.isVisible():
            def hide_chart_toolbar() -> None:
                self._state.hide_chart_toolbar()
                self._apply_internal_state()
            show_hide_toolbar = context_menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.EyeBar), tr("Hide toolbar"))
            show_hide_toolbar.triggered.connect(hide_chart_toolbar)
        else:
            def allow_chart_toolbar() -> None:
                self._state.allow_chart_toolbar()
                self._apply_internal_state()
            show_hide_toolbar = context_menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.Eye), tr("Show toolbar"))
            show_hide_toolbar.triggered.connect(allow_chart_toolbar)
        show_hide_toolbar.setEnabled(self._state.can_display_toolbar())

        context_menu.addSection(tr("Export"))
        # Save image
        save_img_action = context_menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.Image), tr("Save as image"))
        save_img_action.triggered.connect(self._save_image_slot)
        save_img_action.setEnabled(self._state.allow_save_image())

        # Save CSV
        save_csv_action = context_menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.CSV), tr("Save as CSV"))
        save_csv_action.triggered.connect(self._save_csv_slot)
        save_csv_action.setEnabled(self._state.allow_save_csv())

        context_menu.addSection(tr("Content"))
        chart_mixins.add_grid_config_action(self._chartview.chart(), menu=context_menu)

        def range_edit_slot() -> None:
            dialog = ChartRangeEditDialog(self._get_x_axis(), self._yaxes)
            dialog.exec()   # Exec because dialog ahs no parent. Will get destroyed when going out of scope
        edit_range_action = context_menu.addAction(scrutiny_get_theme().load_tiny_icon(assets.Icons.YRange), tr("Axes range"))
        edit_range_action.triggered.connect(range_edit_slot)
        edit_range_action.setEnabled(self._state.enable_edit_range_menu())

        context_menu.exec_and_disconnect_triggered(self._chartview.mapToGlobal(chartview_event.pos()))

    def _save_image_slot(self) -> None:
        """When the user right-click the graph then click "Save as image" """
        if not self._state.allow_save_image():
            return

        filepath: Optional[Path] = None
        overlay_allowed = self._stats.is_overlay_allowed()
        toolbar_wanted = self._state.chart_toolbar_wanted

        try:
            # Hide toolbar and stats overlay, take the snapshot and put them back if needed
            self._stats.disallow_overlay()
            self._state.chart_toolbar_wanted = False
            self._apply_internal_state()
            self._chartview.update()

            pix = self._chartview.grab()

            if overlay_allowed:
                self._stats.allow_overlay()
            self._state.chart_toolbar_wanted = toolbar_wanted
            self._apply_internal_state()
            self._chartview.update()

            filepath = prompt.get_save_filepath_from_last_save_dir(".png")
            if filepath is None:
                return
            pix.save(str(filepath), 'png', 100)
        except Exception as e:
            logfilepath = "<noname>" if filepath is None else str(filepath)
            tools.log_exception(self.logger, e, f"Error while saving graph into {logfilepath}")
            prompt.exception_msgbox(e, tr("Failed to save"), tr("Failed to save the graph to {path}").format(path=logfilepath))

    def _save_csv_slot(self) -> None:
        """When the user right-click the graph then click "Save as CSV" """
        if not self._state.allow_save_csv():
            return

        filepath = prompt.get_save_filepath_from_last_save_dir(".csv")
        if filepath is None:
            return

        def finished_callback(exception: Optional[Exception]) -> None:
            # This runs in a different thread
            if exception is not None:
                tools.log_exception(self.logger, exception, f"Error while saving graph into {filepath}")
                invoke_in_qt_thread(lambda: prompt.exception_msgbox(exception, tr("Failed to save"), tr("Failed to save the graph to {path}").format(path=filepath)))

        # Todo : Add visual "saving..." feedback ?
        export_chart_csv_threaded(
            datetime_zero_sec=self._first_val_dt,
            filename=filepath,
            signals=self._signal_tree.get_signals(),
            finished_callback=finished_callback,
            device=self._graph_device_info,
            sfd=self._graph_sfd
        )

    # endregion
