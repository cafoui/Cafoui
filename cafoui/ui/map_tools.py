"""Outils de carte propres à Cafoui.

``SelectTool`` : sélection d'entités sur la carte.
- un clic sélectionne l'entité sous le curseur ;
- un glisser trace un rectangle et sélectionne les entités qui le touchent ;
- Maj ajoute à la sélection, Ctrl retire de la sélection.
Il agit sur la couche courante du panneau Contenu. QGIS ne propose pas cet
outil aux applications externes, d'où cette version.
"""

from qgis.core import Qgis, QgsGeometry, QgsPointXY, QgsRectangle, QgsVectorLayer
from qgis.gui import QgsMapTool, QgsRubberBand
from qgis.PyQt.QtCore import QPoint, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor

from cafoui.core.attributes import select_in_rectangle

# En dessous de ce déplacement (en pixels), on considère un simple clic.
CLICK_TOLERANCE_PX = 4


class SelectTool(QgsMapTool):
    """Sélection par clic ou par rectangle sur la couche courante."""

    # Message à afficher (ex. aucune couche vecteur choisie).
    message = pyqtSignal(str)

    def __init__(self, canvas, current_layer_provider):
        """``current_layer_provider`` : fonction qui retourne la couche courante."""
        super().__init__(canvas)
        self._current_layer = current_layer_provider
        self._start = None
        self._rubber_band = QgsRubberBand(canvas, Qgis.GeometryType.Polygon)
        self._rubber_band.setColor(QColor(230, 0, 90, 160))
        self._rubber_band.setFillColor(QColor(230, 0, 90, 40))
        self._rubber_band.setWidth(1)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def target_layer(self):
        layer = self._current_layer()
        return layer if isinstance(layer, QgsVectorLayer) else None

    @staticmethod
    def mode_from_modifiers(modifiers) -> str:
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            return "add"
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            return "remove"
        return "new"

    # ------------------------------------------------------------------
    def canvasPressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = event.pixelPoint()

    def canvasMoveEvent(self, event) -> None:
        if self._start is None:
            return
        rectangle = self._map_rectangle(self._start, event.pixelPoint())
        self._rubber_band.setToGeometry(QgsGeometry.fromRect(rectangle), None)

    def canvasReleaseEvent(self, event) -> None:
        if self._start is None or event.button() != Qt.MouseButton.LeftButton:
            return
        start, end = self._start, event.pixelPoint()
        self._start = None
        self._rubber_band.reset(Qgis.GeometryType.Polygon)
        self.select_between(start, end, self.mode_from_modifiers(event.modifiers()))

    def deactivate(self) -> None:
        self._start = None
        self._rubber_band.reset(Qgis.GeometryType.Polygon)
        super().deactivate()

    # ------------------------------------------------------------------
    def _map_rectangle(self, start: QPoint, end: QPoint) -> QgsRectangle:
        transform = self.canvas().getCoordinateTransform()
        first = transform.toMapCoordinates(start)
        second = transform.toMapCoordinates(end)
        return QgsRectangle(first, second)

    def select_between(self, start: QPoint, end: QPoint, mode: str = "new"):
        """Sélectionne dans le rectangle start–end (pixels) ; un clic devient un petit carré.

        Retourne le nombre d'entités sélectionnées, ou ``None`` sans couche vecteur.
        """
        layer = self.target_layer()
        if layer is None:
            self.message.emit(self.tr("Choisissez d'abord une couche vecteur dans le panneau Contenu."))
            return None
        if (end - start).manhattanLength() <= CLICK_TOLERANCE_PX:
            # Simple clic : petit carré de tolérance autour du point cliqué.
            center = self.canvas().getCoordinateTransform().toMapCoordinates(start)
            radius = self.searchRadiusMU(self.canvas())
            rectangle = QgsRectangle(QgsPointXY(center.x() - radius, center.y() - radius),
                                     QgsPointXY(center.x() + radius, center.y() + radius))
        else:
            rectangle = self._map_rectangle(start, end)
        # Le rectangle est dans le SCR de la carte : on le passe dans celui de la couche.
        layer_rectangle = self.canvas().mapSettings().mapToLayerCoordinates(layer, rectangle)
        return select_in_rectangle(layer, layer_rectangle, mode)
