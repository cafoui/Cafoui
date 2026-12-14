"""Table attributaire : panneau en bas de la carte, un onglet par couche.

Briques QGIS réutilisées (aucun modèle Qt écrit à la main) :
- ``QgsVectorLayerCache`` garde en mémoire un nombre limité d'entités : une
  couche de 100 000 entités s'ouvre vite, même sur un PC modeste ;
- ``QgsAttributeTableModel`` présente les attributs sous forme de table ;
- ``QgsAttributeTableFilterModel`` trie et filtre, et suit la sélection ;
- ``QgsAttributeTableView`` affiche la table. Sa sélection est celle de la
  couche : sélectionner une ligne surligne l'entité sur la carte, et l'inverse.
"""

from qgis.core import Qgis, QgsProject, QgsVectorLayer, QgsVectorLayerCache
from qgis.gui import QgsAttributeTableFilterModel, QgsAttributeTableModel, QgsAttributeTableView
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QApplication,
    QComboBox,
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

try:  # Qt 6
    from qgis.PyQt.QtGui import QAction
except ImportError:  # Qt 5
    from qgis.PyQt.QtWidgets import QAction

from cafoui.core.attributes import (
    OPERATORS,
    OPERATORS_WITHOUT_VALUE,
    FieldEditError,
    build_filter,
    matching_feature_ids,
    operator_label,
    undo_last,
)
from cafoui.ui.icons import icon

# Nombre d'entités gardées en mémoire par table.
CACHE_SIZE = 10000

SHOW_ALL, SHOW_SELECTED, SHOW_FILTERED = "all", "selected", "filtered"


class AttributeTableWidget(QWidget):
    """Table d'une couche, avec barre d'outils, filtre et compteur."""

    def __init__(self, layer: QgsVectorLayer, canvas, controller, parent=None):
        super().__init__(parent)
        self.layer = layer
        self.canvas = canvas
        self.controller = controller

        # --- Modèle et vue ---------------------------------------------
        self.cache = QgsVectorLayerCache(layer, CACHE_SIZE, self)
        self.cache.setCacheGeometry(False)  # la table n'a pas besoin des géométries
        self.model = QgsAttributeTableModel(self.cache, self)
        self.model.loadLayer()
        self.filter_model = QgsAttributeTableFilterModel(canvas, self.model, self)
        self.view = QgsAttributeTableView(self)
        self.view.setModel(self.filter_model)
        self.view.setSortingEnabled(True)  # tri par clic sur l'en-tête

        self._build_toolbar()
        self._build_filter_bar()
        self.counter_label = QLabel(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(2)
        layout.addWidget(self.toolbar)
        layout.addLayout(self.filter_bar)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.counter_label)

        layer.selectionChanged.connect(self.update_counter)
        layer.featureAdded.connect(self.update_counter)
        layer.featuresDeleted.connect(self.update_counter)
        layer.editingStarted.connect(self.update_actions)
        layer.editingStopped.connect(self.update_actions)
        layer.attributeAdded.connect(self._on_fields_changed)
        layer.attributeDeleted.connect(self._on_fields_changed)
        layer.updatedFields.connect(self._on_fields_changed)
        self.filter_model.modelReset.connect(self.update_counter)
        self.filter_model.layoutChanged.connect(self.update_counter)
        controller.state_changed.connect(self.update_actions)
        self.update_actions()
        self.update_counter()

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------
    def _action(self, text, icon_name, slot, tooltip=None, checkable=False) -> QAction:
        action = QAction(icon(icon_name) if icon_name else icon("toolbox"),
                         text, self)
        action.setToolTip(tooltip or text)
        action.setCheckable(checkable)
        action.triggered.connect(slot)
        self.toolbar.addAction(action)
        return action

    def _build_toolbar(self) -> None:
        self.toolbar = QToolBar(self)
        self.toolbar.setIconSize(self.toolbar.iconSize() * 0.8)
        layer, ctrl = self.layer, self.controller

        self.action_edit = self._action(
            self.tr("Modifier"), "edit_toggle",
            lambda: ctrl.toggle_editing(layer), self.tr("Ouvrir ou fermer la session de modification"),
            checkable=True)
        self.action_save = self._action(
            self.tr("Enregistrer"), "edit_save", lambda: ctrl.save(layer),
            self.tr("Écrire les modifications dans le fichier (Ctrl+S)"))
        self.action_discard = self._action(
            self.tr("Abandonner"), "edit_cancel", lambda: ctrl.discard(layer),
            self.tr("Abandonner les modifications non enregistrées"))
        self.action_undo = self._action(
            self.tr("Défaire"), "undo", self.undo,
            self.tr("Défaire la dernière modification (Ctrl+Z)"))
        self.action_redo = self._action(
            self.tr("Refaire"), "redo", lambda: layer.undoStack().redo(),
            self.tr("Refaire la modification défaite (Ctrl+Y)"))
        self.action_undo.setShortcut("Ctrl+Z")
        self.action_redo.setShortcut("Ctrl+Y")
        # Dans la table, Ctrl+S enregistre la couche (ailleurs : le projet).
        self.action_save.setShortcut("Ctrl+S")
        for action in (self.action_undo, self.action_redo, self.action_save):
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        layer.undoStack().canUndoChanged.connect(self.update_actions)
        layer.undoStack().canRedoChanged.connect(self.update_actions)
        self.toolbar.addSeparator()

        self.action_add_field = self._action(
            self.tr("Ajouter un champ"), "field_add", lambda: ctrl.add_field(layer))
        self.action_delete_fields = self._action(
            self.tr("Supprimer des champs"), "field_delete",
            lambda: ctrl.delete_fields(layer))
        self.action_calculator = self._action(
            self.tr("Calculatrice"), "field_calculator", lambda: ctrl.calculate(layer),
            self.tr("Calculatrice de champs"))
        self.toolbar.addSeparator()

        self.action_select_expression = self._action(
            self.tr("Sélectionner par expression"), "select_expression",
            lambda: ctrl.select_by_expression(layer))
        self.action_invert = self._action(
            self.tr("Inverser la sélection"), "select_invert",
            lambda: ctrl.invert_selection(layer))
        self.action_clear = self._action(
            self.tr("Effacer la sélection"), "select_clear",
            lambda: ctrl.clear_selection(layer))
        self.action_zoom_selection = self._action(
            self.tr("Zoomer sur la sélection"), "zoom_selection",
            lambda: ctrl.zoom_to_selection(layer))
        self.toolbar.addSeparator()

        self.toolbar.addWidget(QLabel(self.tr(" Afficher : ")))
        self.display_combo = QComboBox(self)
        self.display_combo.addItem(self.tr("Toutes les entités"), SHOW_ALL)
        self.display_combo.addItem(self.tr("Entités sélectionnées"), SHOW_SELECTED)
        self.display_combo.addItem(self.tr("Résultat du filtre"), SHOW_FILTERED)
        self.display_combo.currentIndexChanged.connect(self._on_display_changed)
        self.toolbar.addWidget(self.display_combo)
        self._set_filtered_available(False)

    def _build_filter_bar(self) -> None:
        self.field_combo = QComboBox(self)
        self._fill_field_combo()
        self.operator_combo = QComboBox(self)
        for operator in OPERATORS:
            self.operator_combo.addItem(operator_label(operator), operator)
        self.value_edit = QLineEdit(self)
        self.value_edit.setPlaceholderText(self.tr("Valeur"))
        self.value_edit.returnPressed.connect(self.apply_simple_filter)
        self.operator_combo.currentIndexChanged.connect(
            lambda _i: self.value_edit.setEnabled(
                self.operator_combo.currentData() not in OPERATORS_WITHOUT_VALUE)
        )
        filter_button = QPushButton(self.tr("Filtrer"), self)
        filter_button.clicked.connect(self.apply_simple_filter)

        self.expression_edit = QLineEdit(self)
        self.expression_edit.setPlaceholderText(self.tr("ou une expression : \"code\" > 2 AND \"nom\" LIKE 'A%'"))
        self.expression_edit.returnPressed.connect(self.apply_expression_filter)
        clear_button = QPushButton(self.tr("Tout afficher"), self)
        clear_button.clicked.connect(self.clear_filter)

        self.filter_bar = QHBoxLayout()
        self.filter_bar.addWidget(QLabel(self.tr("Filtre :")))
        self.filter_bar.addWidget(self.field_combo)
        self.filter_bar.addWidget(self.operator_combo)
        self.filter_bar.addWidget(self.value_edit, 1)
        self.filter_bar.addWidget(filter_button)
        self.filter_bar.addWidget(self.expression_edit, 2)
        self.filter_bar.addWidget(clear_button)

    # ------------------------------------------------------------------
    # Filtre et affichage
    # ------------------------------------------------------------------
    def apply_simple_filter(self) -> bool:
        index = self.layer.fields().indexOf(self.field_combo.currentText())
        if index < 0:
            return False
        try:
            expression = build_filter(self.layer.fields().at(index),
                                      self.operator_combo.currentData(), self.value_edit.text())
        except FieldEditError as error:
            self.controller.message.emit(str(error), Qgis.MessageLevel.Warning)
            return False
        self.expression_edit.setText(expression)
        return self.apply_filter(expression)

    def apply_expression_filter(self) -> bool:
        return self.apply_filter(self.expression_edit.text())

    def apply_filter(self, expression: str) -> bool:
        """N'affiche que les entités qui vérifient l'expression."""
        try:
            ids = matching_feature_ids(self.layer, expression)
        except FieldEditError as error:
            self.controller.message.emit(str(error), Qgis.MessageLevel.Warning)
            return False
        self.filter_model.setFilteredFeatures(ids)
        self._set_filtered_available(True)
        self.display_combo.setCurrentIndex(self.display_combo.findData(SHOW_FILTERED))
        self._on_display_changed()
        return True

    def clear_filter(self) -> None:
        self.expression_edit.clear()
        self.value_edit.clear()
        self._set_filtered_available(False)
        self.display_combo.setCurrentIndex(self.display_combo.findData(SHOW_ALL))
        self._on_display_changed()

    def _set_filtered_available(self, available: bool) -> None:
        index = self.display_combo.findData(SHOW_FILTERED)
        item = self.display_combo.model().item(index)
        item.setEnabled(available)

    def _on_display_changed(self, *args) -> None:
        mode = self.display_combo.currentData()
        modes = {
            SHOW_ALL: QgsAttributeTableFilterModel.FilterMode.ShowAll,
            SHOW_SELECTED: QgsAttributeTableFilterModel.FilterMode.ShowSelected,
            SHOW_FILTERED: QgsAttributeTableFilterModel.FilterMode.ShowFilteredList,
        }
        self.filter_model.setFilterMode(modes[mode])
        self.update_counter()

    def displayed_count(self) -> int:
        return self.filter_model.rowCount()

    # ------------------------------------------------------------------
    # États
    # ------------------------------------------------------------------
    def update_counter(self, *args) -> None:
        self.counter_label.setText(
            self.tr("{0} sélectionnée(s) sur {1} — {2} affichée(s)").format(
                self.layer.selectedFeatureCount(), self.layer.featureCount(),
                self.displayed_count())
        )

    def undo(self) -> None:
        """Défait la dernière étape (curseur d'attente : cela peut prendre du temps)."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            undo_last(self.layer)
        finally:
            QApplication.restoreOverrideCursor()

    def update_actions(self, *args) -> None:
        editable = self.layer.isEditable()
        self.action_edit.setChecked(editable)
        self.action_save.setEnabled(editable)
        self.action_discard.setEnabled(editable)
        stack = self.layer.undoStack()
        self.action_undo.setEnabled(editable and stack is not None and stack.canUndo())
        self.action_redo.setEnabled(editable and stack is not None and stack.canRedo())
        self.update_counter()

    def _on_fields_changed(self, *args) -> None:
        """Après ajout ou suppression d'un champ : recharger colonnes et liste du filtre."""
        self._fill_field_combo(self.field_combo.currentText())

    def _fill_field_combo(self, current: str = "") -> None:
        """Liste des champs du filtre ; par défaut le premier champ qui n'est pas l'identifiant."""
        names = self.layer.fields().names()
        self.field_combo.clear()
        self.field_combo.addItems(names)
        if current in names:
            self.field_combo.setCurrentText(current)
            return
        primary_keys = set(self.layer.primaryKeyAttributes())
        first = next((i for i in range(len(names)) if i not in primary_keys), 0)
        self.field_combo.setCurrentIndex(first)


class AttributeTablePanel(QDockWidget):
    """Panneau ancrable contenant les tables ouvertes (un onglet par couche)."""

    tables_changed = pyqtSignal()

    def __init__(self, project: QgsProject, canvas, controller, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Table attributaire"))
        self.setObjectName("AttributeTablePanel")
        self.project = project
        self.canvas = canvas
        self.controller = controller
        self.tabs = QTabWidget(self)
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.setWidget(self.tabs)
        project.layerWillBeRemoved[str].connect(self._on_layer_removed)

    def tables(self) -> list:
        return [self.tabs.widget(i) for i in range(self.tabs.count())]

    def table_for(self, layer: QgsVectorLayer):
        return next((table for table in self.tables() if table.layer is layer), None)

    def open_layer(self, layer: QgsVectorLayer) -> AttributeTableWidget:
        """Ouvre (ou ramène au premier plan) la table d'une couche."""
        table = self.table_for(layer)
        if table is None:
            table = AttributeTableWidget(layer, self.canvas, self.controller, self.tabs)
            self.tabs.addTab(table, layer.name())
            layer.nameChanged.connect(lambda t=table: self._rename_tab(t))
            self.tables_changed.emit()
        self.tabs.setCurrentWidget(table)
        self.show()
        self.raise_()
        return table

    def _rename_tab(self, table) -> None:
        index = self.tabs.indexOf(table)
        if index >= 0:
            self.tabs.setTabText(index, table.layer.name())

    def close_tab(self, index: int, ask: bool = True) -> bool:
        """Ferme un onglet ; si la couche a des modifications en cours, demande quoi faire."""
        table = self.tabs.widget(index)
        if table is None:
            return True
        if ask and table.layer.isEditable() and not self.controller.stop_editing(table.layer):
            return False
        self.tabs.removeTab(index)
        table.deleteLater()
        if not self.tabs.count():
            self.hide()
        self.tables_changed.emit()
        return True

    def _on_layer_removed(self, layer_id: str) -> None:
        for table in self.tables():
            if table.layer.id() == layer_id:
                self.close_tab(self.tabs.indexOf(table), ask=False)
