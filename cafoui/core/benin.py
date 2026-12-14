"""Limites administratives du Bénin : 12 départements et 77 communes, hors ligne.

Les données sont livrées avec Cafoui (``resources/data/benin_limites.gpkg``,
EPSG:32631). Elles viennent de geoBoundaries (www.geoboundaries.org), qui
redistribue des limites du domaine public (Map Maker Ltd., Stanford
EarthWorks) ; les noms ont été corrigés (accents, orthographe officielle). Le
fichier est fabriqué par ``tools/build_benin_data.py``.

Les départements sont la fusion des communes : leurs limites coïncident.
"""

import difflib
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from qgis.core import (
    Qgis,
    QgsClassificationJenks,
    QgsGradientColorRamp,
    QgsGraduatedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeatureRequest,
    QgsFillSymbol,
    QgsGeometry,
    QgsPalLayerSettings,
    QgsProcessing,
    QgsProject,
    QgsTextFormat,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)
from qgis.PyQt.QtGui import QColor, QFont

from cafoui.core.i18n import tr, tr_noop
from cafoui.resources import resource_path

DATA_PATH = resource_path("data", "benin_limites.gpkg")
COMMUNES_LAYER = "communes"
DEPARTMENTS_LAYER = "departements"
LEVELS = (COMMUNES_LAYER, DEPARTMENTS_LAYER)
BOUNDARIES_PROPERTY = "cafoui/benin_boundaries"
# Enregistré en français sur la couche ; traduit à l'affichage (tr).
SOURCE_CREDIT = tr_noop("Limites administratives : geoBoundaries (domaine public)")
# Au-delà de cette échelle (1:N), les noms des 77 communes se chevaucheraient.
COMMUNE_LABELS_MAX_SCALE = 1_500_000


class BoundariesError(Exception):
    """Erreur sur les limites du Bénin (message en français)."""


@dataclass(frozen=True)
class Commune:
    name: str            # nom officiel, ex. « Sèmè-Podji »
    department: str
    source_name: str     # nom dans la source, sans accents, ex. « Seme-Kpodji »


# ----------------------------------------------------------------------
# Noms et recherche
# ----------------------------------------------------------------------
def normalize(text: str) -> str:
    """Forme de comparaison : sans accents ni casse, tirets et apostrophes ignorés.

    ``"Sèmè-Podji"`` → ``"seme podji"`` ; ``"N'Dali"`` → ``"n dali"``.
    """
    text = unicodedata.normalize("NFD", str(text or ""))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn").lower()
    for separator in "-'’_.":
        text = text.replace(separator, " ")
    return " ".join(text.split())


def _open(level: str) -> QgsVectorLayer:
    if level not in LEVELS:
        raise BoundariesError(tr("Niveau inconnu : {0}.").format(level))
    layer = QgsVectorLayer(f"{DATA_PATH}|layername={level}", level, "ogr")
    if not layer.isValid():
        raise BoundariesError(tr("Les limites du Bénin sont introuvables ({0}).").format(DATA_PATH))
    layer.setReadOnly(True)
    return layer


@lru_cache(maxsize=1)
def communes() -> tuple:
    """Les 77 communes, triées par nom."""
    layer = _open(COMMUNES_LAYER)
    request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)
    return tuple(sorted((Commune(f["nom"], f["departement"], f["nom_source"])
                         for f in layer.getFeatures(request)), key=lambda c: normalize(c.name)))


@lru_cache(maxsize=1)
def communes_layer_cached() -> QgsVectorLayer:
    """Couche des communes ouverte une fois (pour localiser des parcelles)."""
    return _open(COMMUNES_LAYER)


@lru_cache(maxsize=1)
def departments() -> tuple:
    layer = _open(DEPARTMENTS_LAYER)
    request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)
    return tuple(sorted((f["nom"] for f in layer.getFeatures(request)), key=normalize))


def find_communes(query: str, limit: int = 10) -> list:
    """Communes correspondant à une saisie : nom exact, puis début du nom, puis contenu.

    Les accents, la casse, les tirets et l'ancien nom de la source sont ignorés
    (« seme kpodji » trouve « Sèmè-Podji »).
    """
    key = normalize(query)
    if not key:
        return []
    exact, prefix, inside = [], [], []
    for commune in communes():
        names = (normalize(commune.name), normalize(commune.source_name))
        if key in names:
            exact.append(commune)
        elif any(n.startswith(key) for n in names):
            prefix.append(commune)
        elif any(key in n for n in names):
            inside.append(commune)
    return (exact + prefix + inside)[:limit]


def resolve_commune(name: str) -> Commune:
    """La commune désignée par ``name`` ; erreur en français avec suggestions sinon."""
    key = normalize(name)
    for commune in communes():
        if key in (normalize(commune.name), normalize(commune.source_name)):
            return commune
    by_key = {normalize(c.name): c.name for c in communes()}
    close = difflib.get_close_matches(key, list(by_key), n=3, cutoff=0.6)
    if close:
        raise BoundariesError(tr("Commune inconnue : « {0} ». Vouliez-vous dire : {1} ?")
                              .format(name, ", ".join(by_key[k] for k in close)))
    raise BoundariesError(tr("Commune inconnue : « {0} ».").format(name))


# ----------------------------------------------------------------------
# Couches pour la carte
# ----------------------------------------------------------------------
def layer_title(level: str) -> str:
    return tr("Communes du Bénin") if level == COMMUNES_LAYER else tr("Départements du Bénin")


def _style(layer: QgsVectorLayer, level: str) -> None:
    """Contours sans remplissage, noms en étiquettes."""
    commune = level == COMMUNES_LAYER
    symbol = QgsFillSymbol.createSimple({
        "color": "0,0,0,0", "style": "no",
        "outline_color": "90,90,90,255" if commune else "40,40,40,255",
        "outline_width": "0.3" if commune else "0.7",
        "outline_style": "dash" if commune else "solid",
    })
    layer.renderer().setSymbol(symbol)
    settings = QgsPalLayerSettings()
    settings.fieldName = "nom"
    settings.placement = Qgis.LabelPlacement.OverPoint if hasattr(Qgis, "LabelPlacement") \
        else QgsPalLayerSettings.OverPoint
    text = QgsTextFormat()
    font = QFont()
    font.setBold(not commune)
    text.setFont(font)
    text.setSize(8 if commune else 10)
    text.setColor(QColor(60, 60, 60) if commune else QColor(20, 20, 20))
    buffer = text.buffer()
    buffer.setEnabled(True)
    buffer.setSize(0.8)
    buffer.setColor(QColor(255, 255, 255))
    text.setBuffer(buffer)
    settings.setFormat(text)
    if commune:
        settings.scaleVisibility = True
        settings.maximumScale = 1           # aucune limite en zoom avant
        settings.minimumScale = COMMUNE_LABELS_MAX_SCALE
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    layer.setLabelsEnabled(True)


def load_boundaries(level: str) -> QgsVectorLayer:
    """Couche stylée des communes ou des départements (lecture seule)."""
    from cafoui.core.web_services import ATTRIBUTION_PROPERTY

    layer = _open(level)
    layer.setName(layer_title(level))
    _style(layer, level)
    layer.setCustomProperty(BOUNDARIES_PROPERTY, level)
    layer.setCustomProperty(ATTRIBUTION_PROPERTY, SOURCE_CREDIT)
    return layer


def commune_geometry(name: str, crs: QgsCoordinateReferenceSystem = None,
                     project: QgsProject = None) -> QgsGeometry:
    """Géométrie d'une commune, dans ``crs`` (EPSG:32631 par défaut)."""
    commune = resolve_commune(name)
    layer = _open(COMMUNES_LAYER)
    request = QgsFeatureRequest().setFilterExpression(
        "\"nom\" = '{0}'".format(commune.name.replace("'", "''")))
    feature = next(layer.getFeatures(request))
    geometry = QgsGeometry(feature.geometry())
    if crs is not None and crs.isValid() and crs != layer.crs():
        context = (project or QgsProject.instance()).transformContext()
        geometry.transform(QgsCoordinateTransform(layer.crs(), crs, context))
    return geometry


def commune_layer(name: str) -> QgsVectorLayer:
    """Couche en mémoire contenant une seule commune (ex. pour découper par elle)."""
    commune = resolve_commune(name)
    source = _open(COMMUNES_LAYER)
    request = QgsFeatureRequest().setFilterExpression(
        "\"nom\" = '{0}'".format(commune.name.replace("'", "''")))
    layer = source.materialize(request)
    layer.setName(tr("Commune de {0}").format(commune.name))
    _style(layer, DEPARTMENTS_LAYER)  # contour épais, bien visible
    from cafoui.core.web_services import ATTRIBUTION_PROPERTY

    layer.setCustomProperty(ATTRIBUTION_PROPERTY, SOURCE_CREDIT)
    return layer


# ----------------------------------------------------------------------
# Résumé par commune (outil de géotraitement « by_commune »)
# ----------------------------------------------------------------------
def summary_steps(layer: QgsVectorLayer, source, field_name: str, job) -> list:
    """Étapes Processing du résumé par commune, ajoutées à ``job``.

    - points : nombre de points par commune, et somme de ``field_name`` ;
    - lignes : longueur (km) et nombre de tronçons par commune ;
    - polygones : surface (ha) et nombre de morceaux par commune.

    Toutes les communes figurent dans le résultat (0 quand il n'y a rien).
    """
    from cafoui.core.geoprocessing import (
        DEFAULT_CRS_AUTHID,
        PREVIOUS_OUTPUT,
        GeoprocessingError,
        Step,
        _uses_meters,
        overlay_in_memory,
    )

    communes_source = _open(COMMUNES_LAYER)
    job.keep_alive.append(communes_source)
    # En mémoire : l'intersection relit les communes pour chaque entité (3 fois plus rapide).
    communes_source = overlay_in_memory(communes_source, job)
    temporary = QgsProcessing.TEMPORARY_OUTPUT
    geometry = layer.geometryType()
    values = []  # (nom du champ, libellé, nombre de décimales)

    if geometry == Qgis.GeometryType.Point:
        job.steps.append(Step("native:countpointsinpolygon", {
            "POLYGONS": communes_source, "POINTS": source, "WEIGHT": None, "CLASSFIELD": None,
            "FIELD": "nombre", "OUTPUT": temporary}))
        values.append(("nombre", tr("Nombre"), 0))
        if field_name:
            index = layer.fields().indexOf(field_name)
            if index < 0:
                raise GeoprocessingError(tr("Champ inconnu : {0}").format(field_name))
            if not layer.fields().at(index).isNumeric():
                raise GeoprocessingError(tr("« {0} » n'est pas un champ numérique.")
                                         .format(field_name))
            job.steps.append(Step("native:countpointsinpolygon", {
                "POLYGONS": PREVIOUS_OUTPUT, "POINTS": source, "WEIGHT": field_name,
                "CLASSFIELD": None, "FIELD": "somme", "OUTPUT": temporary}))
            values.append(("somme", tr("Somme de {0}").format(field_name), 2))
    elif geometry in (Qgis.GeometryType.Line, Qgis.GeometryType.Polygon):
        if field_name:
            job.notes.append(tr("Le champ « {0} » n'est pas additionné : cela n'est possible "
                                "que pour des points.").format(field_name))
        job.steps.append(Step("native:intersection", {
            "INPUT": source, "OVERLAY": communes_source, "INPUT_FIELDS": [],
            "OVERLAY_FIELDS": ["nom"], "OVERLAY_FIELDS_PREFIX": "commune_",
            "OUTPUT": temporary}))
        if not _uses_meters(layer.crs()):
            job.steps.append(Step("native:reprojectlayer", {
                "INPUT": PREVIOUS_OUTPUT,
                "TARGET_CRS": QgsCoordinateReferenceSystem(DEFAULT_CRS_AUTHID),
                "OUTPUT": temporary}))
        if geometry == Qgis.GeometryType.Line:
            measure, name, label = "length($geometry) / 1000", "longueur_km", tr("Longueur (km)")
        else:
            measure, name, label = "area($geometry) / 10000", "surface_ha", tr("Surface (ha)")
        # Mesure calculée d'abord, puis géométries retirées : sinon « aggregate »
        # fusionne aussi les géométries de chaque commune, ce qui est inutile ici
        # (la géométrie vient des communes) et 10 fois plus lent.
        job.steps.append(Step("native:refactorfields", {
            "INPUT": PREVIOUS_OUTPUT, "FIELDS_MAPPING": [
                {"expression": "\"commune_nom\"", "length": 0, "name": "commune_nom",
                 "precision": 0, "type": 10},
                {"expression": measure, "length": 0, "name": name, "precision": 0, "type": 6},
            ], "OUTPUT": temporary}))
        job.steps.append(Step("native:dropgeometries", {
            "INPUT": PREVIOUS_OUTPUT, "OUTPUT": temporary}))
        job.steps.append(Step("native:aggregate", {
            "INPUT": PREVIOUS_OUTPUT, "GROUP_BY": "\"commune_nom\"",
            "AGGREGATES": [
                {"aggregate": "first_value", "delimiter": ",", "input": "\"commune_nom\"",
                 "length": 0, "name": "commune_nom", "precision": 0, "type": 10},
                {"aggregate": "sum", "delimiter": ",", "input": f"\"{name}\"",
                 "length": 0, "name": name, "precision": 0, "type": 6},
                {"aggregate": "count", "delimiter": ",", "input": "1",
                 "length": 0, "name": "nombre", "precision": 0, "type": 2},
            ],
            "OUTPUT": temporary}))
        job.steps.append(Step("native:joinattributestable", {
            "INPUT": communes_source, "FIELD": "nom", "INPUT_2": PREVIOUS_OUTPUT,
            "FIELD_2": "commune_nom", "FIELDS_TO_COPY": [name, "nombre"], "METHOD": 1,
            "DISCARD_NONMATCHING": False, "PREFIX": "", "OUTPUT": temporary}))
        values = [(name, label, 3), ("nombre", tr("Nombre d'entités"), 0)]
    else:
        raise GeoprocessingError(tr("« {0} » n'a pas de géométrie.").format(layer.name()))

    # Dernière étape : champs dans l'ordre, valeurs vides remplacées par 0.
    mapping = [
        {"expression": "\"nom\"", "length": 0, "name": "nom", "precision": 0, "type": 10},
        {"expression": "\"departement\"", "length": 0, "name": "departement", "precision": 0,
         "type": 10},
    ]
    for name, _label, decimals in values:
        mapping.append({
            "expression": f"round(coalesce(\"{name}\", 0), {decimals})",
            "length": 0, "name": name, "precision": decimals,
            "type": 2 if decimals == 0 else 6,
        })
    job.steps.append(Step("native:refactorfields", {
        "INPUT": PREVIOUS_OUTPUT, "FIELDS_MAPPING": mapping, "OUTPUT": temporary}))
    job.table_fields = [("nom", tr("Commune")), ("departement", tr("Département"))] + \
        [(name, label) for name, label, _decimals in values]
    job.output_name = tr("{0} — résumé par commune").format(layer.name())
    return job.steps


def style_summary(layer: QgsVectorLayer, field_name: str, classes: int = 5) -> None:
    """Carte choroplèthe : classes de Jenks (seuils naturels), dégradé orangé."""
    renderer = QgsGraduatedSymbolRenderer(field_name)
    renderer.setClassificationMethod(QgsClassificationJenks())
    renderer.setSourceSymbol(QgsFillSymbol.createSimple({
        "color": "255,255,255,255", "outline_color": "110,110,110,255",
        "outline_width": "0.2"}))
    renderer.setSourceColorRamp(QgsGradientColorRamp(QColor(254, 237, 222),
                                                     QColor(166, 54, 3)))
    renderer.updateClasses(layer, classes)
    layer.setRenderer(renderer)
    layer.setOpacity(0.8)


def summary_table(layer: QgsVectorLayer, table_fields: list) -> tuple:
    """(en-têtes, lignes) du résumé, triées par la première valeur, décroissante."""
    headers = [label for _name, label in table_fields]
    names = [name for name, _label in table_fields]
    rows = [[feature[name] for name in names] for feature in layer.getFeatures()]
    rows.sort(key=lambda row: (-(row[2] or 0), normalize(row[0])))
    return headers, rows
