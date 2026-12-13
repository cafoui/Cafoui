"""Description du projet envoyée à Kpanlingan.

Kpanlingan a besoin de savoir quelles couches et quels champs existent pour
proposer un plan. On ne lui envoie qu'une **description** : noms des couches,
types de géométrie, noms et types des champs, SCR, nombres d'entités.
**Aucune entité, aucune valeur attributaire et aucune coordonnée ne quitte
l'ordinateur.**
"""

from qgis.core import Qgis, QgsMapLayer

from cafoui.core.geoprocessing import is_temporary_result
from cafoui.core.layers import is_basemap

# Au-delà, on tronque la liste des champs (couches très larges).
MAX_FIELDS = 60

_GEOMETRY_NAMES = {
    Qgis.GeometryType.Point: "point",
    Qgis.GeometryType.Line: "ligne",
    Qgis.GeometryType.Polygon: "polygone",
    Qgis.GeometryType.Null: "aucune",
    Qgis.GeometryType.Unknown: "inconnue",
}


def _field_type(field) -> str:
    if field.isNumeric():
        return "nombre"
    name = field.typeName().lower()
    if "date" in name or "time" in name:
        return "date"
    return "texte"


def describe_layer(layer) -> dict:
    """Description d'une couche, sans aucune donnée."""
    description = {"nom": layer.name(), "scr": layer.crs().authid() or "inconnu"}
    if not layer.isValid():
        description["type"] = "indisponible"
        return description
    if layer.type() == QgsMapLayer.LayerType.VectorLayer:
        fields = layer.fields()
        description.update({
            "type": "vecteur",
            "geometrie": _GEOMETRY_NAMES.get(layer.geometryType(), "inconnue"),
            "entites": layer.featureCount(),
            "entites_selectionnees": layer.selectedFeatureCount(),
            "champs": [{"nom": f.name(), "type": _field_type(f)}
                       for f in list(fields)[:MAX_FIELDS]],
        })
        if fields.count() > MAX_FIELDS:
            description["champs_non_listes"] = fields.count() - MAX_FIELDS
        if is_temporary_result(layer):
            description["resultat_temporaire"] = True
    elif layer.type() == QgsMapLayer.LayerType.RasterLayer:
        description["type"] = "fond de carte" if is_basemap(layer) else "raster"
        if not is_basemap(layer):
            description["bandes"] = layer.bandCount()
    else:
        description["type"] = "autre"
    return description


def describe_project(project) -> dict:
    """Description du projet : SCR et couches (dans l'ordre du panneau Contenu)."""
    layers = []
    for node in project.layerTreeRoot().findLayers():
        layer = node.layer()
        if layer is None:
            continue
        description = describe_layer(layer)
        if not node.isVisible():
            description["masquee"] = True
        layers.append(description)
    return {"scr_du_projet": project.crs().authid(), "couches": layers}
