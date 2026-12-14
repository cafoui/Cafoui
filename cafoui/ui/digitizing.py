"""Interface de l'édition des géométries : dessin, formulaire d'attributs, modification.

Le dessin utilise ``QgsMapToolDigitizeFeature``, l'outil de numérisation de la
bibliothèque QGIS (GPL) :
- clic gauche : ajouter un sommet (un seul clic pour un point) ;
- clic droit : terminer la ligne ou le polygone ;
- Retour arrière : retirer le dernier sommet ; Échap : abandonner le dessin.

Les outils « Sommets » et « Déplacer » sont propres à Cafoui (l'outil de
sommets de QGIS fait partie de l'application QGIS, pas de sa bibliothèque) :
on appuie sur un sommet ou une entité, on fait glisser, on relâche.
"""

from qgis.core import Qgis, QgsGeometry, QgsPointXY, QgsVectorLayer
from qgis.gui import (
    QgsAdvancedDigitizingDockWidget,
    QgsMapTool,
    QgsMapToolCapture,
    QgsMapToolDigitizeFeature,
    QgsRubberBand,
    QgsVertexMarker,
)
from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)

from cafoui.core.digitizing import (
    DigitizingError,
    check_drawable,
    editable_fields,
    find_feature,
    find_vertex,
    move_feature,
    move_vertex,
    parse_value,
)

CAPTURE_MODES = {
    "point": QgsMapToolCapture.CaptureMode.CapturePoint,
    "line": QgsMapToolCapture.CaptureMode.CaptureLine,
    "polygon": QgsMapToolCapture.CaptureMode.CapturePolygon,
}


class AttributeFormDialog(QDialog):
    """Saisie des attributs d'une entité qu'on vient de dessiner."""

    def __init__(self, layer: QgsVectorLayer, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Nouvelle entité dans « {0} »").format(layer.name()))
        self.fields = editable_fields(layer)
        self.editors = {}
        form = QFormLayout()
        for field in self.fields:
            editor = QLineEdit(self)
            if "date" in field.typeName().lower():
                editor.setPlaceholderText(self.tr("ex. 13/12/2026"))
            elif field.isNumeric():
                editor.setPlaceholderText(self.tr("nombre"))
            self.editors[field.name()] = editor
            form.addRow(field.name() + " :", editor)
        self.error_label = QLabel(self)
        self.error_label.setStyleSheet("color: #b00020;")
        self.error_label.setWordWrap(True)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("Ajouter"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(
            self.tr("Ne pas ajouter"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        if not self.fields:
            layout.addWidget(QLabel(self.tr("Cette couche n'a pas de champ à remplir."), self))
        layout.addLayout(form)
        layout.addWidget(self.error_label)
        layout.addWidget(buttons)
        if self.fields:
            self.editors[self.fields[0].name()].setFocus()

    def values(self) -> dict:
        """Valeurs saisies, converties ; lève ``DigitizingError`` si l'une est invalide."""
        return {field.name(): parse_value(field, self.editors[field.name()].text())
                for field in self.fields}

    def accept(self) -> None:
        try:
            self.values()
        except DigitizingError as error:
            self.error_label.setText(str(error))
            return
        super().accept()


class DrawTool(QgsMapToolDigitizeFeature):
    """Outil « Dessiner » pour un type de géométrie (point, ligne ou polygone).

    Le mode de l'outil QGIS est fixé à sa création ; la fenêtre principale
    garde donc un outil par type et prend celui de la couche courante.
    """

    def __init__(self, canvas, kind: str, cad_dock: QgsAdvancedDigitizingDockWidget):
        # L'aide à la numérisation (angles, distances) de QGIS est requise par
        # l'outil ; Cafoui ne l'affiche pas pour garder l'interface simple.
        super().__init__(canvas, cad_dock, CAPTURE_MODES[kind])
        self.kind = kind

    def set_target(self, layer: QgsVectorLayer) -> None:
        """Dessine dans ``layer`` (de même type de géométrie que l'outil)."""
        self.setLayer(layer)


def make_draw_tools(canvas, parent) -> dict:
    """Un outil de dessin par type de géométrie, avec une aide à la numérisation cachée.

    ``parent`` (la fenêtre principale) détruit l'aide à la numérisation, après le
    canevas et ses outils qui s'en servent jusqu'au bout.
    """
    cad_dock = QgsAdvancedDigitizingDockWidget(canvas, parent)
    cad_dock.hide()
    tools = {kind: DrawTool(canvas, kind, cad_dock) for kind in CAPTURE_MODES}
    for tool in tools.values():
        # Le canevas (parent Qt de l'outil) le détruit ; Python ne doit pas le
        # faire une seconde fois (sinon plantage à la fermeture).
        sip.transferto(tool, canvas)
        tool.cad_dock = cad_dock
    return tools


class _DragEditTool(QgsMapTool):
    """Base des outils « Sommets » et « Déplacer » : appuyer, glisser, relâcher."""

    # Message pour l'utilisateur (erreur, consigne).
    message = pyqtSignal(str)
    # Une géométrie vient d'être modifiée.
    edited = pyqtSignal()

    def __init__(self, canvas):
        super().__init__(canvas)
        self._layer = None
        self._drag = None          # état du glissement en cours
        self.preview = QgsRubberBand(canvas, Qgis.GeometryType.Polygon)
        self.preview.setColor(QColor(230, 120, 0, 220))
        self.preview.setFillColor(QColor(230, 120, 0, 50))
        self.preview.setWidth(2)
        self.marker = QgsVertexMarker(canvas)
        self.marker.setIconType(QgsVertexMarker.IconType.ICON_BOX)
        self.marker.setColor(QColor(230, 120, 0))
        self.marker.setIconSize(12)
        self.marker.setPenWidth(2)
        self.marker.hide()
        self.setCursor(Qt.CursorShape.CrossCursor)

    def layer(self):
        return self._layer

    def set_target(self, layer: QgsVectorLayer) -> None:
        """Couche à modifier (une session de modification est ouverte au besoin)."""
        check_drawable(layer)
        self.cancel()
        self._layer = layer

    # --- outils de coordonnées ------------------------------------------
    def layer_point(self, event) -> QgsPointXY:
        """Position du clic dans le SCR de la couche (accrochée si l'accrochage est actif)."""
        return self.toLayerCoordinates(self._layer, self.snapped_map_point(event))

    def snapped_map_point(self, event) -> QgsPointXY:
        point = event.mapPoint()
        utils = self.canvas().snappingUtils()
        if utils is not None and utils.config().enabled():
            match = utils.snapToMap(point)
            # On n'accroche pas le sommet à sa propre position de départ.
            if match.isValid() and (self._drag is None
                                    or match.point() != self._drag.get("start_map")):
                return QgsPointXY(match.point())
        return QgsPointXY(point)

    def layer_tolerance(self, event) -> float:
        """Rayon de recherche (quelques pixels) exprimé en unités de la couche."""
        point = event.mapPoint()
        radius = QgsMapTool.searchRadiusMU(self.canvas())
        first = self.toLayerCoordinates(self._layer, point)
        second = self.toLayerCoordinates(self._layer, QgsPointXY(point.x() + radius, point.y()))
        return first.distance(second)

    # --- glissement -------------------------------------------------------
    def canvasPressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._layer is None:
            return
        if not self._layer.isEditable():
            self.message.emit(self.tr("La session de modification de « {0} » est fermée.")
                              .format(self._layer.name()))
            return
        self._drag = self.start_drag(event)
        if self._drag is not None:
            self._drag["start_map"] = QgsPointXY(event.mapPoint())

    def canvasMoveEvent(self, event) -> None:
        if self._drag is not None:
            geometry = self.preview_geometry(self.layer_point(event))
            self.preview.setToGeometry(geometry, self._layer)

    def canvasReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._drag is None:
            return
        point = self.layer_point(event)
        try:
            self.finish_drag(point)
        except DigitizingError as error:
            self.message.emit(str(error))
        else:
            self.edited.emit()
        finally:
            self.cancel()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and self._drag is not None:
            self.cancel()
            event.accept()
        else:
            event.ignore()

    def cancel(self) -> None:
        """Abandonne le glissement en cours."""
        self._drag = None
        self.preview.reset(Qgis.GeometryType.Polygon)
        self.marker.hide()

    def deactivate(self) -> None:
        self.cancel()
        super().deactivate()

    # --- à définir dans chaque outil ---------------------------------------
    def start_drag(self, event):
        raise NotImplementedError

    def preview_geometry(self, point: QgsPointXY) -> QgsGeometry:
        raise NotImplementedError

    def finish_drag(self, point: QgsPointXY) -> None:
        raise NotImplementedError


class VertexTool(_DragEditTool):
    """Outil « Sommets » : faire glisser un sommet d'une ligne ou d'un polygone (ou un point)."""

    def start_drag(self, event):
        found = find_vertex(self._layer, self.toLayerCoordinates(self._layer, event.mapPoint()),
                            self.layer_tolerance(event))
        if found is None:
            self.message.emit(self.tr("Aucun sommet ici : appuyez sur un sommet puis "
                                      "faites-le glisser."))
            return None
        fid, vertex, position = found
        self.marker.setCenter(self.toMapCoordinates(self._layer, position))
        self.marker.show()
        geometry = QgsGeometry(self._layer.getFeature(fid).geometry())
        return {"fid": fid, "vertex": vertex, "geometry": geometry, "position": position}

    def preview_geometry(self, point: QgsPointXY) -> QgsGeometry:
        geometry = QgsGeometry(self._drag["geometry"])
        geometry.moveVertex(point.x(), point.y(), self._drag["vertex"])
        self.marker.setCenter(self.toMapCoordinates(self._layer, point))
        return geometry

    def finish_drag(self, point: QgsPointXY) -> None:
        if point == self._drag["position"]:
            return                                   # simple clic : rien à changer
        move_vertex(self._layer, self._drag["fid"], self._drag["vertex"], point)


class MoveFeatureTool(_DragEditTool):
    """Outil « Déplacer » : faire glisser une entité entière."""

    def start_drag(self, event):
        origin = self.toLayerCoordinates(self._layer, event.mapPoint())
        fid = find_feature(self._layer, origin, self.layer_tolerance(event))
        if fid is None:
            self.message.emit(self.tr("Aucune entité ici : appuyez sur une entité puis "
                                      "faites-la glisser."))
            return None
        geometry = QgsGeometry(self._layer.getFeature(fid).geometry())
        return {"fid": fid, "origin": origin, "geometry": geometry}

    def _offset(self, point: QgsPointXY):
        return point.x() - self._drag["origin"].x(), point.y() - self._drag["origin"].y()

    def preview_geometry(self, point: QgsPointXY) -> QgsGeometry:
        geometry = QgsGeometry(self._drag["geometry"])
        geometry.translate(*self._offset(point))
        return geometry

    def finish_drag(self, point: QgsPointXY) -> None:
        dx, dy = self._offset(point)
        if dx or dy:
            move_feature(self._layer, self._drag["fid"], dx, dy)
