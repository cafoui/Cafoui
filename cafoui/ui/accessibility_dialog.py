"""Dialogue « Accessibilité » : itinéraire, zones desservies, service le plus proche.

Les réglages communs (couche des routes, coût en distance ou en temps, champ de
vitesse) sont en haut ; chaque onglet a ses propres entrées. Le départ et
l'arrivée d'un itinéraire se cliquent sur la carte : le dialogue demande à la
fenêtre principale d'activer l'outil « point » (signal ``pick_requested``),
chaque clic revient par ``set_point``.

Le calcul est assez rapide pour rester dans le fil principal (curseur
d'attente) : quelques secondes pour le réseau routier d'une commune.
"""

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsPointXY,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from cafoui.core.formatting import format_number, format_value
from cafoui.core.i18n import tr
from cafoui.core.network import (
    DEFAULT_BAND,
    DEFAULT_SPEED,
    NetworkError,
    NetworkSettings,
    nearest_service,
    service_areas,
    shortest_path,
)
from cafoui.ui.editing import busy
from cafoui.ui.icons import icon
from cafoui.ui.widgets import LayerComboBox

TASKS = ("route", "areas", "nearest")
DEFAULT_THRESHOLDS = {"distance": "1; 2; 5", "time": "10; 20; 30"}


def parse_thresholds(text: str, mode: str) -> list:
    """« 1; 2,5; 5 » → [1000, 2500, 5000] (km → m) ou minutes telles quelles.

    Les seuils sont séparés par « ; » ou des espaces, puis triés sans doublon."""
    values = set()
    for part in text.replace(";", " ").split():
        part = part.replace(",", ".")
        try:
            value = float(part)
        except ValueError:
            raise NetworkError(tr("Seuil invalide : « {0} ».").format(part)) from None
        values.add(value * 1000 if mode == "distance" else value)
    if not values:
        raise NetworkError(tr("Indiquez au moins un seuil (ex. 1; 2; 5)."))
    return sorted(values)


class AccessibilityDialog(QDialog):
    """Émet ``layers_ready(couches, message)`` quand un résultat est prêt."""

    layers_ready = pyqtSignal(list, str)
    pick_requested = pyqtSignal(str)          # « start », « end » ou « » (fin du clic)
    points_changed = pyqtSignal(object, object)   # départ, arrivée (SCR de la carte) ou None

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.points = {"start": None, "end": None}   # rôle → (QgsPointXY, SCR)
        self._guessed = False        # couches de lieux et de services déjà devinées
        self.setWindowTitle(self.tr("Accessibilité"))
        self.setMinimumWidth(600)

        intro = QLabel(self.tr("Trajets par la route, à partir d'une couche de routes (lignes "
                               "reliées entre elles, ex. OpenStreetMap)."), self)
        intro.setWordWrap(True)
        self.roads_combo = LayerComboBox(project, self)
        self.mode_combo = QComboBox(self)
        self.mode_combo.addItem(self.tr("Distance (km)"), "distance")
        self.mode_combo.addItem(self.tr("Temps de trajet (minutes)"), "time")
        self.speed_combo = QComboBox(self)
        self.speed_combo.setToolTip(self.tr(
            "Champ de la vitesse en km/h, ou du type de route OpenStreetMap (primary, track…), "
            "converti en vitesse. Sans champ : la vitesse par défaut partout."))
        self.default_speed_spin = QDoubleSpinBox(self)
        self.default_speed_spin.setRange(1, 130)
        self.default_speed_spin.setDecimals(0)
        self.default_speed_spin.setSuffix(self.tr(" km/h"))
        self.default_speed_spin.setValue(DEFAULT_SPEED)
        form = QFormLayout()
        form.addRow(self.tr("Routes :"), self.roads_combo)
        form.addRow(self.tr("Coût :"), self.mode_combo)
        form.addRow(self.tr("Vitesse selon le champ :"), self.speed_combo)
        form.addRow(self.tr("Vitesse par défaut :"), self.default_speed_spin)

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._route_page(), icon("route"), self.tr("Itinéraire"))
        self.tabs.addTab(self._areas_page(), icon("service_area"), self.tr("Zones desservies"))
        self.tabs.addTab(self._nearest_page(), icon("nearest"),
                          self.tr("Service le plus proche"))

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)
        self.table = QTableWidget(self)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMinimumHeight(110)
        self.table.setMaximumHeight(180)
        self.table.hide()
        self.run_button = QPushButton(self.tr("Calculer"), self)
        self.run_button.setDefault(True)
        self.run_button.clicked.connect(self.run)
        close_button = QPushButton(self.tr("Fermer"), self)
        close_button.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.run_button)
        buttons.addWidget(close_button)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addWidget(self.tabs)
        layout.addWidget(self.status_label)
        layout.addWidget(self.table)
        layout.addLayout(buttons)

        self.roads_combo.currentIndexChanged.connect(self._fill_speed_fields)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.services_combo.currentIndexChanged.connect(self._fill_name_fields)
        self.tabs.currentChanged.connect(lambda _index: self._stop_picking())
        self.refresh_layers()
        self._on_mode_changed()

    # ------------------------------------------------------------------
    def _route_page(self) -> QWidget:
        page = QWidget(self)
        form = QFormLayout(page)
        self.pick_buttons = {}
        self.point_labels = {}
        for role, text in (("start", self.tr("Départ :")), ("end", self.tr("Arrivée :"))):
            button = QPushButton(self.tr("Cliquer sur la carte"), page)
            button.setCheckable(True)
            button.toggled.connect(lambda checked, r=role: self._on_pick_toggled(r, checked))
            label = QLabel(self.tr("non choisi"), page)
            row = QHBoxLayout()
            row.addWidget(button)
            row.addWidget(label, 1)
            form.addRow(text, row)
            self.pick_buttons[role] = button
            self.point_labels[role] = label
        hint = QLabel(self.tr("Le trajet entre un point et la route la plus proche est compté "
                              "en ligne droite (à pied, 5 km/h, pour le temps)."), page)
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #606060;")
        form.addRow(hint)
        return page

    def _areas_page(self) -> QWidget:
        page = QWidget(self)
        form = QFormLayout(page)
        self.services_combo = LayerComboBox(self.project, page)
        self.services_selected_check = QCheckBox(self.tr("Entités sélectionnées seulement"),
                                                 page)
        self.thresholds_edit = QLineEdit(page)
        self.thresholds_label = QLabel(page)
        self.band_spin = QDoubleSpinBox(page)
        self.band_spin.setRange(10, 5000)
        self.band_spin.setDecimals(0)
        self.band_spin.setSingleStep(50)
        self.band_spin.setSuffix(" m")
        self.band_spin.setValue(DEFAULT_BAND)
        self.band_spin.setToolTip(self.tr("Les zones sont des bandes de cette largeur de part et "
                                          "d'autre des routes atteintes."))
        form.addRow(self.tr("Services :"), self.services_combo)
        form.addRow(self.services_selected_check)
        form.addRow(self.thresholds_label, self.thresholds_edit)
        form.addRow(self.tr("Largeur de bande :"), self.band_spin)
        return page

    def _nearest_page(self) -> QWidget:
        page = QWidget(self)
        form = QFormLayout(page)
        self.places_combo = LayerComboBox(self.project, page)
        self.places_selected_check = QCheckBox(self.tr("Lieux sélectionnés seulement"), page)
        self.nearest_services_combo = LayerComboBox(self.project, page)
        self.name_combo = QComboBox(page)
        self.isolated_check = QCheckBox(self.tr("Signaler les lieux isolés, au-delà de :"), page)
        self.isolated_spin = QDoubleSpinBox(page)
        self.isolated_spin.setRange(0.1, 1000)
        self.isolated_spin.setDecimals(1)
        self.isolated_check.toggled.connect(self.isolated_spin.setEnabled)
        self.isolated_spin.setEnabled(False)
        form.addRow(self.tr("Lieux (ex. localités) :"), self.places_combo)
        form.addRow(self.places_selected_check)
        form.addRow(self.tr("Services (ex. centres de santé) :"), self.nearest_services_combo)
        form.addRow(self.tr("Nom des services :"), self.name_combo)
        form.addRow(self.isolated_check, self.isolated_spin)
        self.nearest_services_combo.currentIndexChanged.connect(self._fill_name_fields)
        return page

    # ------------------------------------------------------------------
    def task(self) -> str:
        return TASKS[self.tabs.currentIndex()]

    def set_task(self, task: str) -> None:
        self.tabs.setCurrentIndex(TASKS.index(task))

    def mode(self) -> str:
        return self.mode_combo.currentData()

    def refresh_layers(self) -> None:
        layers = [layer for layer in self.project.layerTreeRoot().layerOrder()
                  if isinstance(layer, QgsVectorLayer) and layer.isValid() and layer.isSpatial()]
        lines = [layer for layer in layers if layer.geometryType() == Qgis.GeometryType.Line]
        located = [layer for layer in layers if layer.geometryType() != Qgis.GeometryType.Line]
        self.roads_combo.set_layers(lines)
        for combo in (self.services_combo, self.places_combo, self.nearest_services_combo):
            combo.set_layers(located)
        if len(located) > 1 and (not self._guessed or self.places_combo.layer()
                                 is self.nearest_services_combo.layer()):
            # Choix par défaut : les lieux (localités) sont en général plus nombreux que
            # les services (écoles, centres de santé).
            ranked = sorted(located, key=lambda layer: layer.featureCount())
            self.services_combo.setCurrentIndex(located.index(ranked[0]))
            self.nearest_services_combo.setCurrentIndex(located.index(ranked[0]))
            self.places_combo.setCurrentIndex(located.index(ranked[-1]))
            self._guessed = True
        self._fill_speed_fields()
        self._fill_name_fields()

    def _fill_speed_fields(self, *_args) -> None:
        current = self.speed_combo.currentData()
        self.speed_combo.clear()
        self.speed_combo.addItem(self.tr("(aucun : vitesse par défaut)"), "")
        layer = self.roads_combo.layer()
        guess = ""
        if layer is not None:
            for field in layer.fields():
                self.speed_combo.addItem(field.name(), field.name())
                if not guess and field.name().lower() in ("maxspeed", "vitesse", "speed",
                                                          "highway", "fclass", "type"):
                    guess = field.name()
        index = self.speed_combo.findData(current if current else guess)
        self.speed_combo.setCurrentIndex(max(0, index))

    def _fill_name_fields(self, *_args) -> None:
        from cafoui.core.layers import name_field

        self.name_combo.clear()
        self.name_combo.addItem(self.tr("(numéro)"), "")
        layer = self.nearest_services_combo.layer()
        if layer is not None:
            for field in layer.fields():
                self.name_combo.addItem(field.name(), field.name())
            self.name_combo.setCurrentIndex(max(0, self.name_combo.findData(name_field(layer))))

    def _on_mode_changed(self, *_args) -> None:
        mode = self.mode()
        self.thresholds_label.setText(self.tr("Seuils (km) :") if mode == "distance"
                                      else self.tr("Seuils (minutes) :"))
        self.thresholds_edit.setText(DEFAULT_THRESHOLDS[mode])
        self.isolated_spin.setSuffix(self.tr(" km") if mode == "distance" else self.tr(" min"))
        self.isolated_spin.setValue(5 if mode == "distance" else 30)

    def settings(self) -> NetworkSettings:
        return NetworkSettings(self.mode(), self.speed_combo.currentData() or "",
                               self.default_speed_spin.value())

    # ------------------------------------------------------------------
    # Départ et arrivée cliqués
    # ------------------------------------------------------------------
    def _on_pick_toggled(self, role: str, checked: bool) -> None:
        if checked:
            other = "end" if role == "start" else "start"
            self.pick_buttons[other].blockSignals(True)
            self.pick_buttons[other].setChecked(False)
            self.pick_buttons[other].blockSignals(False)
            self.pick_requested.emit(role)
        else:
            self.pick_requested.emit("")

    def picking(self) -> str:
        for role, button in self.pick_buttons.items():
            if button.isChecked():
                return role
        return ""

    def _stop_picking(self) -> None:
        for button in self.pick_buttons.values():
            if button.isChecked():
                button.setChecked(False)

    def release_pick_buttons(self) -> None:
        """Un autre outil de carte a été choisi : boutons relâchés, sans ordre à la carte."""
        for button in self.pick_buttons.values():
            button.blockSignals(True)
            button.setChecked(False)
            button.blockSignals(False)

    def set_point(self, point: QgsPointXY, crs: QgsCoordinateReferenceSystem,
                  role: str = None) -> None:
        """Point cliqué : départ ou arrivée (le rôle en cours, sinon celui donné)."""
        role = role or self.picking() or "start"
        self.points[role] = (QgsPointXY(point), crs)
        self.point_labels[role].setText(f"{format_number(point.x(), 1)} ; "
                                        f"{format_number(point.y(), 1)}")
        # Après le départ, on enchaîne sur l'arrivée.
        if role == "start" and self.pick_buttons["start"].isChecked() \
                and self.points["end"] is None:
            self.pick_buttons["end"].setChecked(True)
        elif self.pick_buttons[role].isChecked():
            self.pick_buttons[role].setChecked(False)
        self.points_changed.emit(*(self.points[r][0] if self.points[r] else None
                                   for r in ("start", "end")))

    # ------------------------------------------------------------------
    # Calcul
    # ------------------------------------------------------------------
    def compute(self) -> tuple:
        """(couches, message, tableau ou None) ; lève ``NetworkError``."""
        roads = self.roads_combo.layer()
        if roads is None:
            raise NetworkError(self.tr("Ajoutez d'abord une couche de routes (lignes) à la "
                                       "carte."))
        settings = self.settings()
        task = self.task()
        if task == "route":
            if self.points["start"] is None or self.points["end"] is None:
                raise NetworkError(self.tr("Cliquez d'abord le départ et l'arrivée sur la "
                                           "carte."))
            (start, crs), (end, end_crs) = self.points["start"], self.points["end"]
            if end_crs != crs:      # pragma: no cover - SCR de la carte changé entre-temps
                from qgis.core import QgsCoordinateTransform

                end = QgsCoordinateTransform(end_crs, crs, self.project).transform(end)
            layer, result = shortest_path(roads, start, end, crs, settings, self.project)
            return [layer], result.message(), None
        if task == "areas":
            services = self.services_combo.layer()
            if services is None:
                raise NetworkError(self.tr("Ajoutez d'abord la couche des services (points)."))
            thresholds = parse_thresholds(self.thresholds_edit.text(), settings.mode)
            lines, zones, report = service_areas(
                roads, services, thresholds, settings,
                self.services_selected_check.isChecked(), self.band_spin.value(), self.project)
            return [zones, lines], report.message(), None
        places = self.places_combo.layer()
        services = self.nearest_services_combo.layer()
        if places is None or services is None:
            raise NetworkError(self.tr("Choisissez la couche des lieux et celle des services."))
        threshold = None
        if self.isolated_check.isChecked():
            threshold = self.isolated_spin.value() * (1000 if settings.mode == "distance" else 1)
        result, report = nearest_service(roads, places, services, settings, threshold,
                                         self.name_combo.currentData() or "",
                                         self.places_selected_check.isChecked(), self.project)
        return [result], report.message(), report.table()

    def run(self) -> bool:
        self._stop_picking()
        self.table.hide()
        try:
            with busy():
                layers, message, table = self.compute()
        except NetworkError as error:
            self._set_status("✖ " + str(error), "#b00020")
            return False
        self._set_status("✔ " + message, "#1b6b3a")
        if table is not None:
            self.show_table(*table)
        self.layers_ready.emit(layers, message)
        return True

    def show_table(self, headers: list, rows: list) -> None:
        self.table.clear()
        self.table.setColumnCount(len(headers))
        self.table.setRowCount(len(rows))
        self.table.setHorizontalHeaderLabels(headers)
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(format_value(value)))
        self.table.resizeColumnsToContents()
        self.table.show()

    def _set_status(self, text: str, color: str) -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet(f"color: {color};")

    def closeEvent(self, event) -> None:
        self._stop_picking()
        super().closeEvent(event)
