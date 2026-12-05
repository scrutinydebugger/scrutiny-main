#    varlist_component.py
#        A component that shows the content of the watchable registry, a copy of what's available
#        on the server
#
#   - License : MIT - See LICENSE file
#   - Project : Scrutiny Debugger (github.com/scrutinydebugger/scrutiny-main)
#
#    Copyright (c) 2024 Scrutiny Debugger

__all__ = [
    'VarlistComponentTreeWidget',
    'VarListComponent'
]

import enum

from PySide6.QtWidgets import QVBoxLayout, QWidget, QTabWidget
from PySide6.QtGui import QContextMenuEvent, QStandardItemModel, QIcon
from PySide6.QtCore import QModelIndex, Qt, QItemSelectionModel
from scrutiny import sdk
from scrutiny.gui import assets
from scrutiny.gui.themes import scrutiny_get_theme
from scrutiny.gui.core.watchable_registry.fqn import FQN
from scrutiny.gui.core.watchable_registry.common import RegistryNodeType
from scrutiny.gui.widgets.watchable_tree import WatchableStandardItem
from scrutiny.gui.widgets.scrutiny_qmenu import ScrutinyQMenu
from scrutiny.gui.widgets import mixins as gui_mixins
from scrutiny.gui.components.globals.base_global_component import ScrutinyGUIBaseGlobalComponent
from scrutiny.gui.components.globals.varlist.varlist_tree_model import VarListComponentTreeModel
from scrutiny.gui.components.globals.varlist.varlist_search import SearchResultWidget, SearchControlWidget
from scrutiny.gui.widgets.watchable_tree import (
    BaseWatchableRegistryTreeStandardItem,
    WatchableTreeWidget
)
from scrutiny.gui.lang.translator import tr

from scrutiny.tools.typing import *


class VarlistComponentTreeWidget(WatchableTreeWidget):
    def __init__(self, model: VarListComponentTreeModel, parent: Optional[QWidget] = None) -> None:
        super().__init__(model, parent=parent)
        self.set_header_labels(['', tr('Type'), tr('Enum')])
        self.setDragDropMode(self.DragDropMode.DragOnly)
        self.setDragEnabled(True)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)

    def model(self) -> VarListComponentTreeModel:
        return cast(VarListComponentTreeModel, super().model())

    def contextMenuEvent(self, e: QContextMenuEvent) -> None:
        context_menu = ScrutinyQMenu()
        selected_indexes = self.selectedIndexes()
        nesting_col = self.model().nesting_col()

        selected_items: List[WatchableStandardItem] = []
        for index in selected_indexes:
            if index.column() == nesting_col:
                item = self.model().itemFromIndex(index)
                if isinstance(item, WatchableStandardItem):
                    selected_items.append(item)

        def get_selected_paths() -> Generator[str, None, None]:
            for item in selected_items:
                yield FQN.parse(item.fqn).path

        copy_path_clipboard_action = gui_mixins.qmenu_add_copy_path_action(context_menu, get_selected_paths())
        copy_path_clipboard_action.setEnabled(len(selected_items) > 0)

        self.display_context_menu_and_disconnect_triggered(context_menu, e.pos())


class VarListComponent(ScrutinyGUIBaseGlobalComponent):
    class DisplayMode(enum.Enum):
        Content = enum.auto()
        Search = enum.auto()

    instance_name: str

    _NAME = "Variable List"
    _TYPE_ID = "varlist"

    _tree: VarlistComponentTreeWidget
    _tree_model: VarListComponentTreeModel
    _search_result_widget: SearchResultWidget
    _search_controls: SearchControlWidget

    _var_folder: BaseWatchableRegistryTreeStandardItem
    _alias_folder: BaseWatchableRegistryTreeStandardItem
    _rpv_folder: BaseWatchableRegistryTreeStandardItem
    _index_change_counters: Dict[sdk.WatchableType, int]

    _browse_tab_index: int
    _search_tab_index: int
    _content_tabs: QTabWidget
    _display_mode: DisplayMode

    @classmethod
    def get_icon(cls) -> QIcon:
        return scrutiny_get_theme().load_medium_icon(assets.Icons.VarList)

    def setup(self) -> None:
        layout = QVBoxLayout(self)

        self._tree_model = VarListComponentTreeModel(watchable_registry=self.app.watchable_registry)
        self._tree = VarlistComponentTreeWidget(self._tree_model)
        self._search_controls = SearchControlWidget()
        self._search_result_widget = SearchResultWidget(self, self.app.watchable_registry, search_batch_size=100)
        self._display_mode = self.DisplayMode.Content

        self._search_controls.signals.search_string_updated.connect(self._search_string_updated_slot)
        self._search_controls.signals.search_string_cleared.connect(self._search_string_cleared_slot)

        var_row = self._tree_model.make_folder_row(tr("Var"), FQN.make(RegistryNodeType.Variable, '/'), editable=False)
        alias_row = self._tree_model.make_folder_row(tr("Alias"), FQN.make(RegistryNodeType.Alias, '/'), editable=False)
        rpv_row = self._tree_model.make_folder_row(tr("RPV"), FQN.make(RegistryNodeType.RuntimePublishedValue, '/'), editable=False)

        self._tree.model().appendRow(var_row)
        self._tree.model().appendRow(alias_row)
        self._tree.model().appendRow(rpv_row)

        self._var_folder = cast(BaseWatchableRegistryTreeStandardItem, var_row[0])
        self._alias_folder = cast(BaseWatchableRegistryTreeStandardItem, alias_row[0])
        self._rpv_folder = cast(BaseWatchableRegistryTreeStandardItem, rpv_row[0])

        self._content_tabs = QTabWidget()
        self._browse_tab_index = self._content_tabs.addTab(self._tree, tr("Browse"))
        self._search_tab_index = self._content_tabs.addTab(self._search_result_widget, tr("Search"))

        layout.addWidget(self._search_controls)
        layout.addWidget(self._content_tabs)
        self._content_tabs.setCurrentIndex(self._browse_tab_index)
        self._content_tabs.setTabEnabled(self._search_tab_index, False)

        self.reload_model(sdk.WatchableType.all())   # We can iterate enums
        self._index_change_counters = self.app.watchable_registry.get_server_change_counters()

        self.app.watchable_registry.signals.content_changed.connect(self.registry_changed_slot)
        self._tree.expanded.connect(self.node_expanded_slot)
        self._search_result_widget.signals.reveal_in_varlist.connect(self.reveal_fqn)

    def set_display_mode(self, display_mode: DisplayMode) -> None:
        self._display_mode = display_mode
        self._update_display()

    def _update_display(self) -> None:
        if self._display_mode == self.DisplayMode.Content:
            self._content_tabs.setCurrentIndex(self._browse_tab_index)
        elif self._display_mode == self.DisplayMode.Search:
            self._content_tabs.setCurrentIndex(self._search_tab_index)
        else:
            raise NotImplementedError("Unknown display mode")

    def _search_string_updated_slot(self, txt: str) -> None:
        self._search_result_widget.start_search(txt)
        self._content_tabs.setTabEnabled(self._search_tab_index, True)
        self.set_display_mode(self.DisplayMode.Search)

    def _search_string_cleared_slot(self) -> None:
        self._search_result_widget.stop_search()
        self._content_tabs.setTabEnabled(self._search_tab_index, False)
        self.set_display_mode(self.DisplayMode.Content)

    def node_expanded_slot(self, index: QModelIndex) -> None:
        # Lazy loading implementation
        item = cast(BaseWatchableRegistryTreeStandardItem, cast(QStandardItemModel, index.model()).itemFromIndex(index))
        for row in range(item.rowCount()):
            child = cast(BaseWatchableRegistryTreeStandardItem, item.child(row, 0))
            self._tree_model.load_node_if_needed(child)

        self._tree.expand_first_column_to_content()

    def registry_changed_slot(self, node_types:List[RegistryNodeType]) -> None:
        """Called when the server manager finishes downloading the server watchable list and update the registry"""
        index_change_counters = self.app.watchable_registry.get_server_change_counters()
        # Identify all the types that changed since the last model update
        types_to_reload: List[sdk.WatchableType] = []
        for watchable_type, count in index_change_counters.items():
            if count != self._index_change_counters[watchable_type]:
                types_to_reload.append(watchable_type)
        self.reload_model(types_to_reload)
        self._index_change_counters = index_change_counters

        # Restart a search if one was active
        if self._search_result_widget.searching() or self._search_result_widget.finished():
            self._search_result_widget.start_search(self._search_controls.get_search_string())

    def reload_model(self, node_types: List[sdk.WatchableType]) -> None:
        """Fully reload to model

        :param node_types: The list of watchable types to reload
        """

        # reload first level with max_level=0 as we do lazy loading
        # Collapse root node to avoid lazy loading glitch that require to collapse/reexpand to load new data
        if sdk.WatchableType.RuntimePublishedValue in node_types:
            self._rpv_folder.removeRows(0, self._rpv_folder.rowCount())
            self._tree.collapse(self._rpv_folder.index())
            self._tree_model.lazy_load(self._rpv_folder, sdk.WatchableType.RuntimePublishedValue, '/')

        if sdk.WatchableType.Alias in node_types:
            self._alias_folder.removeRows(0, self._alias_folder.rowCount())
            self._tree.collapse(self._alias_folder.index())
            self._tree_model.lazy_load(self._alias_folder, sdk.WatchableType.Alias, '/')

        if sdk.WatchableType.Variable in node_types:
            self._var_folder.removeRows(0, self._var_folder.rowCount())
            self._tree.collapse(self._var_folder.index())
            self._tree_model.lazy_load(self._var_folder, sdk.WatchableType.Variable, '/')

    def reveal_fqn(self, fqn: str) -> None:
        """Put the focus on an element of the tree referred to by its FQN """
        item = self._tree_model.find_item_by_fqn(fqn)
        if item is None:
            return
        self._tree.collapseAll()
        parent = item.parent()
        while parent is not None:
            self._tree.expand(parent.index())
            parent = parent.parent()
        self._tree.selectionModel().setCurrentIndex(item.index(), QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self.set_display_mode(self.DisplayMode.Content)

    def teardown(self) -> None:
        pass

    def get_state(self) -> Dict[Any, Any]:
        return {}

    def load_state(self, state: Dict[Any, Any]) -> bool:
        return True
