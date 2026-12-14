"""Dialogue « Rasters » (module 20) : statistiques zonales, calculatrice, NDVI,
reclassification et découpe.

Un onglet par outil ; « Calculer » lance l'outil de l'onglet affiché. Les
rasters produits sont écrits en GeoTIFF ; les statistiques zonales donnent une
couche temporaire (copie des zones avec de nouveaux champs).
"""

import os

from qgis.core import Qgis, QgsRasterLayer, QgsSettings, QgsVectorLayer
from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from cafoui.core import raster
from cafoui.core.i18n import tr
from cafoui.core.layers import is_basemap
from cafoui.core.raster import RasterError, Rule
from cafoui.ui.editing import busy
from cafoui.ui.widgets import LayerComboBox

LAST_DIRECTORY_KEY = "cafoui/lastDataDirectory"
TABS = ("zonal", "calculator", "ndvi", "reclassify", "clip")
OUTPUT_NAMES = {"calculator": "calcul", "ndvi": "ndvi", "reclassify": "reclasse",
                "clip": "decoupe"}


def raster_layers(project) -> list:
    """Rasters lisibles par GDAL (pas les fonds de carte), dans l'ordre du panneau Contenu."""
    return [layer for layer in project.layerTreeRoot().layerOrder()
            if isinstance(layer, QgsRasterLayer) and layer.isValid()
            and layer.providerType() == "gdal" and not is_basemap(layer)]


def polygon_layers(project) -> list:
    return [layer for layer in project.layerTreeRoot().layerOrder()
            if isinstance(layer, QgsVectorLayer) and layer.isValid()
            and layer.geometryType() == Qgis.GeometryType.Polygon]


def _parse_number(text: str):
    """« 12,5 » ou « 12.5 » → 12.5 ; vide → ``None`` ; sinon ``ValueError``."""
    text = "".join((text or "").split()).replace("\u202f", "").replace(",", ".")
    return float(text) if text else None


class BandComboBox(QComboBox):
    """Bandes du raster choisi dans ``layer_combo``."""

    def __init__(self, layer_combo: LayerComboBox, parent=None):
        super().__init__(parent)
        self.layer_combo = layer_combo
        layer_combo.currentIndexChanged.connect(self.refresh)

    def refresh(self) -> None:
        current = self.currentData()
        self.clear()
        layer = self.layer_combo.layer()
        if layer is not None:
            for band in range(1, layer.bandCount() + 1):
                self.addItem(raster.band_label(layer, band), band)
        self.set_band(current or 1)

    def set_band(self, band: int) -> None:
        index = self.findData(band)
        if index >= 0:
            self.setCurrentIndex(index)

    def band(self) -> int:
        return self.currentData() or 1


class RasterDialog(QDialog):
    """Émet ``layer_ready(couche, message, temporaire)`` quand le résultat est prêt."""

    layer_ready = pyqtSignal(object, str, bool)

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.setWindowTitle(self.tr("Rasters"))
        self.setMinimumWidth(700)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._zonal_page(), self.tr("Statistiques zonales"))
        self.tabs.addTab(self._calculator_page(), self.tr("Calculatrice"))
        self.tabs.addTab(self._ndvi_page(), self.tr("NDVI"))
        self.tabs.addTab(self._reclassify_page(), self.tr("Reclassification"))
        self.tabs.addTab(self._clip_page(), self.tr("Découper"))

        self.output_label = QLabel(self.tr("Fichier résultat :"), self)
        self.output_edit = QLineEdit(self)
        self.browse_button = QPushButton(self.tr("…"), self)
        self.browse_button.setMaximumWidth(32)
        self.browse_button.clicked.connect(self.browse_output)
        output_row = QHBoxLayout()
        output_row.addWidget(self.output_label)
        output_row.addWidget(self.output_edit, 1)
        output_row.addWidget(self.browse_button)

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("color: #b91c1c;")
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Fermer"))
        self.run_button = self.buttons.addButton(self.tr("Calculer"),
                                                 QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.accepted.connect(self.run)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs)
        layout.addLayout(output_row)
        layout.addWidget(self.status_label)
        layout.addWidget(self.buttons)

        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.refresh_layers()
        self._on_tab_changed()

    # ------------------------------------------------------------------
    # Pages
    # ------------------------------------------------------------------
    def _zonal_page(self) -> QWidget:
        page = QWidget(self)
        form = QFormLayout(page)
        intro = QLabel(self.tr("Pour chaque polygone, résume les valeurs du raster qu'il "
                               "recouvre (ex. altitude moyenne par commune, NDVI moyen par "
                               "parcelle). Le résultat est une copie des zones."), page)
        intro.setWordWrap(True)
        form.addRow(intro)
        self.zones_combo = LayerComboBox(self.project, page)
        self.zones_selected_check = QCheckBox(self.tr("Entités sélectionnées seulement"), page)
        self.zonal_raster_combo = LayerComboBox(self.project, page)
        self.zonal_band_combo = BandComboBox(self.zonal_raster_combo, page)
        form.addRow(self.tr("Zones (polygones) :"), self.zones_combo)
        form.addRow("", self.zones_selected_check)
        form.addRow(self.tr("Raster :"), self.zonal_raster_combo)
        form.addRow(self.tr("Bande :"), self.zonal_band_combo)
        grid = QGridLayout()
        self.stat_checks = {}
        for index, stat in enumerate(raster.ZONAL_STATS):
            check = QCheckBox(tr(raster.ZONAL_LABELS[stat]), page)
            check.setChecked(stat in ("mean", "min", "max", "count"))
            self.stat_checks[stat] = check
            grid.addWidget(check, index // 2, index % 2)
        form.addRow(self.tr("Statistiques :"), grid)
        self.prefix_edit = QLineEdit(page)
        self.prefix_edit.setPlaceholderText(self.tr("ex. alt_ (facultatif)"))
        self.prefix_edit.setMaxLength(6)
        form.addRow(self.tr("Préfixe des champs :"), self.prefix_edit)
        return page

    def _calculator_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        hint = QLabel(self.tr('Double-cliquez sur une bande pour l\'insérer. Exemple : '
                              '("image@4" - "image@3") / ("image@4" + "image@3"). '
                              'Une condition donne 1 (vrai) ou 0 (faux) : "mnt@1" > 100.'), page)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.bands_list = QListWidget(page)
        self.bands_list.setMaximumHeight(110)
        self.bands_list.itemDoubleClicked.connect(
            lambda item: self.insert_text(item.text()))
        layout.addWidget(self.bands_list)
        operators = QHBoxLayout()
        for text in ("+", "−", "×", "÷", "^", "(", ")", "<", ">", "=", "ET", "OU"):
            button = QPushButton(text, page)
            button.setMaximumWidth(36)
            value = {"−": " - ", "×": " * ", "÷": " / ", "ET": " ET ", "OU": " OU "}.get(
                text, f" {text} ")
            button.clicked.connect(lambda _c=False, v=value: self.insert_text(v))
            operators.addWidget(button)
        operators.addStretch(1)
        layout.addLayout(operators)
        self.expression_edit = QPlainTextEdit(page)
        self.expression_edit.setMaximumHeight(70)
        self.expression_edit.textChanged.connect(self._check_expression)
        layout.addWidget(self.expression_edit)
        self.expression_label = QLabel(page)
        self.expression_label.setWordWrap(True)
        layout.addWidget(self.expression_label)
        functions = QLabel(self.tr("Fonctions : abs, sqrt, ln, log10, exp, min(a, b), max(a, b), "
                                   "round, floor, ceil. Sans donnée ou division par zéro → "
                                   "cellule sans donnée."), page)
        functions.setWordWrap(True)
        functions.setStyleSheet("color: #606060;")
        layout.addWidget(functions)
        return page

    def _ndvi_page(self) -> QWidget:
        page = QWidget(self)
        form = QFormLayout(page)
        intro = QLabel(self.tr("NDVI = (PIR − Rouge) / (PIR + Rouge), de −1 à 1 : végétation "
                               "dense vers 1, sol nu vers 0, eau en dessous de 0."), page)
        intro.setWordWrap(True)
        form.addRow(intro)
        self.sensor_combo = QComboBox(page)
        for key, (label, _red, _nir) in raster.SENSOR_BANDS.items():
            self.sensor_combo.addItem(tr(label), key)
        self.sensor_combo.addItem(self.tr("Autre (choisir les bandes)"), "")
        self.sensor_combo.currentIndexChanged.connect(self._apply_sensor)
        form.addRow(self.tr("Image :"), self.sensor_combo)
        self.red_combo = LayerComboBox(self.project, page)
        self.red_band_combo = BandComboBox(self.red_combo, page)
        self.nir_combo = LayerComboBox(self.project, page)
        self.nir_band_combo = BandComboBox(self.nir_combo, page)
        form.addRow(self.tr("Raster du rouge :"), self.red_combo)
        form.addRow(self.tr("Bande rouge :"), self.red_band_combo)
        form.addRow(self.tr("Raster du proche infrarouge :"), self.nir_combo)
        form.addRow(self.tr("Bande proche infrarouge :"), self.nir_band_combo)
        return page

    def _reclassify_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.reclass_raster_combo = LayerComboBox(self.project, page)
        self.reclass_band_combo = BandComboBox(self.reclass_raster_combo, page)
        form.addRow(self.tr("Raster :"), self.reclass_raster_combo)
        form.addRow(self.tr("Bande :"), self.reclass_band_combo)
        layout.addLayout(form)
        hint = QLabel(self.tr("Chaque ligne : valeurs de « De » (compris) à « À » (exclu) → "
                              "nouvelle valeur. Case vide : sans limite."), page)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.rules_table = QTableWidget(0, 4, page)
        self.rules_table.setHorizontalHeaderLabels(
            [self.tr("De"), self.tr("À"), self.tr("Nouvelle valeur"), self.tr("Libellé")])
        self.rules_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.rules_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.rules_table.verticalHeader().hide()
        self.rules_table.setMinimumHeight(130)
        layout.addWidget(self.rules_table)
        row = QHBoxLayout()
        add = QPushButton(self.tr("Ajouter"), page)
        add.clicked.connect(lambda: self.add_rule())
        remove = QPushButton(self.tr("Retirer"), page)
        remove.clicked.connect(self.remove_rule)
        self.classes_spin = QSpinBox(page)
        self.classes_spin.setRange(2, 20)
        self.classes_spin.setValue(5)
        equal = QPushButton(self.tr("Classes égales"), page)
        equal.setToolTip(self.tr("Découpe l'étendue des valeurs du raster en tranches égales"))
        equal.clicked.connect(self.fill_equal_classes)
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch(1)
        row.addWidget(self.classes_spin)
        row.addWidget(equal)
        layout.addLayout(row)
        self.keep_others_check = QCheckBox(
            self.tr("Garder la valeur d'origine hors des classes (sinon : sans donnée)"), page)
        layout.addWidget(self.keep_others_check)
        return page

    def _clip_page(self) -> QWidget:
        from cafoui.core.benin import BoundariesError, communes

        page = QWidget(self)
        form = QFormLayout(page)
        self.clip_raster_combo = LayerComboBox(self.project, page)
        form.addRow(self.tr("Raster à découper :"), self.clip_raster_combo)
        self.by_layer_radio = QRadioButton(self.tr("Selon une couche de polygones"), page)
        self.by_commune_radio = QRadioButton(self.tr("Selon une commune du Bénin"), page)
        self.by_layer_radio.setChecked(True)
        form.addRow(self.by_layer_radio)
        self.mask_combo = LayerComboBox(self.project, page)
        self.mask_selected_check = QCheckBox(self.tr("Entités sélectionnées seulement"), page)
        form.addRow(self.tr("Polygones :"), self.mask_combo)
        form.addRow("", self.mask_selected_check)
        form.addRow(self.by_commune_radio)
        self.commune_combo = QComboBox(page)
        try:
            for commune in communes():
                self.commune_combo.addItem(commune.name)
        except BoundariesError:
            self.by_commune_radio.setEnabled(False)
        form.addRow(self.tr("Commune :"), self.commune_combo)
        hint = QLabel(self.tr("Hors de la zone, les cellules deviennent « sans donnée » ; le "
                              "raster est réduit à l'emprise de la zone."), page)
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #606060;")
        form.addRow(hint)
        self.by_layer_radio.toggled.connect(self._update_clip_mode)
        self._update_clip_mode()
        return page

    # ------------------------------------------------------------------
    # Listes et réglages
    # ------------------------------------------------------------------
    def tool(self) -> str:
        return TABS[self.tabs.currentIndex()]

    def set_tool(self, tool: str) -> None:
        self.tabs.setCurrentIndex(TABS.index(tool))

    def refresh_layers(self) -> None:
        rasters = raster_layers(self.project)
        polygons = polygon_layers(self.project)
        self.zones_combo.set_layers(polygons)
        self.mask_combo.set_layers(polygons)
        for combo in (self.zonal_raster_combo, self.red_combo, self.nir_combo,
                      self.reclass_raster_combo, self.clip_raster_combo):
            combo.set_layers(rasters)
        self.bands_list.clear()
        for layer in rasters:
            for band in range(1, layer.bandCount() + 1):
                self.bands_list.addItem(raster.Reference(layer.name(), band).text)
        if not self.expression_edit.toPlainText().strip() and rasters:
            self.expression_edit.setPlainText(raster.Reference(rasters[0].name(), 1).text)
        self._apply_sensor()

    def _apply_sensor(self) -> None:
        key = self.sensor_combo.currentData()
        if key in raster.SENSOR_BANDS:
            _label, red, nir = raster.SENSOR_BANDS[key]
            self.nir_combo.set_layer(self.red_combo.layer())
            self.red_band_combo.set_band(red)
            self.nir_band_combo.set_band(nir)

    def _update_clip_mode(self) -> None:
        by_layer = self.by_layer_radio.isChecked()
        self.mask_combo.setEnabled(by_layer)
        self.mask_selected_check.setEnabled(by_layer)
        self.commune_combo.setEnabled(not by_layer)

    def insert_text(self, text: str) -> None:
        self.expression_edit.insertPlainText(text)
        self.expression_edit.setFocus()

    def _check_expression(self) -> None:
        try:
            raster.parse_expression(self.expression_edit.toPlainText())
            raster.resolve_references(
                raster.references(self.expression_edit.toPlainText()), self.project)
        except RasterError as error:
            self.expression_label.setText("✖ " + str(error))
            self.expression_label.setStyleSheet("color: #b91c1c;")
            return
        self.expression_label.setText(self.tr("✔ Expression correcte"))
        self.expression_label.setStyleSheet("color: #2e7d4f;")

    # Règles de reclassification --------------------------------------
    def add_rule(self, rule: Rule = None) -> None:
        row = self.rules_table.rowCount()
        self.rules_table.insertRow(row)
        rule = rule or Rule(None, None, row + 1)
        values = ["" if rule.minimum is None else raster.short_number(rule.minimum),
                  "" if rule.maximum is None else raster.short_number(rule.maximum),
                  raster.short_number(rule.value), rule.label]
        for column, value in enumerate(values):
            self.rules_table.setItem(row, column, QTableWidgetItem(value))

    def remove_rule(self) -> None:
        rows = sorted({index.row() for index in self.rules_table.selectedIndexes()},
                      reverse=True) or [self.rules_table.rowCount() - 1]
        for row in rows:
            if row >= 0:
                self.rules_table.removeRow(row)

    def set_rules(self, rules: list) -> None:
        self.rules_table.setRowCount(0)
        for rule in rules:
            self.add_rule(rule)

    def fill_equal_classes(self) -> bool:
        layer = self.reclass_raster_combo.layer()
        if layer is None:
            self.status_label.setText(self.tr("Ajoutez d'abord un raster à la carte."))
            return False
        stats = layer.dataProvider().bandStatistics(self.reclass_band_combo.band())
        try:
            self.set_rules(raster.equal_interval_rules(stats.minimumValue, stats.maximumValue,
                                                       self.classes_spin.value()))
        except RasterError as error:
            self.status_label.setText(str(error))
            return False
        return True

    def rules(self) -> list:
        rules = []
        for row in range(self.rules_table.rowCount()):
            cells = [(self.rules_table.item(row, column).text()
                      if self.rules_table.item(row, column) else "") for column in range(4)]
            try:
                low, high, value = (_parse_number(text) for text in cells[:3])
            except ValueError:
                raise RasterError(self.tr("Ligne {0} : nombre illisible.").format(row + 1)) \
                    from None
            if value is None:
                raise RasterError(self.tr("Ligne {0} : nouvelle valeur manquante.")
                                  .format(row + 1))
            rules.append(Rule(low, high, value, cells[3].strip()))
        return raster.check_rules(rules)

    # ------------------------------------------------------------------
    # Fichier résultat
    # ------------------------------------------------------------------
    def _default_directory(self) -> str:
        return os.path.dirname(self.project.fileName()) or \
            QgsSettings().value(LAST_DIRECTORY_KEY, os.path.expanduser("~"))

    def _on_tab_changed(self) -> None:
        tool = self.tool()
        has_file = tool in OUTPUT_NAMES
        for widget in (self.output_label, self.output_edit, self.browse_button):
            widget.setVisible(has_file)
        if has_file:
            current = self.output_edit.text()
            folder = os.path.dirname(current) if current else self._default_directory()
            self.output_edit.setText(os.path.join(folder, OUTPUT_NAMES[tool] + ".tif"))
        self.status_label.clear()

    def browse_output(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Fichier résultat"),
                                              self.output_edit.text(), "GeoTIFF (*.tif)")
        if path:
            self.output_edit.setText(path)

    # ------------------------------------------------------------------
    # Calcul
    # ------------------------------------------------------------------
    def _need(self, layer, message):
        if layer is None:
            raise RasterError(message)
        return layer

    def compute(self) -> tuple:
        """Lance l'outil de l'onglet ; retourne (couche, message, temporaire)."""
        tool = self.tool()
        no_raster = self.tr("Ajoutez d'abord un raster à la carte (onglet Insérer).")
        path = self.output_edit.text().strip()
        if tool == "zonal":
            zones = self._need(self.zones_combo.layer(),
                               self.tr("Ajoutez d'abord une couche de polygones (zones)."))
            source = self._need(self.zonal_raster_combo.layer(), no_raster)
            stats = [stat for stat, check in self.stat_checks.items() if check.isChecked()]
            layer, report = raster.zonal_statistics(
                zones, source, self.zonal_band_combo.band(), stats,
                self.prefix_edit.text().strip(), self.zones_selected_check.isChecked(),
                self.project)
            return layer, report.message(), True
        if tool == "calculator":
            layer = raster.raster_calculator(self.expression_edit.toPlainText(), self.project,
                                             path)
        elif tool == "ndvi":
            layer = raster.ndvi(self._need(self.red_combo.layer(), no_raster),
                                self.red_band_combo.band(),
                                self._need(self.nir_combo.layer(), no_raster),
                                self.nir_band_combo.band(), path)
        elif tool == "reclassify":
            layer = raster.reclassify(self._need(self.reclass_raster_combo.layer(), no_raster),
                                      self.reclass_band_combo.band(), self.rules(), path,
                                      self.keep_others_check.isChecked())
        elif self.by_layer_radio.isChecked():
            layer = raster.clip_raster(
                self._need(self.clip_raster_combo.layer(), no_raster), path,
                self._need(self.mask_combo.layer(),
                           self.tr("Ajoutez d'abord une couche de polygones.")),
                self.mask_selected_check.isChecked(), project=self.project)
        else:
            layer = raster.clip_raster_to_commune(
                self._need(self.clip_raster_combo.layer(), no_raster),
                self.commune_combo.currentText(), path, self.project)
        message = self.tr("« {0} » ajoutée à la carte ({1}).").format(
            layer.name(), os.path.basename(layer.source().split("|")[0]))
        return layer, message, False

    def run(self) -> bool:
        self.status_label.clear()
        try:
            with busy():
                layer, message, temporary = self.compute()
        except RasterError as error:
            self.status_label.setText(str(error))
            return False
        if not temporary:
            QgsSettings().setValue(LAST_DIRECTORY_KEY,
                                   os.path.dirname(layer.source().split("|")[0]))
        self.layer_ready.emit(layer, message, temporary)
        self.accept()
        return True
