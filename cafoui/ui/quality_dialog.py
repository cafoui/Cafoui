"""Dialogue « Vérifier la couche » : anomalies de géométrie et de topologie (module 19)."""

from qgis.core import Qgis, QgsVectorLayer
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from cafoui.core.i18n import tr
from cafoui.core.quality import (
    CHECK_LABELS,
    CHECKS,
    DEFAULT_MAX_GAP_M2,
    QualityError,
    check_layer,
    issues_layer,
    repair_layer,
    summary,
)
from cafoui.ui.editing import busy
from cafoui.ui.widgets import LayerComboBox

# Vérifications réservées aux polygones.
POLYGON_CHECKS = ("overlap", "gap")


class QualityDialog(QDialog):
    """Choix de la couche et des vérifications ; liste des anomalies ; réparation."""

    # (point, SCR) : la fenêtre principale centre la carte sur l'anomalie.
    show_issue = pyqtSignal(object, object)
    # (couche, message) : couche des anomalies ou couche réparée, à ajouter au projet.
    layer_ready = pyqtSignal(object, str)

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.issues = []
        self.checked_layer = None
        self.setWindowTitle(self.tr("Vérifier la couche"))
        self.resize(640, 520)

        self.layer_combo = LayerComboBox(project, self)
        self.check_boxes = {}
        checks = QGridLayout()
        for index, key in enumerate(CHECKS):
            box = QCheckBox(tr(CHECK_LABELS[key]), self)
            box.setChecked(True)
            self.check_boxes[key] = box
            checks.addWidget(box, index // 2, index % 2)
        self.gap_spin = QDoubleSpinBox(self)
        self.gap_spin.setRange(0.1, 1_000_000)
        self.gap_spin.setDecimals(1)
        self.gap_spin.setValue(DEFAULT_MAX_GAP_M2)
        self.gap_spin.setSuffix(" m²")
        self.gap_spin.setToolTip(self.tr(
            "Les trous plus grands sont supposés voulus (lac, enclave…) et ne sont pas signalés."))

        self.table = QTableWidget(0, 3, self)
        self.table.setHorizontalHeaderLabels([self.tr("Anomalie"), self.tr("Entités"),
                                              self.tr("Détail")])
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.cellDoubleClicked.connect(self.go_to_issue)
        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        hint = QLabel(self.tr("Double-cliquez sur une ligne pour la voir sur la carte."), self)
        hint.setStyleSheet("color: #505050;")

        form = QFormLayout()
        form.addRow(self.tr("Couche :"), self.layer_combo)
        form.addRow(self.tr("Vérifier :"), checks)
        form.addRow(self.tr("Trous signalés jusqu'à :"), self.gap_spin)

        self.buttons = QDialogButtonBox(self)
        self.check_button = self.buttons.addButton(self.tr("Vérifier"),
                                                   QDialogButtonBox.ButtonRole.ActionRole)
        self.layer_button = self.buttons.addButton(self.tr("Couche des anomalies"),
                                                   QDialogButtonBox.ButtonRole.ActionRole)
        self.repair_button = self.buttons.addButton(self.tr("Réparer (copie)"),
                                                    QDialogButtonBox.ButtonRole.ActionRole)
        self.repair_button.setToolTip(self.tr(
            "Crée une copie aux géométries corrigées, sans géométries vides ni doublons ; "
            "la couche d'origine n'est pas modifiée."))
        self.buttons.addButton(self.tr("Fermer"), QDialogButtonBox.ButtonRole.RejectRole)
        self.check_button.clicked.connect(self.run)
        self.layer_button.clicked.connect(self.add_issues_layer)
        self.repair_button.clicked.connect(self.repair)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.table, 1)
        layout.addWidget(hint)
        layout.addWidget(self.buttons)

        self.layer_combo.currentIndexChanged.connect(self._on_layer_changed)
        self.refresh_layers()

    # ------------------------------------------------------------------
    def refresh_layers(self, current=None) -> None:
        layers = [layer for layer in self.project.layerTreeRoot().layerOrder()
                  if isinstance(layer, QgsVectorLayer) and layer.isValid() and layer.isSpatial()]
        self.layer_combo.set_layers(layers)
        if current is not None:
            self.layer_combo.set_layer(current)
        self._on_layer_changed()

    def _on_layer_changed(self, *args) -> None:
        layer = self.layer_combo.layer()
        polygons = layer is not None and layer.geometryType() == Qgis.GeometryType.Polygon
        for key in POLYGON_CHECKS:
            self.check_boxes[key].setEnabled(polygons)
        self.gap_spin.setEnabled(polygons)
        self.check_button.setEnabled(layer is not None)
        self.repair_button.setEnabled(layer is not None)
        self._show([], None)

    def selected_checks(self) -> list:
        return [key for key, box in self.check_boxes.items()
                if box.isChecked() and box.isEnabled()]

    # ------------------------------------------------------------------
    def run(self) -> list:
        """Lance la vérification ; retourne la liste des anomalies."""
        layer = self.layer_combo.layer()
        try:
            with busy():
                issues = check_layer(layer, self.selected_checks(),
                                     max_gap_area=self.gap_spin.value(), project=self.project)
        except QualityError as error:
            self.summary_label.setStyleSheet("color: #b91c1c;")
            self.summary_label.setText(str(error))
            return []
        self._show(issues, layer)
        return issues

    def _show(self, issues: list, layer) -> None:
        self.issues = issues
        self.checked_layer = layer
        self.table.setRowCount(len(issues))
        for row, issue in enumerate(issues):
            for column, text in enumerate((issue.label, ", ".join(issue.features),
                                           issue.detail)):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(row, column, item)
        self.table.resizeColumnToContents(0)
        if layer is None:
            self.summary_label.clear()
        else:
            self.summary_label.setStyleSheet("color: #15803d;" if not issues else "")
            self.summary_label.setText(summary(issues))
        self.layer_button.setEnabled(any(issue.point is not None for issue in issues))

    def go_to_issue(self, row: int, *args) -> None:
        if 0 <= row < len(self.issues) and self.issues[row].point is not None:
            self.show_issue.emit(self.issues[row].point, self.checked_layer.crs())

    def add_issues_layer(self) -> QgsVectorLayer:
        if not self.issues or self.checked_layer is None:
            return None
        layer = issues_layer(self.issues, self.checked_layer.crs(),
                             self.tr("Anomalies — {0}").format(self.checked_layer.name()))
        self.layer_ready.emit(layer, summary(self.issues))
        return layer

    def repair(self):
        """Crée la copie réparée ; retourne (couche, bilan) ou ``None``."""
        layer = self.layer_combo.layer()
        try:
            with busy():
                repaired, report = repair_layer(layer)
        except QualityError as error:
            self.summary_label.setStyleSheet("color: #b91c1c;")
            self.summary_label.setText(str(error))
            return None
        self.layer_ready.emit(repaired, report.text())
        return repaired, report

    def keyPressEvent(self, event) -> None:
        # Entrée sur une ligne : aller à l'anomalie (et ne pas fermer le dialogue).
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.table.hasFocus():
            self.go_to_issue(self.table.currentRow())
            return
        super().keyPressEvent(event)
