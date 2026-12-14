"""Dialogue « Hydrologie » : cours d'eau et bassins versants calculés depuis un MNT.

Deux onglets :

- **Cours d'eau** : réseau des cellules qui drainent plus qu'un seuil (km²),
  avec l'ordre de Strahler ; en option, la surface drainée et le sens de
  l'écoulement en rasters ;
- **Bassins versants** : depuis des exutoires cliqués sur la carte ou lus dans
  une couche de points, ou tous les grands bassins du MNT.

Le calcul tourne dans un fil à part (``QThread``) : l'interface reste fluide et
une barre de progression avance. Cliquer des exutoires : le dialogue demande à
la fenêtre principale d'activer l'outil « point » (signal ``pick_requested``) ;
chaque clic revient par ``add_outlet``.
"""

import os

from qgis.core import Qgis, QgsCoordinateReferenceSystem, QgsPointXY, QgsSettings, QgsVectorLayer
from qgis.PyQt.QtCore import QThread, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from cafoui.core.hydrology import (
    DEFAULT_SNAP_DISTANCE,
    DEFAULT_THRESHOLD_KM2,
    HydrologyError,
    compute,
    load_result,
    outlets_from_layer,
    outlets_from_points,
    prepare,
)
from cafoui.core.relief import dem_candidates
from cafoui.ui.widgets import LayerComboBox

LAST_DIRECTORY_KEY = "cafoui/lastDataDirectory"
TASKS = ("streams", "basins")
OUTPUT_NAMES = {"streams": "cours_eau.gpkg", "basins": "bassins_versants.gpkg"}
# Source des exutoires (onglet Bassins versants)
SOURCES = ("clicks", "layer", "auto")


class _ComputeThread(QThread):
    """Le calcul (numpy et GDAL) tourne à part : l'interface reste fluide."""

    progress = pyqtSignal(float)

    def __init__(self, hydro_input, parent=None):
        super().__init__(parent)
        self.hydro_input = hydro_input
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = compute(self.hydro_input, self.progress.emit)
        except HydrologyError as error:
            self.error = error
        except MemoryError:
            self.error = HydrologyError(self.tr("Mémoire insuffisante : découpez le MNT sur "
                                                "une zone plus petite."))
        except Exception as error:  # message lisible plutôt qu'un plantage
            self.error = HydrologyError(str(error))


class HydrologyDialog(QDialog):
    """Émet ``layers_ready(couches, message)`` quand un résultat est prêt."""

    layers_ready = pyqtSignal(list, str)
    pick_requested = pyqtSignal(bool)        # True : activer le clic des exutoires
    outlets_changed = pyqtSignal(list)       # points cliqués (SCR de la carte)

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.thread = None
        self.clicked = []                    # [(QgsPointXY, SCR)]
        self.setWindowTitle(self.tr("Hydrologie"))
        self.setMinimumWidth(520)

        intro = QLabel(self.tr("À partir d'un modèle numérique de terrain (MNT) : CGIS "
                               "comble les cuvettes, suit la plus forte pente de cellule en "
                               "cellule, puis compte la surface drainée en chaque lieu."), self)
        intro.setWordWrap(True)
        self.dem_combo = LayerComboBox(project, self)
        self.threshold_spin = QDoubleSpinBox(self)
        self.threshold_spin.setRange(0.001, 10_000)
        self.threshold_spin.setDecimals(3)
        self.threshold_spin.setValue(DEFAULT_THRESHOLD_KM2)
        self.threshold_spin.setSuffix(" km²")
        self.threshold_spin.setToolTip(self.tr(
            "Un cours d'eau commence là où la surface drainée dépasse ce seuil. Plus il est "
            "petit, plus le réseau est dense."))
        form = QFormLayout()
        form.addRow(self.tr("MNT :"), self.dem_combo)
        form.addRow(self.tr("Surface drainée minimale :"), self.threshold_spin)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._streams_page(), self.tr("Cours d'eau"))
        self.tabs.addTab(self._basins_page(), self.tr("Bassins versants"))

        self.output_edit = QLineEdit(self)
        browse = QPushButton(self.tr("…"), self)
        browse.setMaximumWidth(32)
        browse.clicked.connect(self.browse_output)
        output_row = QHBoxLayout()
        output_row.addWidget(self.output_edit)
        output_row.addWidget(browse)
        output_form = QFormLayout()
        output_form.addRow(self.tr("Fichier résultat :"), output_row)

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)
        self.progress_bar = QProgressBar(self)
        self.progress_bar.hide()
        self.run_button = QPushButton(self.tr("Calculer"), self)
        self.run_button.setDefault(True)
        self.run_button.clicked.connect(self.run)
        close_button = QPushButton(self.tr("Fermer"), self)
        close_button.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addWidget(self.progress_bar, 1)
        buttons.addStretch(0)
        buttons.addWidget(self.run_button)
        buttons.addWidget(close_button)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addWidget(self.tabs)
        layout.addLayout(output_form)
        layout.addWidget(self.status_label)
        layout.addLayout(buttons)

        self.tabs.currentChanged.connect(self._on_task_changed)
        self.points_combo.currentIndexChanged.connect(self._fill_name_fields)
        self.refresh_layers()
        self._on_task_changed()
        self._on_source_changed()

    # ------------------------------------------------------------------
    def _streams_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        hint = QLabel(self.tr("Lignes du réseau, avec l'ordre de Strahler (1 = ruisseau de "
                              "tête ; deux cours d'ordre n qui se rejoignent font un cours "
                              "d'ordre n + 1) et la surface drainée."), page)
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #606060;")
        self.accumulation_check = QCheckBox(self.tr("Ajouter aussi la surface drainée "
                                                    "(raster)"), page)
        self.direction_check = QCheckBox(self.tr("Ajouter aussi le sens de l'écoulement "
                                                 "(raster)"), page)
        layout.addWidget(hint)
        layout.addWidget(self.accumulation_check)
        layout.addWidget(self.direction_check)
        layout.addStretch(1)
        return page

    def _basins_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        self.source_group = QButtonGroup(page)
        self.clicks_radio = QRadioButton(self.tr("Exutoires cliqués sur la carte"), page)
        self.layer_radio = QRadioButton(self.tr("Exutoires d'une couche de points"), page)
        self.auto_radio = QRadioButton(self.tr("Tous les grands bassins du MNT"), page)
        self.auto_radio.setToolTip(self.tr("Un bassin pour chaque cours d'eau qui sort du MNT "
                                           "en drainant plus que la surface minimale."))
        for position, radio in enumerate((self.clicks_radio, self.layer_radio,
                                          self.auto_radio)):
            self.source_group.addButton(radio, position)
        self.clicks_radio.setChecked(True)

        self.pick_button = QPushButton(self.tr("Cliquer sur la carte"), page)
        self.pick_button.setCheckable(True)
        self.pick_button.setToolTip(self.tr("Cliquez à l'endroit où l'eau sort du bassin "
                                            "(sur le cours d'eau ou tout près)."))
        self.pick_button.toggled.connect(self.pick_requested.emit)
        self.clear_button = QPushButton(self.tr("Effacer"), page)
        self.clear_button.clicked.connect(self.clear_outlets)
        self.clicked_label = QLabel(page)
        clicks_row = QHBoxLayout()
        clicks_row.setContentsMargins(20, 0, 0, 0)
        clicks_row.addWidget(self.pick_button)
        clicks_row.addWidget(self.clear_button)
        clicks_row.addWidget(self.clicked_label, 1)

        self.points_combo = LayerComboBox(self.project, page)
        self.name_combo = QComboBox(page)
        self.selected_check = QCheckBox(self.tr("Points sélectionnés seulement"), page)
        layer_form = QFormLayout()
        layer_form.setContentsMargins(20, 0, 0, 0)
        layer_form.addRow(self.tr("Couche :"), self.points_combo)
        layer_form.addRow(self.tr("Nom du bassin :"), self.name_combo)
        layer_form.addRow(self.selected_check)

        self.snap_spin = QDoubleSpinBox(page)
        self.snap_spin.setRange(0, 5000)
        self.snap_spin.setDecimals(0)
        self.snap_spin.setSingleStep(50)
        self.snap_spin.setSuffix(" m")
        self.snap_spin.setValue(DEFAULT_SNAP_DISTANCE)
        self.snap_spin.setToolTip(self.tr("Chaque exutoire est déplacé, dans ce rayon, sur la "
                                          "cellule qui draine le plus : le cours d'eau."))
        snap_form = QFormLayout()
        snap_form.addRow(self.tr("Accrochage au cours d'eau :"), self.snap_spin)

        layout.addWidget(self.clicks_radio)
        layout.addLayout(clicks_row)
        layout.addWidget(self.layer_radio)
        layout.addLayout(layer_form)
        layout.addWidget(self.auto_radio)
        layout.addLayout(snap_form)
        layout.addStretch(1)
        self.source_group.buttonToggled.connect(lambda *_args: self._on_source_changed())
        self._update_clicked_label()
        return page

    # ------------------------------------------------------------------
    def task(self) -> str:
        return TASKS[self.tabs.currentIndex()]

    def set_task(self, task: str) -> None:
        self.tabs.setCurrentIndex(TASKS.index(task))

    def source(self) -> str:
        return SOURCES[max(0, self.source_group.checkedId())]

    def set_source(self, source: str) -> None:
        self.source_group.button(SOURCES.index(source)).setChecked(True)

    def refresh_layers(self) -> None:
        self.dem_combo.set_layers(dem_candidates(self.project))
        points = [layer for layer in self.project.layerTreeRoot().layerOrder()
                  if isinstance(layer, QgsVectorLayer) and layer.isValid()
                  and layer.geometryType() == Qgis.GeometryType.Point]
        self.points_combo.set_layers(points)
        self._fill_name_fields()

    def _fill_name_fields(self, *_args) -> None:
        current = self.name_combo.currentData()
        self.name_combo.clear()
        self.name_combo.addItem(self.tr("(numéro)"), "")
        layer = self.points_combo.layer()
        if layer is not None:
            for field in layer.fields():
                self.name_combo.addItem(field.name(), field.name())
        index = self.name_combo.findData(current)
        self.name_combo.setCurrentIndex(max(0, index))

    def _default_directory(self) -> str:
        return os.path.dirname(self.project.fileName()) or \
            QgsSettings().value(LAST_DIRECTORY_KEY, os.path.expanduser("~"))

    def _on_task_changed(self, *_args) -> None:
        """Change le nom du fichier proposé (cours d'eau ou bassins)."""
        current = self.output_edit.text()
        folder = os.path.dirname(current) if current else self._default_directory()
        self.output_edit.setText(os.path.join(folder, OUTPUT_NAMES[self.task()]))
        if self.task() != "basins" and self.pick_button.isChecked():
            self.pick_button.setChecked(False)
        self.status_label.clear()

    def _on_source_changed(self) -> None:
        source = self.source()
        for widget in (self.pick_button, self.clear_button, self.clicked_label):
            widget.setEnabled(source == "clicks")
        for widget in (self.points_combo, self.name_combo, self.selected_check):
            widget.setEnabled(source == "layer")
        self.snap_spin.setEnabled(source != "auto")
        if source != "clicks" and self.pick_button.isChecked():
            self.pick_button.setChecked(False)

    def browse_output(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Fichier résultat"),
                                              self.output_edit.text(), "GeoPackage (*.gpkg)")
        if path:
            self.output_edit.setText(path)

    # ------------------------------------------------------------------
    # Exutoires cliqués
    # ------------------------------------------------------------------
    def add_outlet(self, point: QgsPointXY, crs: QgsCoordinateReferenceSystem) -> None:
        self.clicked.append((QgsPointXY(point), crs))
        self._update_clicked_label()
        self.outlets_changed.emit([p for p, _crs in self.clicked])

    def clear_outlets(self) -> None:
        self.clicked = []
        self._update_clicked_label()
        self.outlets_changed.emit([])

    def _update_clicked_label(self) -> None:
        count = len(self.clicked)
        self.clicked_label.setText(self.tr("Aucun point") if not count else
                                   self.tr("{0} point(s)").format(count))

    def outlets(self, dem) -> list:
        """Exutoires selon la source choisie (vide : grands bassins automatiques)."""
        source = self.source()
        if source == "auto":
            return []
        if source == "layer":
            layer = self.points_combo.layer()
            if layer is None:
                raise HydrologyError(self.tr("Ajoutez d'abord une couche de points (les "
                                             "exutoires) à la carte."))
            return outlets_from_layer(layer, dem, self.name_combo.currentData(),
                                      self.selected_check.isChecked(), self.project)
        if not self.clicked:
            raise HydrologyError(self.tr("Cliquez d'abord au moins un exutoire sur la carte "
                                         "(bouton « Cliquer sur la carte »)."))
        outlets = []
        for number, (point, crs) in enumerate(self.clicked, start=1):
            outlets += outlets_from_points([(point, self.tr("Bassin {0}").format(number))],
                                           crs, dem, self.project)
        return outlets

    # ------------------------------------------------------------------
    # Calcul
    # ------------------------------------------------------------------
    def is_running(self) -> bool:
        return self.thread is not None and self.thread.isRunning()

    def prepare_input(self):
        dem = self.dem_combo.layer()
        if dem is None:
            raise HydrologyError(self.tr("Ajoutez d'abord un MNT (raster des altitudes) à la "
                                         "carte."))
        path = self.output_edit.text().strip()
        task = self.task()
        base = os.path.splitext(path)[0] if path else ""
        accumulation = base + "_surface_drainee.tif" \
            if task == "streams" and self.accumulation_check.isChecked() and base else ""
        direction = base + "_sens_ecoulement.tif" \
            if task == "streams" and self.direction_check.isChecked() and base else ""
        outlets = self.outlets(dem) if task == "basins" else []
        return prepare(dem, path, task, self.threshold_spin.value(), outlets,
                       self.snap_spin.value(), accumulation, direction)

    def run(self) -> bool:
        if self.is_running():
            return False
        self.status_label.setStyleSheet("")
        try:
            hydro_input = self.prepare_input()
        except HydrologyError as error:
            self._set_status("✖ " + str(error), "#b00020")
            return False
        # Les fichiers vont être remplacés : on retire d'abord les couches qui les lisent.
        targets = {os.path.normcase(path) for path in (hydro_input.output_path,
                                                       hydro_input.accumulation_path,
                                                       hydro_input.direction_path) if path}
        for layer in list(self.project.mapLayers().values()):
            if os.path.normcase(layer.source().split("|")[0]) in targets:
                self.project.removeMapLayer(layer.id())
        self.pick_button.setChecked(False)
        self._set_status(self.tr("Calcul en cours…"))
        self.run_button.setEnabled(False)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.thread = _ComputeThread(hydro_input, self)
        self.thread.progress.connect(lambda value: self.progress_bar.setValue(int(value)))
        self.thread.finished.connect(self._done)
        self.thread.start()
        return True

    def _done(self) -> None:
        self.run_button.setEnabled(True)
        self.progress_bar.hide()
        thread = self.thread
        if thread.error is not None:
            self._set_status("✖ " + str(thread.error), "#b00020")
            return
        try:
            layers = load_result(thread.result, thread.hydro_input.name)
        except HydrologyError as error:
            self._set_status("✖ " + str(error), "#b00020")
            return
        message = thread.result.message()
        self._set_status("✔ " + message, "#1b6b3a")
        QgsSettings().setValue(LAST_DIRECTORY_KEY, os.path.dirname(thread.result.path))
        self.layers_ready.emit(layers, message)

    def _set_status(self, text: str, color: str = "#303030") -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet(f"color: {color};")

    def wait(self) -> None:
        """Attend la fin d'un calcul (fermeture, tests)."""
        if self.thread is not None:
            self.thread.wait()

    def closeEvent(self, event) -> None:
        self.pick_button.setChecked(False)
        super().closeEvent(event)
