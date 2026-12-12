"""Petits widgets réutilisables dans les dialogues de Cafoui."""

from qgis.core import QgsCoordinateReferenceSystem
from qgis.gui import QgsProjectionSelectionDialog
from qgis.PyQt.QtWidgets import QComboBox, QWidget

from cafoui.core.project import DEFAULT_CRS_AUTHID, GEOGRAPHIC_CRS_AUTHID

_OTHER = "__other__"


class CrsComboBox(QComboBox):
    """Liste de SCR : les deux SCR usuels au Bénin, plus « Autre… ».

    « Autre… » ouvre le sélecteur de projection de QGIS (hors ligne).
    """

    def __init__(self, parent: QWidget = None):
        super().__init__(parent)
        self.addItem(self.tr("EPSG:32631 — WGS 84 / UTM zone 31N (mètres)"), DEFAULT_CRS_AUTHID)
        self.addItem(self.tr("EPSG:4326 — WGS 84 (degrés, longitude/latitude)"),
                     GEOGRAPHIC_CRS_AUTHID)
        self.addItem(self.tr("Autre…"), _OTHER)
        self._previous = 0
        self.activated.connect(self._on_activated)

    def authid(self) -> str:
        return self.currentData()

    def set_authid(self, authid: str) -> None:
        """Sélectionne un SCR, en l'ajoutant à la liste s'il n'y est pas."""
        index = self.findData(authid)
        if index < 0:
            crs = QgsCoordinateReferenceSystem(authid)
            label = f"{authid} — {crs.description()}" if crs.isValid() else authid
            index = self.count() - 1  # juste avant « Autre… »
            self.insertItem(index, label, authid)
        self.setCurrentIndex(index)
        self._previous = index

    def _on_activated(self, index: int) -> None:
        if self.itemData(index) != _OTHER:
            self._previous = index
            return
        dialog = QgsProjectionSelectionDialog(self)
        dialog.setWindowTitle(self.tr("Choisir un système de coordonnées"))
        dialog.setCrs(QgsCoordinateReferenceSystem(self.itemData(self._previous)))
        if dialog.exec() and dialog.crs().isValid():
            self.set_authid(dialog.crs().authid())
        else:
            self.setCurrentIndex(self._previous)
