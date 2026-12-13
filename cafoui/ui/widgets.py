"""Petits widgets réutilisables dans les dialogues de Cafoui."""

from qgis.core import QgsCoordinateReferenceSystem, QgsMapLayer, QgsProject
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


class LayerComboBox(QComboBox):
    """Liste de couches du projet.

    Chaque élément garde l'identifiant de la couche (une chaîne), pas l'objet :
    la couche est retrouvée dans le projet au moment voulu. Une couche retirée
    entre-temps donne ``None`` au lieu d'un objet détruit (qui ferait planter
    Python, notamment avec Qt 6).
    """

    def __init__(self, project: QgsProject, parent: QWidget = None):
        super().__init__(parent)
        self.project = project

    def set_layers(self, layers) -> None:
        """Remplace la liste, en gardant la couche choisie si elle y est encore."""
        current = self.currentData()
        self.blockSignals(True)
        self.clear()
        for layer in layers:
            self.addItem(layer.name(), layer.id())
        self.blockSignals(False)
        index = self.findData(current) if current is not None else -1
        self.setCurrentIndex(index if index >= 0 else (0 if self.count() else -1))
        if index < 0:
            self.currentIndexChanged.emit(self.currentIndex())

    def layer(self, index: int = None):
        """Couche choisie (ou celle de la ligne ``index``) ; ``None`` si aucune."""
        layer_id = self.currentData() if index is None else self.itemData(index)
        return self.project.mapLayer(layer_id) if layer_id else None

    def set_layer(self, layer) -> bool:
        """Choisit ``layer`` (couche ou identifiant) si elle est dans la liste."""
        if isinstance(layer, QgsMapLayer):
            layer = layer.id()
        index = self.findData(layer) if layer else -1
        if index >= 0:
            self.setCurrentIndex(index)
        return index >= 0
