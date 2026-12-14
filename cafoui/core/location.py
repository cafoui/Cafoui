"""Sélection par localisation : choisir des entités d'après leur position par
rapport à une autre couche.

Exemples : les écoles **dans** la commune d'Abomey-Calavi ; les parcelles qui
**touchent** une route ; les forages **à moins de** 500 m d'une rivière ; les
villages **hors** des zones inondables.

Les calculs se font dans un SCR en mètres : celui de la couche s'il est
projeté, sinon UTM 31N (EPSG:32631). Un index spatial limite les
comparaisons aux entités proches (rapide même sur de grosses couches).
"""

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeatureRequest,
    QgsGeometry,
    QgsProject,
    QgsSpatialIndex,
    QgsVectorLayer,
)

from cafoui.core.attributes import SELECT_MODES
from cafoui.core.i18n import tr, tr_noop
from cafoui.core.project import DEFAULT_CRS_AUTHID

# Relation → libellé (« les entités qui … la couche de référence »)
RELATIONS = {
    "intersects": tr_noop("touchent ou recoupent"),
    "within": tr_noop("sont entièrement dans"),
    "near": tr_noop("sont à moins de … de"),
    "outside": tr_noop("ne touchent pas"),
}


class LocationError(Exception):
    """Erreur expliquée à l'utilisateur, en français."""


def relation_label(relation: str) -> str:
    return tr(RELATIONS[relation])


def _work_crs(layer: QgsVectorLayer) -> QgsCoordinateReferenceSystem:
    crs = layer.crs()
    if crs.isValid() and not crs.isGeographic():
        return crs
    return QgsCoordinateReferenceSystem(DEFAULT_CRS_AUTHID)


def _geometries(layer: QgsVectorLayer, crs, project, only_selected: bool) -> dict:
    transform = QgsCoordinateTransform(layer.crs(), crs, project.transformContext())
    request = QgsFeatureRequest().setNoAttributes()
    features = layer.getSelectedFeatures(request) if only_selected else layer.getFeatures(request)
    result = {}
    for feature in features:
        if not feature.hasGeometry():
            continue
        geometry = QgsGeometry(feature.geometry())
        geometry.transform(transform)
        result[feature.id()] = geometry
    return result


def find_by_location(layer: QgsVectorLayer, reference: QgsVectorLayer, relation: str,
                     distance: float = 0.0, only_selected_reference: bool = False,
                     project: QgsProject = None) -> list:
    """Identifiants des entités de ``layer`` en ``relation`` avec ``reference``."""
    project = project or QgsProject.instance()
    for item in (layer, reference):
        if not isinstance(item, QgsVectorLayer) or not item.isValid() or not item.isSpatial():
            raise LocationError(tr("Choisissez deux couches vecteur avec des géométries."))
    if relation not in RELATIONS:
        raise LocationError(tr("Relation inconnue : {0}").format(relation))
    if relation == "near" and distance <= 0:
        raise LocationError(tr("La distance doit être positive."))
    if only_selected_reference and not reference.selectedFeatureCount():
        raise LocationError(tr("Aucune entité n'est sélectionnée dans « {0} ».")
                            .format(reference.name()))

    crs = _work_crs(layer)
    references = _geometries(reference, crs, project, only_selected_reference)
    index = QgsSpatialIndex()
    for fid, geometry in references.items():
        index.addFeature(fid, geometry.boundingBox())
    margin = distance if relation == "near" else 0.0

    found = []
    for fid, geometry in _geometries(layer, crs, project, False).items():
        box = geometry.boundingBox()
        box.grow(margin)
        candidates = [references[i] for i in index.intersects(box)]
        if relation == "near":
            hit = any(geometry.distance(other) <= distance for other in candidates)
        elif relation == "within":
            # Dans la réunion des références : une route qui passe d'une commune
            # à l'autre est bien « dans » le département.
            hit = bool(candidates) and geometry.within(
                QgsGeometry.unaryUnion(candidates) if len(candidates) > 1 else candidates[0])
        else:
            touches = any(geometry.intersects(other) for other in candidates)
            hit = touches if relation == "intersects" else not touches
        if hit:
            found.append(fid)
    return found


def select_by_location(layer: QgsVectorLayer, reference: QgsVectorLayer, relation: str,
                       distance: float = 0.0, mode: str = "new",
                       only_selected_reference: bool = False, project: QgsProject = None) -> int:
    """Sélectionne dans ``layer`` ; retourne le nombre d'entités sélectionnées ensuite."""
    if mode not in SELECT_MODES:
        raise LocationError(tr("Mode de sélection inconnu : {0}").format(mode))
    ids = find_by_location(layer, reference, relation, distance, only_selected_reference,
                           project)
    layer.selectByIds(ids, SELECT_MODES[mode])
    return layer.selectedFeatureCount()
