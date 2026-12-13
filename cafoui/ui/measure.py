"""Outils de mesure sur la carte : distance et surface, sans créer de couche.

- clic gauche : ajoute un point (accroché aux sommets si l'accrochage est actif) ;
- déplacement : la mesure suit le curseur ;
- clic droit : termine la mesure, qui reste affichée ; un nouveau clic en recommence une ;
- Retour arrière : retire le dernier point ; Échap : efface tout.

Le résultat s'affiche dans un encart en haut à gauche de la carte
(``MeasureOverlay``). Changer d'outil efface la mesure.
"""

from qgis.core import Qgis, QgsGeometry, QgsPointXY
from qgis.gui import QgsMapTool, QgsRubberBand
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QLabel

from cafoui.core.measure import measure_line, measure_polygon

MEASURE_COLOR = QColor(192, 57, 43)


class MeasureTool(QgsMapTool):
    """Mesure d'une distance (``kind="distance"``) ou d'une surface (``"area"``)."""

    # Mesure en cours (``Measurement``) ou ``None`` quand elle est effacée.
    measured = pyqtSignal(object)
    # Ligne terminée par un clic droit (liste de QgsPointXY, SCR de la carte).
    line_finished = pyqtSignal(list)

    def __init__(self, canvas, kind: str):
        super().__init__(canvas)
        self.kind = kind
        self.points = []
        self.finished = False
        self._geometry_type = (Qgis.GeometryType.Polygon if kind == "area"
                               else Qgis.GeometryType.Line)
        self.rubber_band = QgsRubberBand(canvas, self._geometry_type)
        self.rubber_band.setColor(MEASURE_COLOR)
        self.rubber_band.setFillColor(QColor(192, 57, 43, 45))
        self.rubber_band.setWidth(2)
        self.setCursor(Qt.CursorShape.CrossCursor)

    # ------------------------------------------------------------------
    def measure(self, points: list):
        crs = self.canvas().mapSettings().destinationCrs()
        if self.kind == "area":
            return measure_polygon(points, crs)
        return measure_line(points, crs)

    def _update(self, cursor: QgsPointXY = None) -> None:
        points = self.points + ([cursor] if cursor is not None else [])
        crs = self.canvas().mapSettings().destinationCrs()
        if self.kind == "area" and len(points) >= 3:
            geometry = QgsGeometry.fromPolygonXY([points + [points[0]]])
        elif len(points) >= 2:
            geometry = QgsGeometry.fromPolylineXY(points)
        else:
            self.rubber_band.reset(self._geometry_type)
            self.measured.emit(None if not points else self.measure(points))
            return
        self.rubber_band.setToGeometry(geometry, crs)
        self.measured.emit(self.measure(points))

    def clear(self) -> None:
        self.points = []
        self.finished = False
        self.rubber_band.reset(self._geometry_type)
        self.measured.emit(None)

    # ------------------------------------------------------------------
    def canvasReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            if self.points:
                self.finished = True
                self._update()
                if len(self.points) >= 2:
                    self.line_finished.emit([QgsPointXY(p) for p in self.points])
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.finished:
            self.clear()
        self.points.append(QgsPointXY(event.snapPoint()))
        self._update()

    def canvasMoveEvent(self, event) -> None:
        if self.points and not self.finished:
            self._update(QgsPointXY(event.snapPoint()))

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.clear()
        elif event.key() == Qt.Key.Key_Backspace and self.points and not self.finished:
            self.points.pop()
            self._update()
        else:
            event.ignore()

    def deactivate(self) -> None:
        self.clear()
        super().deactivate()


class MeasureOverlay(QLabel):
    """Encart posé sur la carte qui affiche la mesure en cours."""

    def __init__(self, canvas):
        super().__init__(canvas)
        self.setObjectName("MeasureOverlay")
        self.setStyleSheet(
            "#MeasureOverlay { background: rgba(255, 255, 255, 230); color: #24302a;"
            " border: 1px solid #c0392b; border-radius: 4px; padding: 6px 9px; }")
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.move(10, 10)
        self.hide()

    def show_measurement(self, measurement) -> None:
        if measurement is None:
            self.hide()
            return
        lines = measurement.lines()
        self.setText("<b>" + lines[0] + "</b><br>" + "<br>".join(lines[1:]))
        self.adjustSize()
        self.show()
        self.raise_()
