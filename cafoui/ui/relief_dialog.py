"""Dialogue « Relief » : courbes de niveau, pentes, ombrage ou exposition à partir d'un MNT.

Un seul dialogue, quatre calculs : la liste « Calcul » change les réglages
affichés. Le résultat est écrit dans un fichier (GeoPackage ou GeoTIFF),
puis ajouté à la carte. Le calcul est rapide (GDAL) : pas de fil séparé.
"""

import os

from qgis.core import QgsSettings
from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from cafoui.core.relief import ReliefError, aspect, contours, dem_candidates, hillshade, slope
from cafoui.ui.editing import busy
from cafoui.ui.widgets import LayerComboBox

LAST_DIRECTORY_KEY = "cafoui/lastDataDirectory"
# Calcul → (nom de fichier proposé, extension)
OUTPUTS = {"contours": ("courbes_niveau", ".gpkg"), "slope": ("pentes", ".tif"),
           "hillshade": ("ombrage", ".tif"), "aspect": ("exposition", ".tif")}


class ReliefDialog(QDialog):
    """Émet ``layer_ready(couche, message)`` quand le résultat est prêt."""

    layer_ready = pyqtSignal(object, str)

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.setWindowTitle(self.tr("Relief"))
        self.setMinimumWidth(480)

        intro = QLabel(self.tr("À partir d'un modèle numérique de terrain (MNT) : "
                               "altitudes en mètres, par exemple un GeoTIFF SRTM."), self)
        intro.setWordWrap(True)
        self.kind_combo = QComboBox(self)
        self.kind_combo.addItem(self.tr("Courbes de niveau"), "contours")
        self.kind_combo.addItem(self.tr("Pentes"), "slope")
        self.kind_combo.addItem(self.tr("Ombrage"), "hillshade")
        self.kind_combo.addItem(self.tr("Exposition des versants"), "aspect")
        self.dem_combo = LayerComboBox(project, self)
        form = QFormLayout()
        form.addRow(self.tr("Calcul :"), self.kind_combo)
        form.addRow(self.tr("MNT :"), self.dem_combo)

        self.pages = QStackedWidget(self)
        self.pages.addWidget(self._contours_page())
        self.pages.addWidget(self._slope_page())
        self.pages.addWidget(self._hillshade_page())
        self.pages.addWidget(self._aspect_page())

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
        self.status_label.setStyleSheet("color: #b91c1c;")
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Fermer"))
        self.run_button = self.buttons.addButton(self.tr("Calculer"),
                                                 QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.accepted.connect(self.run)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addWidget(self.pages)
        layout.addLayout(output_form)
        layout.addWidget(self.status_label)
        layout.addWidget(self.buttons)

        self.kind_combo.currentIndexChanged.connect(self._on_kind_changed)
        self.refresh_layers()
        self._on_kind_changed()

    # ------------------------------------------------------------------
    def _contours_page(self) -> QWidget:
        page = QWidget(self)
        form = QFormLayout(page)
        form.setContentsMargins(0, 0, 0, 0)
        self.interval_spin = _spin(page, 0.1, 1000, 5, 1, self.tr(" m"))
        self.base_spin = _spin(page, -1000, 9000, 0, 1, self.tr(" m"))
        form.addRow(self.tr("Intervalle :"), self.interval_spin)
        form.addRow(self.tr("Altitude de départ :"), self.base_spin)
        hint = QLabel(self.tr("Une courbe sur cinq est maîtresse : plus épaisse et cotée."), page)
        hint.setStyleSheet("color: #606060;")
        form.addRow(hint)
        return page

    def _slope_page(self) -> QWidget:
        page = QWidget(self)
        form = QFormLayout(page)
        form.setContentsMargins(0, 0, 0, 0)
        self.unit_combo = QComboBox(page)
        self.unit_combo.addItem(self.tr("Pourcentage (%)"), "percent")
        self.unit_combo.addItem(self.tr("Degrés (°)"), "degrees")
        form.addRow(self.tr("Unité :"), self.unit_combo)
        return page

    def _hillshade_page(self) -> QWidget:
        page = QWidget(self)
        form = QFormLayout(page)
        form.setContentsMargins(0, 0, 0, 0)
        self.azimuth_spin = _spin(page, 0, 360, 315, 0, "°")
        self.azimuth_spin.setToolTip(self.tr("Direction du soleil : 315° = nord-ouest"))
        self.altitude_spin = _spin(page, 1, 90, 45, 0, "°")
        self.z_spin = _spin(page, 0.1, 100, 1, 1, " ×")
        self.z_spin.setToolTip(self.tr("Exagère le relief : utile pour un terrain plat"))
        form.addRow(self.tr("Soleil, direction :"), self.azimuth_spin)
        form.addRow(self.tr("Soleil, hauteur :"), self.altitude_spin)
        form.addRow(self.tr("Exagération du relief :"), self.z_spin)
        return page

    def _aspect_page(self) -> QWidget:
        page = QWidget(self)
        form = QFormLayout(page)
        form.setContentsMargins(0, 0, 0, 0)
        hint = QLabel(self.tr("Direction vers laquelle regarde chaque versant (nord, est, "
                              "sud…), en 8 couleurs. Les zones plates restent vides."), page)
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #606060;")
        form.addRow(hint)
        return page

    # ------------------------------------------------------------------
    def kind(self) -> str:
        return self.kind_combo.currentData()

    def set_kind(self, kind: str) -> None:
        self.kind_combo.setCurrentIndex(self.kind_combo.findData(kind))

    def refresh_layers(self) -> None:
        self.dem_combo.set_layers(dem_candidates(self.project))

    def _default_directory(self) -> str:
        return os.path.dirname(self.project.fileName()) or \
            QgsSettings().value(LAST_DIRECTORY_KEY, os.path.expanduser("~"))

    def _on_kind_changed(self) -> None:
        """Change la page de réglages et le nom du fichier proposé."""
        self.pages.setCurrentIndex(self.kind_combo.currentIndex())
        name, extension = OUTPUTS[self.kind()]
        current = self.output_edit.text()
        folder = os.path.dirname(current) if current else self._default_directory()
        self.output_edit.setText(os.path.join(folder, name + extension))
        self.status_label.clear()

    def browse_output(self) -> None:
        _name, extension = OUTPUTS[self.kind()]
        file_filter = "GeoPackage (*.gpkg)" if extension == ".gpkg" else "GeoTIFF (*.tif)"
        path, _ = QFileDialog.getSaveFileName(self, self.tr("Fichier résultat"),
                                              self.output_edit.text(), file_filter)
        if path:
            self.output_edit.setText(path)

    def compute(self):
        """Lance le calcul choisi ; retourne la couche (lève ``ReliefError``)."""
        dem = self.dem_combo.layer()
        if dem is None:
            raise ReliefError(self.tr("Ajoutez d'abord un MNT (raster des altitudes) à la carte."))
        path = self.output_edit.text().strip()
        kind = self.kind()
        if kind == "contours":
            return contours(dem, path, self.interval_spin.value(), self.base_spin.value())
        if kind == "slope":
            return slope(dem, path, self.unit_combo.currentData())
        if kind == "aspect":
            return aspect(dem, path)
        return hillshade(dem, path, self.azimuth_spin.value(), self.altitude_spin.value(),
                         self.z_spin.value())

    def run(self) -> bool:
        self.status_label.clear()
        try:
            with busy():
                layer = self.compute()
        except ReliefError as error:
            self.status_label.setText(str(error))
            return False
        self.layer_ready.emit(layer, self.tr("« {0} » ajoutée à la carte ({1}).")
                              .format(layer.name(), os.path.basename(
                                  layer.source().split("|")[0])))
        self.accept()
        return True


def _spin(parent, minimum, maximum, value, decimals, suffix) -> QDoubleSpinBox:
    spin = QDoubleSpinBox(parent)
    spin.setRange(minimum, maximum)
    spin.setDecimals(decimals)
    spin.setValue(value)
    spin.setSuffix(suffix)
    return spin
