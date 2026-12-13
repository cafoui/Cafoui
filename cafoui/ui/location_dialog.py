"""Dialogue « Sélection par localisation ».

Phrase à compléter : « Sélectionner les entités de [couche] qui [relation]
[couche de référence] ». Le dialogue reste ouvert : on peut enchaîner
plusieurs sélections (ajouter, retirer, garder).
"""

from qgis.core import QgsVectorLayer
from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QVBoxLayout,
)

from cafoui.core.attributes import SELECT_MODES, select_mode_label
from cafoui.core.location import RELATIONS, LocationError, relation_label, select_by_location
from cafoui.ui.editing import busy
from cafoui.ui.widgets import LayerComboBox


class LocationDialog(QDialog):
    """Émet ``selected(couche, nombre)`` après chaque sélection."""

    selected = pyqtSignal(object, int)

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.setWindowTitle(self.tr("Sélection par localisation"))
        self.setMinimumWidth(460)

        self.layer_combo = LayerComboBox(project, self)
        self.relation_combo = QComboBox(self)
        for key in RELATIONS:
            self.relation_combo.addItem(relation_label(key), key)
        self.distance_spin = QDoubleSpinBox(self)
        self.distance_spin.setRange(0.1, 1_000_000)
        self.distance_spin.setDecimals(1)
        self.distance_spin.setValue(500)
        self.distance_spin.setSuffix(" m")
        self.distance_label = QLabel(self.tr("Distance :"), self)
        self.reference_combo = LayerComboBox(project, self)
        self.only_selected_check = QCheckBox(
            self.tr("Seulement les entités sélectionnées de la référence"), self)
        self.mode_combo = QComboBox(self)
        for key in SELECT_MODES:
            self.mode_combo.addItem(select_mode_label(key), key)

        form = QFormLayout()
        form.addRow(self.tr("Sélectionner les entités de :"), self.layer_combo)
        form.addRow(self.tr("qui :"), self.relation_combo)
        form.addRow(self.distance_label, self.distance_spin)
        form.addRow(self.tr("la couche :"), self.reference_combo)
        form.addRow("", self.only_selected_check)
        form.addRow(self.tr("Sélection :"), self.mode_combo)

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Fermer"))
        self.select_button = self.buttons.addButton(self.tr("Sélectionner"),
                                                    QDialogButtonBox.ButtonRole.ActionRole)
        self.select_button.clicked.connect(self.run)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.status_label)
        layout.addWidget(self.buttons)
        self.relation_combo.currentIndexChanged.connect(self._update_distance)
        self.refresh_layers()
        self._update_distance()

    def refresh_layers(self, current=None) -> None:
        layers = [layer for layer in self.project.layerTreeRoot().layerOrder()
                  if isinstance(layer, QgsVectorLayer) and layer.isValid() and layer.isSpatial()]
        self.layer_combo.set_layers(layers)
        self.reference_combo.set_layers(layers)
        if current is not None:
            self.layer_combo.set_layer(current)
        # Référence par défaut : une autre couche que celle à sélectionner.
        if self.reference_combo.count() > 1 and \
                self.reference_combo.currentData() == self.layer_combo.currentData():
            self.reference_combo.setCurrentIndex(1 if self.layer_combo.currentIndex() == 0 else 0)

    def _update_distance(self) -> None:
        near = self.relation_combo.currentData() == "near"
        self.distance_spin.setVisible(near)
        self.distance_label.setVisible(near)

    def run(self) -> int:
        """Sélectionne ; retourne le nombre d'entités sélectionnées (-1 si erreur)."""
        layer, reference = self.layer_combo.layer(), self.reference_combo.layer()
        try:
            with busy():
                count = select_by_location(
                    layer, reference, self.relation_combo.currentData(),
                    self.distance_spin.value(), self.mode_combo.currentData(),
                    self.only_selected_check.isChecked(), self.project)
        except LocationError as error:
            self.status_label.setStyleSheet("color: #b91c1c;")
            self.status_label.setText(str(error))
            return -1
        self.status_label.setStyleSheet("")
        self.status_label.setText(self.tr("{0} entité(s) sélectionnée(s) dans « {1} ».")
                                  .format(count, layer.name()))
        self.selected.emit(layer, count)
        return count
