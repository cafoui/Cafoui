"""Dialogue « OpenStreetMap hors ligne » (module 23).

On choisit un extrait OpenStreetMap déjà téléchargé (``.osm.pbf``), les thèmes
(routes, écoles, centres de santé…) et la zone (une commune, l'emprise de la
carte, des polygones). La lecture tourne dans un fil à part (``QThread``) : un
extrait du Bénin entier prend une à deux minutes, et l'interface reste fluide
pendant ce temps (barre de progression, bouton « Annuler »)."""

import os

from qgis.core import Qgis, QgsSettings, QgsVectorLayer
from qgis.PyQt.QtCore import QThread, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
)

from cafoui.core.benin import communes, normalize
from cafoui.core.osm import (
    DEFAULT_THEMES,
    SOURCE_SETTING,
    THEMES,
    OsmError,
    extract,
    last_source,
    load_result,
    remember_source,
    theme_title,
    zone_from_commune,
    zone_from_extent,
    zone_from_layer,
)
from cafoui.ui.widgets import LayerComboBox

SOURCE_KEY = SOURCE_SETTING                     # dernier extrait choisi
LAST_DIRECTORY_KEY = "cafoui/lastDataDirectory"
ZONES = ("all", "commune", "extent", "layer")


class _ExtractThread(QThread):
    """Lecture de l'extrait dans un fil à part."""

    progress = pyqtSignal(int)

    def __init__(self, source, output, themes, zone, parent=None):
        super().__init__(parent)
        self.arguments = (source, output, themes, zone)
        self.cancel_requested = False
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = extract(*self.arguments, progress=self.progress.emit,
                                  cancelled=lambda: self.cancel_requested)
        except OsmError as error:
            self.error = error
        except MemoryError:
            self.error = OsmError(self.tr("Mémoire insuffisante : choisissez une zone plus "
                                          "petite ou moins de thèmes."))
        except Exception as error:  # message lisible plutôt qu'un plantage
            self.error = OsmError(str(error))


class OsmDialog(QDialog):
    """Émet ``layers_ready(couches, message)`` quand l'extraction est finie.

    ``extent_provider()`` rend l'emprise de la carte : (QgsRectangle, SCR)."""

    layers_ready = pyqtSignal(list, str)

    def __init__(self, project, extent_provider=None, parent=None):
        super().__init__(parent)
        self.project = project
        self.extent_provider = extent_provider
        self.thread = None
        self.setWindowTitle(self.tr("OpenStreetMap hors ligne"))
        self.setMinimumWidth(560)

        intro = QLabel(self.tr(
            "Extraire des couches d'un fichier OpenStreetMap déjà téléchargé (.osm.pbf, par "
            "exemple l'extrait du Bénin de Geofabrik), sans Internet."), self)
        intro.setWordWrap(True)

        self.source_edit = QLineEdit(self)
        self.source_edit.setPlaceholderText(self.tr("benin-latest.osm.pbf"))
        self.source_edit.setText(last_source())
        browse_source = QPushButton(self.tr("…"), self)
        browse_source.setMaximumWidth(32)
        browse_source.clicked.connect(self.browse_source)
        source_row = QHBoxLayout()
        source_row.addWidget(self.source_edit)
        source_row.addWidget(browse_source)

        # Thèmes
        themes_box = QGroupBox(self.tr("Thèmes"), self)
        grid = QGridLayout(themes_box)
        self.theme_checks = {}
        for position, key in enumerate(THEMES):
            check = QCheckBox(theme_title(key), themes_box)
            check.setChecked(key in DEFAULT_THEMES)
            self.theme_checks[key] = check
            grid.addWidget(check, position // 4, position % 4)
        self.theme_checks["batiments"].setToolTip(self.tr(
            "Très nombreux : choisissez plutôt une commune qu'un département entier."))

        # Zone
        zone_box = QGroupBox(self.tr("Zone"), self)
        zone_grid = QGridLayout(zone_box)
        self.zone_group = QButtonGroup(self)
        self.zone_radios = {}
        labels = {"all": self.tr("Tout le fichier"), "commune": self.tr("Une commune :"),
                  "extent": self.tr("Emprise de la carte"),
                  "layer": self.tr("Polygones de la couche :")}
        for key in ZONES:
            radio = QRadioButton(labels[key], zone_box)
            self.zone_group.addButton(radio)
            self.zone_radios[key] = radio
        self.commune_combo = QComboBox(zone_box)
        self.commune_combo.setEditable(True)
        for commune in communes():
            self.commune_combo.addItem(commune.name)
        self.zone_layer_combo = LayerComboBox(project, zone_box)
        self.zone_selected_check = QCheckBox(self.tr("Entités sélectionnées seulement"),
                                             zone_box)
        zone_grid.addWidget(self.zone_radios["all"], 0, 0)
        zone_grid.addWidget(self.zone_radios["extent"], 0, 1)
        zone_grid.addWidget(self.zone_radios["commune"], 1, 0)
        zone_grid.addWidget(self.commune_combo, 1, 1)
        zone_grid.addWidget(self.zone_radios["layer"], 2, 0)
        zone_grid.addWidget(self.zone_layer_combo, 2, 1)
        zone_grid.addWidget(self.zone_selected_check, 3, 1)
        self.zone_radios["commune"].setChecked(True)

        self.output_edit = QLineEdit(self)
        browse_output = QPushButton(self.tr("…"), self)
        browse_output.setMaximumWidth(32)
        browse_output.clicked.connect(self.browse_output)
        output_row = QHBoxLayout()
        output_row.addWidget(self.output_edit)
        output_row.addWidget(browse_output)

        form = QFormLayout()
        form.addRow(self.tr("Extrait OSM :"), source_row)
        form.addRow(self.tr("Enregistrer dans :"), output_row)

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)
        self.progress_bar = QProgressBar(self)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.hide()
        self.run_button = QPushButton(self.tr("Extraire"), self)
        self.run_button.setDefault(True)
        self.run_button.clicked.connect(self.run)
        self.cancel_button = QPushButton(self.tr("Annuler"), self)
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.hide()
        close_button = QPushButton(self.tr("Fermer"), self)
        close_button.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addWidget(self.progress_bar, 1)
        buttons.addStretch(0)
        buttons.addWidget(self.run_button)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(close_button)
        credit = QLabel(self.tr("Données © les contributeurs d'OpenStreetMap, licence ODbL : "
                                "citez-les sur vos cartes."), self)
        credit.setWordWrap(True)
        credit.setStyleSheet("color: #606060;")

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addWidget(themes_box)
        layout.addWidget(zone_box)
        layout.addWidget(credit)
        layout.addWidget(self.status_label)
        layout.addLayout(buttons)

        self.zone_group.buttonToggled.connect(lambda *_args: self._on_zone_changed())
        self.commune_combo.currentTextChanged.connect(lambda *_args: self._propose_output())
        self.refresh_layers()
        self._on_zone_changed()
        self._fit()

    def _fit(self) -> None:
        """Hauteur suffisante pour tout montrer. Qt limite sinon une fenêtre aux 2/3 de
        l'écran (512 px sur un portable en 1366 × 768) et écrase les cadres."""
        needed = self.sizeHint().height()
        if self.height() < needed:
            self.resize(self.width(), needed)

    # ------------------------------------------------------------------
    # Choix
    # ------------------------------------------------------------------
    def refresh_layers(self) -> None:
        polygons = [layer for layer in self.project.layerTreeRoot().layerOrder()
                    if isinstance(layer, QgsVectorLayer) and layer.isValid()
                    and layer.geometryType() == Qgis.GeometryType.Polygon]
        self.zone_layer_combo.set_layers(polygons)
        self.zone_radios["layer"].setEnabled(bool(polygons))
        if not polygons and self.zone() == "layer":
            self.zone_radios["commune"].setChecked(True)

    def zone(self) -> str:
        return next(key for key, radio in self.zone_radios.items() if radio.isChecked())

    def set_zone(self, key: str, commune: str = "") -> None:
        self.zone_radios[key].setChecked(True)
        if commune:
            self.commune_combo.setCurrentText(commune)

    def themes(self) -> list:
        return [key for key, check in self.theme_checks.items() if check.isChecked()]

    def set_themes(self, keys) -> None:
        for key, check in self.theme_checks.items():
            check.setChecked(key in keys)

    def _on_zone_changed(self) -> None:
        zone = self.zone()
        self.commune_combo.setEnabled(zone == "commune")
        self.zone_layer_combo.setEnabled(zone == "layer")
        self.zone_selected_check.setEnabled(zone == "layer")
        self._propose_output()

    def _default_directory(self) -> str:
        return os.path.dirname(self.project.fileName()) or \
            QgsSettings().value(LAST_DIRECTORY_KEY, os.path.expanduser("~"))

    def _propose_output(self) -> None:
        """Nom proposé : osm_<commune>.gpkg, dans le dossier du résultat précédent."""
        current = self.output_edit.text()
        folder = os.path.dirname(current) if current else self._default_directory()
        suffix = "_" + normalize(self.commune_combo.currentText()).replace(" ", "_") \
            if self.zone() == "commune" and self.commune_combo.currentText() else ""
        self.output_edit.setText(os.path.join(folder, f"osm{suffix}.gpkg"))

    def browse_source(self) -> None:
        start = self.source_edit.text() or self._default_directory()
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr("Extrait OpenStreetMap"), start,
            self.tr("OpenStreetMap (*.osm.pbf *.pbf *.osm)"))
        if path:
            self.source_edit.setText(path)

    def browse_output(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Fichier résultat"),
                                              self.output_edit.text(), "GeoPackage (*.gpkg)")
        if path:
            self.output_edit.setText(path)

    def zone_geometry(self):
        """Zone d'extraction en EPSG:4326 (None = tout le fichier) ; lève ``OsmError``."""
        zone = self.zone()
        if zone == "commune":
            return zone_from_commune(self.commune_combo.currentText())
        if zone == "extent":
            if self.extent_provider is None:
                raise OsmError(self.tr("L'emprise de la carte n'est pas disponible."))
            extent, crs = self.extent_provider()
            return zone_from_extent(extent, crs, self.project)
        if zone == "layer":
            layer = self.zone_layer_combo.layer()
            if layer is None:
                raise OsmError(self.tr("Choisissez une couche de polygones."))
            return zone_from_layer(layer, self.zone_selected_check.isChecked(), self.project)
        return None

    # ------------------------------------------------------------------
    # Extraction
    # ------------------------------------------------------------------
    def is_running(self) -> bool:
        return self.thread is not None and self.thread.isRunning()

    def run(self) -> bool:
        if self.is_running():
            return False
        source = self.source_edit.text().strip()
        output = self.output_edit.text().strip()
        try:
            if not source:
                raise OsmError(self.tr("Choisissez d'abord l'extrait OpenStreetMap (.osm.pbf)."))
            if not output:
                raise OsmError(self.tr("Indiquez le fichier résultat (.gpkg)."))
            if not output.lower().endswith(".gpkg"):
                output += ".gpkg"
                self.output_edit.setText(output)
            if not self.themes():
                raise OsmError(self.tr("Choisissez au moins un thème."))
            zone = self.zone_geometry()
        except OsmError as error:
            self._set_status("✖ " + str(error), "#b00020")
            return False
        # Le fichier va être remplacé : on retire d'abord les couches qui le lisent.
        target = os.path.normcase(os.path.abspath(output))
        for layer in list(self.project.mapLayers().values()):
            if os.path.normcase(os.path.abspath(layer.source().split("|")[0])) == target:
                self.project.removeMapLayer(layer.id())
        remember_source(source)
        self._set_status(self.tr("Lecture de l'extrait…"))
        self.run_button.setEnabled(False)
        self.cancel_button.show()
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.thread = _ExtractThread(source, output, self.themes(), zone, self)
        self.thread.progress.connect(self.progress_bar.setValue)
        self.thread.finished.connect(self._done)
        self.thread.start()
        return True

    def cancel(self) -> None:
        if self.is_running():
            self.thread.cancel_requested = True
            self._set_status(self.tr("Annulation…"))

    def _done(self) -> None:
        self.run_button.setEnabled(True)
        self.cancel_button.hide()
        self.progress_bar.hide()
        thread = self.thread
        if thread.error is not None:
            self._set_status("✖ " + str(thread.error), "#b00020")
            return
        try:
            layers = load_result(thread.result)
        except OsmError as error:
            self._set_status("✖ " + str(error), "#b00020")
            return
        message = thread.result.message()
        self._set_status(("✔ " if layers else "") + message,
                         "#1b6b3a" if layers else "#8a5a00")
        QgsSettings().setValue(LAST_DIRECTORY_KEY, os.path.dirname(thread.result.path))
        if layers:
            self.layers_ready.emit(layers, message)

    def wait(self) -> None:
        """Attend la fin de l'extraction (fermeture, tests)."""
        if self.thread is not None:
            self.thread.wait()

    def _set_status(self, text: str, color: str = "#303030") -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet(f"color: {color};")
        self._fit()                 # un message sur plusieurs lignes agrandit le dialogue

    def closeEvent(self, event) -> None:
        self.cancel()
        super().closeEvent(event)
