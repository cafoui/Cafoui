"""Panneau « Géotraitement » : liste des outils, formulaire, exécution, résultats.

Les formulaires sont construits à partir du catalogue ``core.geoprocessing.tools()`` :
ajouter un outil au catalogue suffit à le faire apparaître ici.
L'exécution se fait en arrière-plan (``JobRunner``) avec une barre de
progression et un bouton Annuler. Les statistiques, rapides, sont calculées
directement et affichées dans un tableau qu'on peut copier vers un tableur.
"""

from qgis.core import Qgis, QgsProject, QgsVectorLayer
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDockWidget,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from cafoui.core.attributes import geometry_shortcuts
from cafoui.core.formatting import format_value
from cafoui.core.geoprocessing import (
    GeoprocessingError,
    build_job,
    field_statistics,
    statistics_by_category,
    tool,
    tools,
)
from cafoui.ui.geoprocessing_runner import JobRunner
from cafoui.ui.icons import icon
from cafoui.ui.widgets import CrsComboBox


class ToolForm(QWidget):
    """Formulaire d'un outil, construit à partir de la description de ses paramètres."""

    def __init__(self, tool_key: str, project: QgsProject, default_layer=None, parent=None):
        super().__init__(parent)
        self.tool = tool(tool_key)
        self.project = project
        self.widgets = {}
        self._form = QFormLayout(self)
        self._form.setContentsMargins(0, 0, 0, 0)

        for parameter in self.tool.parameters:
            widget = self._create_widget(parameter, default_layer)
            self.widgets[parameter.name] = widget
            label = parameter.label if parameter.kind != "bool" else ""
            self._form.addRow(label, widget)

        self.only_selected_check = QCheckBox(self)
        self._form.addRow(self.only_selected_check)

        # Les listes de champs suivent la couche choisie.
        for parameter in self.tool.parameters:
            if parameter.kind in ("field", "fields"):
                parent_combo = self.widgets[parameter.parent]
                parent_combo.currentIndexChanged.connect(
                    lambda _i, p=parameter: self._fill_fields(p))
                self._fill_fields(parameter)
        input_combo = self.widgets.get("input")
        if input_combo is not None:
            input_combo.currentIndexChanged.connect(self._update_selection_check)
        self._connected_layer = None
        self._update_selection_check()

    # ------------------------------------------------------------------
    def _layers(self, geometry: str) -> list:
        layers = [layer for layer in self.project.layerTreeRoot().layerOrder()
                  if isinstance(layer, QgsVectorLayer)]
        if geometry == "polygon":
            layers = [l for l in layers if l.geometryType() == Qgis.GeometryType.Polygon]
        return layers

    def _create_widget(self, parameter, default_layer):
        kind = parameter.kind
        if kind == "vector":
            combo = QComboBox(self)
            for layer in self._layers(parameter.geometry):
                combo.addItem(layer.name(), layer)
            if parameter.name == "input" and default_layer is not None:
                index = combo.findData(default_layer)
                if index >= 0:
                    combo.setCurrentIndex(index)
            if parameter.name == "overlay" and "input" in self.widgets:
                # Par défaut, une couche de superposition différente de la couche d'entrée.
                input_layer = self.widgets["input"].currentData()
                other = next((i for i in range(combo.count())
                              if combo.itemData(i) is not input_layer), 0)
                combo.setCurrentIndex(other)
            return combo
        if kind == "distance":
            spin = QDoubleSpinBox(self)
            spin.setRange(-1_000_000, 1_000_000)
            spin.setDecimals(2)
            spin.setSuffix(" m")
            spin.setValue(float(parameter.default or 0))
            return spin
        if kind == "integer":
            spin = QSpinBox(self)
            spin.setRange(1, 100)
            spin.setValue(int(parameter.default or 1))
            return spin
        if kind == "bool":
            check = QCheckBox(parameter.label, self)
            check.setChecked(bool(parameter.default))
            return check
        if kind == "crs":
            combo = CrsComboBox(self)
            combo.set_authid(parameter.default)
            return combo
        if kind == "field":
            return QComboBox(self)
        if kind == "fields":
            widget = QListWidget(self)
            widget.setMaximumHeight(130)
            return widget
        raise GeoprocessingError(f"Type de paramètre inconnu : {kind}")

    def _fill_fields(self, parameter) -> None:
        layer = self.widgets[parameter.parent].currentData()
        widget = self.widgets[parameter.name]
        widget.clear()
        if layer is None:
            return
        names = layer.fields().names()
        if parameter.numeric_only:
            names = [f.name() for f in layer.fields() if f.isNumeric()]
        if parameter.kind == "fields":
            for name in names:
                item = QListWidgetItem(name, widget)
                item.setCheckState(Qt.CheckState.Unchecked)
            return
        if not parameter.required:
            widget.addItem(self.tr("(aucun)"), "")
        for name in names:
            widget.addItem(name, name)
        if self.tool.key == "statistics" and parameter.name == "field":
            # Mesures géométriques proposées en plus des champs.
            for label, expression in geometry_shortcuts(layer):
                widget.addItem(label, expression)

    def _update_selection_check(self, *args) -> None:
        layer = self.input_layer()
        if self._connected_layer is not None:
            try:
                self._connected_layer.selectionChanged.disconnect(self._update_selection_check)
            except (TypeError, RuntimeError):
                pass
        self._connected_layer = layer
        count = layer.selectedFeatureCount() if layer is not None else 0
        if layer is not None:
            layer.selectionChanged.connect(self._update_selection_check)
        self.only_selected_check.setText(
            self.tr("Seulement les entités sélectionnées ({0})").format(count))
        self.only_selected_check.setEnabled(count > 0)
        if count == 0:
            self.only_selected_check.setChecked(False)

    # ------------------------------------------------------------------
    def input_layer(self):
        combo = self.widgets.get("input")
        return combo.currentData() if combo is not None else None

    def values(self) -> dict:
        """Valeurs saisies, au format attendu par ``build_job``."""
        values = {}
        for parameter in self.tool.parameters:
            widget = self.widgets[parameter.name]
            kind = parameter.kind
            if kind in ("vector", "field"):
                values[parameter.name] = widget.currentData()
            elif kind in ("distance", "integer"):
                values[parameter.name] = widget.value()
            elif kind == "bool":
                values[parameter.name] = widget.isChecked()
            elif kind == "crs":
                values[parameter.name] = widget.authid()
            elif kind == "fields":
                values[parameter.name] = [
                    widget.item(i).text() for i in range(widget.count())
                    if widget.item(i).checkState() == Qt.CheckState.Checked
                ]
        return values

    def only_selected(self) -> bool:
        return self.only_selected_check.isChecked()

    def set_values(self, values: dict, only_selected: bool = False) -> None:
        """Remplit le formulaire (ex. avec une étape proposée par Kpanlingan).

        Les couches d'abord : les listes de champs en dépendent.
        """
        ordered = sorted(self.tool.parameters, key=lambda p: p.kind != "vector")
        for parameter in ordered:
            if parameter.name not in values:
                continue
            value = values[parameter.name]
            widget = self.widgets[parameter.name]
            kind = parameter.kind
            if kind in ("vector", "field"):
                index = widget.findData(value)
                if index >= 0:
                    widget.setCurrentIndex(index)
            elif kind in ("distance", "integer"):
                widget.setValue(value)
            elif kind == "bool":
                widget.setChecked(bool(value))
            elif kind == "crs":
                widget.set_authid(value)
            elif kind == "fields":
                for i in range(widget.count()):
                    item = widget.item(i)
                    checked = item.text() in value
                    item.setCheckState(Qt.CheckState.Checked if checked
                                       else Qt.CheckState.Unchecked)
        if only_selected and self.only_selected_check.isEnabled():
            self.only_selected_check.setChecked(True)


class GeoprocessingPanel(QDockWidget):
    """Panneau ancrable : choisir un outil, le paramétrer, l'exécuter."""

    # JobResult d'un traitement terminé (la fenêtre ajoute la couche à la carte).
    result_ready = pyqtSignal(object)
    # (texte, niveau Qgis.MessageLevel)
    message = pyqtSignal(str, object)

    LIST_PAGE, TOOL_PAGE = 0, 1

    def __init__(self, project: QgsProject, current_layer_provider=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Géotraitement"))
        self.setObjectName("GeoprocessingPanel")
        self.project = project
        self._current_layer = current_layer_provider or (lambda: None)
        self.form = None
        self._last_request = None
        self.runner = JobRunner(project, self)
        self.runner.progress.connect(lambda value: self.progress_bar.setValue(int(value)))
        self.runner.finished.connect(self._on_finished)
        self.runner.failed.connect(self._on_failed)

        self.stack = QStackedWidget(self)
        self.stack.addWidget(self._build_list_page())
        self.stack.addWidget(self._build_tool_page())
        self.setWidget(self.stack)

    # ------------------------------------------------------------------
    # Pages
    # ------------------------------------------------------------------
    def _build_list_page(self) -> QWidget:
        page = QWidget(self)
        self.tools_list = QListWidget(page)
        for key, definition in tools().items():
            item = QListWidgetItem(icon(definition.icon), definition.label, self.tools_list)
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setToolTip(definition.description)
        self.tools_list.itemActivated.connect(
            lambda item: self.open_tool(item.data(Qt.ItemDataRole.UserRole)))
        self.tools_list.itemClicked.connect(
            lambda item: self.open_tool(item.data(Qt.ItemDataRole.UserRole)))
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel(self.tr("Choisissez un outil :")))
        layout.addWidget(self.tools_list)
        return page

    def _build_tool_page(self) -> QWidget:
        page = QWidget(self)
        back = QPushButton(self.tr("← Tous les outils"), page)
        back.setFlat(True)
        back.clicked.connect(self.show_tools)
        self.title_label = QLabel(page)
        font = self.title_label.font()
        font.setPointSizeF(font.pointSizeF() * 1.3)
        font.setBold(True)
        self.title_label.setFont(font)
        self.description_label = QLabel(page)
        self.description_label.setWordWrap(True)
        self.description_label.setStyleSheet("color: #505050;")

        self.form_area = QScrollArea(page)
        self.form_area.setWidgetResizable(True)
        self.form_area.setFrameShape(QScrollArea.Shape.NoFrame)

        self.run_button = QPushButton(icon("mActionStart.svg"), self.tr("Exécuter"), page)
        self.run_button.clicked.connect(self.run)
        self.cancel_button = QPushButton(self.tr("Annuler"), page)
        self.cancel_button.clicked.connect(self.runner.cancel)
        self.cancel_button.hide()
        self.fix_button = QPushButton(self.tr("Corriger les géométries et relancer"), page)
        self.fix_button.clicked.connect(lambda: self.run(fix_geometries=True))
        self.fix_button.hide()
        buttons = QHBoxLayout()
        buttons.addWidget(self.run_button)
        buttons.addWidget(self.cancel_button)
        buttons.addStretch(1)

        self.progress_bar = QProgressBar(page)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.hide()
        self.status_label = QLabel(page)
        self.status_label.setWordWrap(True)

        # Tableau des statistiques, avec copie vers le presse-papiers.
        self.stats_table = QTableWidget(page)
        self.stats_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.stats_table.verticalHeader().hide()
        self.stats_table.horizontalHeader().setStretchLastSection(True)
        self.stats_table.hide()
        self.copy_button = QPushButton(icon("mActionEditCopy.svg"), self.tr("Copier le tableau"), page)
        self.copy_button.setToolTip(self.tr("Copier pour coller dans un tableur"))
        self.copy_button.clicked.connect(self.copy_statistics)
        self.copy_button.hide()

        layout = QVBoxLayout(page)
        layout.addWidget(back, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.title_label)
        layout.addWidget(self.description_label)
        layout.addWidget(self.form_area)
        layout.addLayout(buttons)
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.status_label)
        layout.addWidget(self.fix_button)
        layout.addWidget(self.stats_table, 1)
        layout.addWidget(self.copy_button)
        return page

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------
    def show_tools(self) -> None:
        self.stack.setCurrentIndex(self.LIST_PAGE)

    def open_tool(self, key: str) -> ToolForm:
        """Affiche le formulaire de l'outil ``key`` (couche courante présélectionnée)."""
        definition = tool(key)
        self.title_label.setText(definition.label)
        self.description_label.setText(definition.description)
        self.form = ToolForm(key, self.project, self._current_layer(), self)
        self.form_area.setWidget(self.form)
        self.run_button.setText(self.tr("Calculer") if not definition.produces_layer
                                else self.tr("Exécuter"))
        self._set_status("")
        self.fix_button.hide()
        self.stats_table.hide()
        self.copy_button.hide()
        self.stack.setCurrentIndex(self.TOOL_PAGE)
        self.show()
        self.raise_()
        return self.form

    # ------------------------------------------------------------------
    # Exécution
    # ------------------------------------------------------------------
    def _set_status(self, text: str, color: str = "#303030") -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet(f"color: {color};")

    def _set_running(self, running: bool) -> None:
        self.run_button.setEnabled(not running)
        self.cancel_button.setVisible(running)
        self.progress_bar.setVisible(running)
        if self.form is not None:
            self.form.setEnabled(not running)

    def run(self, fix_geometries: bool = False) -> bool:
        """Lance l'outil affiché ; retourne faux si les paramètres sont incorrects."""
        if self.form is None or self.runner.is_running():
            return False
        self.fix_button.hide()
        if not self.form.tool.produces_layer:
            return self._run_statistics()
        try:
            job = build_job(self.form.tool.key, self.form.values(), self.form.only_selected(),
                            fix_geometries)
        except GeoprocessingError as error:
            self._set_status("✖ " + str(error), "#b00020")
            return False
        self._set_status(self.tr("Traitement en cours…"))
        self.progress_bar.setValue(0)
        self._set_running(True)
        self.runner.start(job)
        return True

    def _on_finished(self, result) -> None:
        self._set_running(False)
        self._set_status(
            self.tr("✔ « {0} » : {1} entité(s) en {2} s.").format(
                result.layer.name(), result.feature_count, format_value(round(result.duration, 1))),
            "#1b6b3a",
        )
        if result.table is not None:
            self._show_table(*result.table)
        self.result_ready.emit(result)
        for note in result.notes:
            self.message.emit(note, Qgis.MessageLevel.Info)

    def _on_failed(self, error) -> None:
        self._set_running(False)
        self._set_status("✖ " + str(error), "#b00020")
        self.fix_button.setVisible(bool(getattr(error, "invalid_geometry", False)))

    # ------------------------------------------------------------------
    # Statistiques
    # ------------------------------------------------------------------
    def _run_statistics(self) -> bool:
        values = self.form.values()
        layer, target, category = values["input"], values["field"], values.get("category")
        if layer is None or not target:
            self._set_status(self.tr("✖ Choisissez une couche et un champ."), "#b00020")
            return False
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            if category:
                headers, rows = statistics_by_category(layer, target, category,
                                                       self.form.only_selected())
            else:
                headers = [self.tr("Statistique"), self.tr("Valeur")]
                rows = [list(row) for row in field_statistics(layer, target,
                                                              self.form.only_selected())]
        except GeoprocessingError as error:
            self._set_status("✖ " + str(error), "#b00020")
            return False
        finally:
            QApplication.restoreOverrideCursor()
        self._show_table(headers, rows)
        self._set_status(self.tr("✔ Statistiques de « {0} ».").format(layer.name()), "#1b6b3a")
        return True

    def _show_table(self, headers: list, rows: list) -> None:
        table = self.stats_table
        table.clear()
        table.setColumnCount(len(headers))
        table.setRowCount(len(rows))
        table.setHorizontalHeaderLabels([str(h) for h in headers])
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                # Trois décimales suffisent à la lecture (écart-type, superficies…).
                shown = round(value, 3) if isinstance(value, float) else value
                item = QTableWidgetItem(format_value(shown))
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                table.setItem(r, c, item)
        table.resizeColumnsToContents()
        table.show()
        self.copy_button.show()

    def statistics_text(self) -> str:
        """Le tableau des statistiques, en texte séparé par des tabulations."""
        table = self.stats_table
        lines = ["\t".join(table.horizontalHeaderItem(c).text() for c in range(table.columnCount()))]
        for r in range(table.rowCount()):
            lines.append("\t".join(table.item(r, c).text() for c in range(table.columnCount())))
        return "\n".join(lines)

    def copy_statistics(self) -> None:
        QApplication.clipboard().setText(self.statistics_text())
        self.message.emit(self.tr("Tableau copié : collez-le dans un tableur."),
                          Qgis.MessageLevel.Info)
