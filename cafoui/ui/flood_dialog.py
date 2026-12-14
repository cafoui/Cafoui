"""Dialogue « Inondation » : zones inondables indicatives et éléments exposés."""

import os

from qgis.core import Qgis, QgsRasterLayer, QgsSettings, QgsVectorLayer
from qgis.PyQt.QtCore import Qt, QThread, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QSizePolicy,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from cafoui.core.flood import (
    DEFAULT_MAX_DISTANCE,
    DEFAULT_THRESHOLDS,
    WARNING_TEXT,
    FloodError,
    FloodSettings,
    compute,
    exposure,
    is_flood_layer,
    load_result,
    prepare,
)
from cafoui.core.formatting import format_value
from cafoui.core.i18n import tr
from cafoui.core.layers import is_basemap
from cafoui.ui.widgets import LayerComboBox

LAST_DIRECTORY_KEY = "cafoui/lastDataDirectory"


class _ComputeThread(QThread):
    """Le calcul (GDAL et numpy) tourne à part : l'interface reste fluide."""

    progress = pyqtSignal(float)

    def __init__(self, flood_input, parent=None):
        super().__init__(parent)
        self.flood_input = flood_input
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = compute(self.flood_input, self.progress.emit)
        except FloodError as error:
            self.error = error
        except Exception as error:  # message lisible plutôt qu'un plantage
            self.error = FloodError(str(error))


class FloodDialog(QDialog):
    """Deux onglets : calcul des zones inondables, puis éléments exposés."""

    layer_ready = pyqtSignal(object, str)    # couche à ajouter, message

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.setWindowTitle(self.tr("Inondation"))
        self.resize(560, 700)
        self.thread = None
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._zones_page(), self.tr("Zones inondables"))
        self.tabs.addTab(self._exposure_page(), self.tr("Éléments exposés"))
        # Les onglets gardent leur hauteur utile : la place restante va au tableau.
        self.tabs.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        layout.addWidget(self.tabs)

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.table = QTableWidget(self)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.hide()
        layout.addWidget(self.table, 1)
        warning = QLabel(tr(WARNING_TEXT), self)
        warning.setWordWrap(True)
        warning.setStyleSheet("color: #707070; font-size: 8pt;")
        layout.addWidget(warning)
        self.refresh_layers()

    # ------------------------------------------------------------------
    def _zones_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        intro = QLabel(self.tr(
            "Pour chaque lieu, CGIS calcule de combien le terrain domine le cours d'eau ou "
            "le plan d'eau le plus proche. Plus il est bas, plus le risque est élevé."), page)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.dem_combo = LayerComboBox(self.project, page)
        self.water_combo = LayerComboBox(self.project, page)
        form.addRow(self.tr("Modèle numérique de terrain"), self.dem_combo)
        form.addRow(self.tr("Cours d'eau / plans d'eau"), self.water_combo)
        self.threshold_spins = []
        labels = (self.tr("Très élevé jusqu'à"), self.tr("Élevé jusqu'à"),
                  self.tr("Modéré jusqu'à"))
        for label, value in zip(labels, DEFAULT_THRESHOLDS):
            spin = QDoubleSpinBox(page)
            spin.setRange(0.1, 100)
            spin.setDecimals(1)
            spin.setSuffix(self.tr(" m au-dessus de l'eau"))
            spin.setValue(value)
            form.addRow(label, spin)
            self.threshold_spins.append(spin)
        self.distance_spin = QDoubleSpinBox(page)
        self.distance_spin.setRange(100, 50_000)
        self.distance_spin.setDecimals(0)
        self.distance_spin.setSingleStep(500)
        self.distance_spin.setSuffix(" m")
        self.distance_spin.setValue(DEFAULT_MAX_DISTANCE)
        form.addRow(self.tr("Distance maximale à l'eau"), self.distance_spin)
        self.method_combo = QComboBox(page)
        self.method_combo.addItem(self.tr("Eau la plus proche (rapide)"), "distance")
        self.method_combo.addItem(self.tr("Suivre l'écoulement (sens de la pente)"), "flow")
        self.method_combo.setToolTip(self.tr(
            "« Suivre l'écoulement » : la hauteur est mesurée au-dessus du cours d'eau où "
            "l'eau de pluie arrive vraiment (méthode HAND). Plus juste quand deux vallées "
            "sont proches, mais plus lent et limité aux MNT de taille moyenne."))
        form.addRow(self.tr("Méthode"), self.method_combo)
        path_row = QHBoxLayout()
        self.output_edit = QLineEdit(page)
        browse = QPushButton(self.tr("…"), page)
        browse.setMaximumWidth(32)
        browse.clicked.connect(self.browse_output)
        path_row.addWidget(self.output_edit)
        path_row.addWidget(browse)
        form.addRow(self.tr("Fichier résultat (GeoTIFF)"), path_row)
        layout.addLayout(form)
        buttons = QHBoxLayout()
        self.run_button = QPushButton(self.tr("Calculer"), page)
        self.run_button.clicked.connect(self.run_zones)
        self.progress_bar = QProgressBar(page)
        self.progress_bar.hide()
        buttons.addWidget(self.run_button)
        buttons.addWidget(self.progress_bar, 1)
        layout.addLayout(buttons)
        layout.addStretch(1)
        return page

    def _exposure_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        intro = QLabel(self.tr(
            "Classe de risque de chaque élément (école, parcelle, route…) : sous le point, "
            "ou la plus grave le long de la ligne ou dans le polygone."), page)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.elements_combo = LayerComboBox(self.project, page)
        self.flood_combo = LayerComboBox(self.project, page)
        form.addRow(self.tr("Éléments"), self.elements_combo)
        form.addRow(self.tr("Zones inondables"), self.flood_combo)
        layout.addLayout(form)
        self.exposure_button = QPushButton(self.tr("Évaluer l'exposition"), page)
        self.exposure_button.clicked.connect(self.run_exposure)
        layout.addWidget(self.exposure_button, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------
    def refresh_layers(self) -> None:
        """Remplit les listes avec les couches du projet."""
        layers = list(self.project.mapLayers().values())
        rasters = [l for l in layers if isinstance(l, QgsRasterLayer) and not is_basemap(l)]
        vectors = [l for l in layers if isinstance(l, QgsVectorLayer) and l.isSpatial()]
        water = [l for l in vectors
                 if l.geometryType() in (Qgis.GeometryType.Line, Qgis.GeometryType.Polygon)]
        for combo, items in ((self.dem_combo, [l for l in rasters if not is_flood_layer(l)]),
                             (self.water_combo, water), (self.elements_combo, vectors),
                             (self.flood_combo, [l for l in rasters if is_flood_layer(l)])):
            combo.set_layers(items)
        if not self.output_edit.text():
            directory = os.path.dirname(self.project.fileName()) or \
                QgsSettings().value(LAST_DIRECTORY_KEY, os.path.expanduser("~"))
            self.output_edit.setText(os.path.join(directory, "zones_inondables.tif"))

    def browse_output(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Fichier résultat"),
                                              self.output_edit.text(), "GeoTIFF (*.tif)")
        if path:
            self.output_edit.setText(path)

    def settings(self) -> FloodSettings:
        return FloodSettings(tuple(spin.value() for spin in self.threshold_spins),
                             self.distance_spin.value(), self.method_combo.currentData())

    def _set_status(self, text: str, color: str = "#303030") -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet(f"color: {color};")

    def show_table(self, headers: list, rows: list) -> None:
        self.table.clear()
        self.table.setColumnCount(len(headers))
        self.table.setRowCount(len(rows))
        self.table.setHorizontalHeaderLabels(headers)
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                item = QTableWidgetItem(format_value(value))
                if isinstance(value, (int, float)):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight
                                          | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, c, item)
        self.table.resizeColumnsToContents()
        self.table.show()

    def table_text(self) -> str:
        lines = ["\t".join(self.table.horizontalHeaderItem(c).text()
                           for c in range(self.table.columnCount()))]
        for r in range(self.table.rowCount()):
            lines.append("\t".join(self.table.item(r, c).text()
                                   for c in range(self.table.columnCount())))
        return "\n".join(lines)

    # ------------------------------------------------------------------
    def is_running(self) -> bool:
        return self.thread is not None and self.thread.isRunning()

    def run_zones(self) -> bool:
        if self.is_running():
            return False
        try:
            flood_input = prepare(self.dem_combo.layer(), self.water_combo.layer(),
                                  self.output_edit.text().strip(), self.settings(), self.project)
        except FloodError as error:
            self._set_status("✖ " + str(error), "#b00020")
            return False
        # Le fichier va être remplacé : on retire d'abord une couche qui le lit.
        for layer in list(self.project.mapLayers().values()):
            if os.path.normcase(layer.source()) == os.path.normcase(flood_input.output_path):
                self.project.removeMapLayer(layer.id())
        self._set_status(self.tr("Calcul en cours…"))
        self.run_button.setEnabled(False)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.thread = _ComputeThread(flood_input, self)
        self.thread.progress.connect(lambda value: self.progress_bar.setValue(int(value)))
        self.thread.finished.connect(self._zones_done)
        self.thread.start()
        return True

    def _zones_done(self) -> None:
        self.run_button.setEnabled(True)
        self.progress_bar.hide()
        thread = self.thread
        if thread.error is not None:
            self._set_status("✖ " + str(thread.error), "#b00020")
            return
        try:
            layer = load_result(thread.result,
                                self.tr("Zones inondables — {0}").format(
                                    thread.flood_input.name))
        except FloodError as error:
            self._set_status("✖ " + str(error), "#b00020")
            return
        self.show_table(*thread.result.table())
        notes = " ".join(thread.result.notes)
        message = self.tr("✔ Zones inondables enregistrées dans « {0} ».").format(
            os.path.basename(thread.result.path)) + (" " + notes if notes else "")
        self._set_status(message, "#1b6b3a")
        QgsSettings().setValue(LAST_DIRECTORY_KEY, os.path.dirname(thread.result.path))
        self.layer_ready.emit(layer, message.lstrip("✔ "))
        self.refresh_layers()
        self.flood_combo.set_layer(layer)

    def run_exposure(self) -> bool:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            layer, table = exposure(self.elements_combo.layer(),
                                    self.flood_combo.layer(), self.project)
        except FloodError as error:
            self._set_status("✖ " + str(error), "#b00020")
            return False
        finally:
            QApplication.restoreOverrideCursor()
        self.show_table(*table)
        message = self.tr("« {0} » ajoutée à la carte.").format(layer.name())
        self._set_status("✔ " + message, "#1b6b3a")
        self.layer_ready.emit(layer, message)
        return True

    def wait(self) -> None:
        """Attend la fin d'un calcul (fermeture, tests)."""
        if self.thread is not None:
            self.thread.wait()
