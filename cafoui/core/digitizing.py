"""Édition des géométries : ajout, déplacement et suppression d'entités.

Toutes les modifications passent par la session de modification de la couche :
elles s'annulent avec Ctrl+Z, s'enregistrent ou s'abandonnent comme les
modifications d'attributs.
"""

from qgis.core import (
    Qgis,
    QgsFeature,
    QgsFeatureRequest,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsRectangle,
    QgsSnappingConfig,
    QgsTolerance,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QDate

from cafoui.core.attributes import FieldEditError, parse_number, qt_field_types, start_editing
from cafoui.core.i18n import tr

# Formats de date acceptés à la saisie.
DATE_FORMATS = ("yyyy-MM-dd", "dd/MM/yyyy", "d/M/yyyy")


class DigitizingError(Exception):
    """Erreur d'édition, avec un message en français pour l'utilisateur."""


def geometry_kind(layer: QgsVectorLayer) -> str:
    """« point », « line », « polygon », ou "" si la couche n'a pas de géométrie."""
    return {Qgis.GeometryType.Point: "point", Qgis.GeometryType.Line: "line",
            Qgis.GeometryType.Polygon: "polygon"}.get(layer.geometryType(), "")


def check_drawable(layer) -> None:
    """Vérifie qu'on peut dessiner dans ``layer`` ; lève ``DigitizingError`` sinon."""
    if not isinstance(layer, QgsVectorLayer):
        raise DigitizingError(tr("Choisissez d'abord une couche vecteur dans le panneau Contenu."))
    if not geometry_kind(layer):
        raise DigitizingError(tr("« {0} » n'a pas de géométrie : on ne peut pas y dessiner.")
                              .format(layer.name()))
    try:
        start_editing(layer)
    except FieldEditError as error:
        raise DigitizingError(str(error)) from None


def editable_fields(layer: QgsVectorLayer) -> list:
    """Champs à saisir dans le formulaire (l'identifiant automatique est exclu)."""
    provider = layer.dataProvider()
    primary_keys = set(provider.pkAttributeIndexes()) if provider else set()
    return [field for index, field in enumerate(layer.fields())
            if index not in primary_keys and field.name().lower() != "fid"]


def parse_value(field, text: str):
    """Valeur d'un champ à partir du texte saisi (vide → valeur nulle).

    Les nombres acceptent la virgule (« 12,5 ») ; les dates, « 2026-12-13 »
    ou « 13/12/2026 ».
    """
    text = (text or "").strip()
    if not text:
        return None
    if field.isNumeric():
        try:
            number = parse_number(text)
        except FieldEditError:
            raise DigitizingError(tr("« {0} » : « {1} » n'est pas un nombre.")
                                  .format(field.name(), text)) from None
        if field.type() != qt_field_types()["decimal"]:   # entier (32 ou 64 bits)
            if not number.is_integer():
                raise DigitizingError(tr("« {0} » attend un nombre entier.").format(field.name()))
            return int(number)
        return number
    if "date" in field.typeName().lower():
        for date_format in DATE_FORMATS:
            date = QDate.fromString(text, date_format)
            if date.isValid():
                return date
        raise DigitizingError(tr("« {0} » : « {1} » n'est pas une date (ex. 13/12/2026).")
                              .format(field.name(), text))
    return text


def add_drawn_feature(layer: QgsVectorLayer, geometry: QgsGeometry, values: dict = None) -> QgsFeature:
    """Ajoute une entité dessinée ; ``values`` : {nom du champ: valeur}.

    Retourne l'entité ajoutée. Une seule étape d'annulation (Ctrl+Z).
    """
    check_drawable(layer)
    if geometry is None or geometry.isNull() or geometry.isEmpty():
        raise DigitizingError(tr("La géométrie dessinée est vide."))
    if geometry.type() != layer.geometryType():
        raise DigitizingError(tr("La géométrie dessinée ne correspond pas au type de « {0} ».")
                              .format(layer.name()))
    if not geometry.isGeosValid() and geometry.type() == Qgis.GeometryType.Polygon:
        raise DigitizingError(tr("Le polygone dessiné se recoupe lui-même : redessinez-le."))
    feature = QgsFeature(layer.fields())
    feature.setGeometry(geometry)
    for name, value in (values or {}).items():
        index = layer.fields().indexOf(name)
        if index < 0:
            raise DigitizingError(tr("Champ inconnu : {0}").format(name))
        feature.setAttribute(index, value)
    layer.beginEditCommand(tr("Ajouter une entité"))
    if not layer.addFeature(feature):
        layer.destroyEditCommand()
        raise DigitizingError(tr("L'entité n'a pas pu être ajoutée à « {0} ».").format(layer.name()))
    layer.endEditCommand()
    layer.triggerRepaint()
    return feature


# ----------------------------------------------------------------------
# Modifier : sommets, déplacement, suppression
# ----------------------------------------------------------------------
def _features_near(layer: QgsVectorLayer, point: QgsPointXY, tolerance: float):
    """Entités dont l'emprise touche un carré de côté 2 × ``tolerance`` autour du point."""
    box = QgsRectangle(point.x() - tolerance, point.y() - tolerance,
                       point.x() + tolerance, point.y() + tolerance)
    request = QgsFeatureRequest().setFilterRect(box).setNoAttributes()
    return layer.getFeatures(request)


def find_vertex(layer: QgsVectorLayer, point: QgsPointXY, tolerance: float):
    """Sommet le plus proche de ``point`` à moins de ``tolerance`` (unités de la couche).

    Retourne ``(identifiant de l'entité, numéro du sommet, position)`` ou ``None``.
    """
    best = None
    for feature in _features_near(layer, point, tolerance):
        geometry = feature.geometry()
        if geometry.isNull():
            continue
        vertex, index, _before, _after, squared = geometry.closestVertex(point)
        if index >= 0 and squared <= tolerance ** 2 and (best is None or squared < best[0]):
            best = (squared, feature.id(), index, QgsPointXY(vertex))
    return best[1:] if best else None


def find_feature(layer: QgsVectorLayer, point: QgsPointXY, tolerance: float):
    """Identifiant de l'entité sous ``point`` (ou la plus proche à moins de ``tolerance``)."""
    target = QgsGeometry.fromPointXY(point)
    best = None
    for feature in _features_near(layer, point, tolerance):
        geometry = feature.geometry()
        if geometry.isNull():
            continue
        distance = geometry.distance(target)      # 0 à l'intérieur d'un polygone
        if distance <= tolerance and (best is None or distance < best[0]):
            best = (distance, feature.id())
    return best[1] if best else None


def _change_geometry(layer: QgsVectorLayer, fid: int, geometry: QgsGeometry, label: str) -> None:
    """Remplace la géométrie d'une entité, en une étape d'annulation."""
    if geometry.type() == Qgis.GeometryType.Polygon and not geometry.isGeosValid():
        raise DigitizingError(tr("Le polygone obtenu se recouperait lui-même : "
                                 "modification refusée."))
    layer.beginEditCommand(label)
    if not layer.changeGeometry(fid, geometry):
        layer.destroyEditCommand()
        raise DigitizingError(tr("La géométrie n'a pas pu être modifiée."))
    layer.endEditCommand()
    layer.triggerRepaint()


def _feature_geometry(layer: QgsVectorLayer, fid: int) -> QgsGeometry:
    check_drawable(layer)
    feature = layer.getFeature(fid)
    if not feature.isValid() or feature.geometry().isNull():
        raise DigitizingError(tr("Entité introuvable dans « {0} ».").format(layer.name()))
    return QgsGeometry(feature.geometry())


def move_vertex(layer: QgsVectorLayer, fid: int, vertex: int, point: QgsPointXY) -> None:
    """Déplace le sommet ``vertex`` de l'entité ``fid`` vers ``point`` (unités de la couche)."""
    geometry = _feature_geometry(layer, fid)
    if not geometry.moveVertex(point.x(), point.y(), vertex):
        raise DigitizingError(tr("Ce sommet n'existe pas."))
    _change_geometry(layer, fid, geometry, tr("Déplacer un sommet"))


def move_feature(layer: QgsVectorLayer, fid: int, dx: float, dy: float) -> None:
    """Décale l'entité ``fid`` de ``dx``, ``dy`` (unités de la couche)."""
    geometry = _feature_geometry(layer, fid)
    geometry.translate(dx, dy)
    _change_geometry(layer, fid, geometry, tr("Déplacer une entité"))


def delete_selected(layer) -> int:
    """Supprime les entités sélectionnées (une étape d'annulation) ; retourne leur nombre."""
    check_drawable(layer)
    ids = layer.selectedFeatureIds()
    if not ids:
        raise DigitizingError(tr("Aucune entité sélectionnée dans « {0} » : sélectionnez "
                                 "d'abord celles à supprimer.").format(layer.name()))
    layer.beginEditCommand(tr("Supprimer {0} entité(s)").format(len(ids)))
    if not layer.deleteFeatures(ids):
        layer.destroyEditCommand()
        raise DigitizingError(tr("Les entités n'ont pas pu être supprimées."))
    layer.endEditCommand()
    layer.triggerRepaint()
    return len(ids)


# ----------------------------------------------------------------------
# Accrochage (« snapping ») : les clics se collent aux sommets et aux bords voisins
# ----------------------------------------------------------------------
SNAPPING_TOLERANCE_PX = 12


def snapping_enabled(project: QgsProject) -> bool:
    return project.snappingConfig().enabled()


def set_snapping(project: QgsProject, enabled: bool) -> None:
    """Active l'accrochage aux sommets et segments de toutes les couches (12 pixels).

    Le réglage est enregistré avec le projet.
    """
    config = QgsSnappingConfig(project.snappingConfig())
    config.setEnabled(enabled)
    if enabled:
        config.setMode(Qgis.SnappingMode.AllLayers)
        config.setTypeFlag(Qgis.SnappingTypes(Qgis.SnappingType.Vertex | Qgis.SnappingType.Segment))
        config.setTolerance(SNAPPING_TOLERANCE_PX)
        config.setUnits(QgsTolerance.UnitType.Pixels)
    project.setSnappingConfig(config)
