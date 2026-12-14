"""Données OpenStreetMap hors ligne (module 23).

On lit un extrait OpenStreetMap déjà téléchargé (``.osm.pbf`` ou ``.osm``, par
exemple l'extrait du Bénin de Geofabrik) avec le lecteur « OSM » de GDAL, sans
Internet. Les objets sont triés par thème (routes, bâtiments, écoles, santé,
marchés, localités, cours d'eau, plans d'eau), gardés s'ils touchent la zone
choisie (une commune, l'emprise de la carte, des polygones) et écrits dans un
GeoPackage en UTM 31N, une couche par thème.

Choix techniques :
- le fichier est lu **une seule fois** (lecture « entrelacée » de GDAL, qui rend les
  points, les lignes et les polygones au fil du fichier) ; lire chaque couche à
  part relirait tout le fichier à chaque fois ;
- CGIS fournit sa propre configuration (``resources/osm/osmconf.ini``) : seules
  les étiquettes utiles deviennent des champs, les autres sont ignorées ;
- un objet qui touche la zone est gardé entier (une route n'est pas coupée à la
  limite de la commune : le réseau reste continu pour le module 22).

Les données OpenStreetMap sont © les contributeurs d'OpenStreetMap, sous licence
ODbL : la mention est attachée à chaque couche produite."""

import os
import re
from dataclasses import dataclass, field

from qgis.core import (
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFillSymbol,
    QgsGeometry,
    QgsLineSymbol,
    QgsMarkerSymbol,
    QgsProject,
    QgsRectangle,
    QgsRendererCategory,
    QgsVectorLayer,
)

from cafoui.core.i18n import tr, tr_noop
from cafoui.resources import resource_path

WORK_CRS = "EPSG:32631"
OSM_CRS = "EPSG:4326"
CONFIG_PATH = resource_path("osm", "osmconf.ini")
OSM_PROPERTY = "cafoui/osm"
SOURCE_SETTING = "cafoui/osmSource"          # dernier extrait choisi (réglages QGIS)
SOURCE_CREDIT = tr_noop("© les contributeurs d'OpenStreetMap (ODbL)")
EXTENSIONS = (".pbf", ".osm")

# Valeurs OpenStreetMap retenues pour chaque thème.
ROAD_TYPES = ("motorway", "trunk", "primary", "secondary", "tertiary", "motorway_link",
              "trunk_link", "primary_link", "secondary_link", "tertiary_link", "unclassified",
              "residential", "living_street", "service", "road", "track", "path", "footway",
              "pedestrian", "cycleway", "bridleway", "steps")
SCHOOL_TYPES = ("school", "kindergarten", "college", "university")
HEALTH_TYPES = ("hospital", "clinic", "doctors", "dentist", "pharmacy", "health_post")
PLACE_TYPES = ("city", "town", "village", "hamlet", "suburb", "quarter", "neighbourhood",
               "isolated_dwelling", "locality")
WATERWAY_TYPES = ("river", "stream", "canal", "drain", "ditch")


@dataclass(frozen=True)
class Theme:
    key: str              # nom de la couche du GeoPackage
    title: str            # titre (à traduire)
    geometry: str         # "point", "line" ou "polygon"
    sources: tuple        # couches OSM lues : points, lines, multipolygons


THEMES = {theme.key: theme for theme in (
    Theme("routes", tr_noop("Routes"), "line", ("lines",)),
    Theme("batiments", tr_noop("Bâtiments"), "polygon", ("multipolygons",)),
    Theme("ecoles", tr_noop("Écoles"), "point", ("points", "multipolygons")),
    Theme("sante", tr_noop("Santé"), "point", ("points", "multipolygons")),
    Theme("marches", tr_noop("Marchés"), "point", ("points", "multipolygons")),
    Theme("localites", tr_noop("Localités"), "point", ("points", "multipolygons")),
    Theme("cours_eau", tr_noop("Cours d'eau"), "line", ("lines",)),
    Theme("plans_eau", tr_noop("Plans d'eau"), "polygon", ("multipolygons",)),
)}
# Thèmes cochés par défaut : les bâtiments sont très nombreux (choisir une commune).
DEFAULT_THEMES = ("routes", "ecoles", "sante", "marches", "localites", "cours_eau")


class OsmError(Exception):
    """Erreur lisible par l'utilisateur."""


def theme_title(key: str) -> str:
    return tr(THEMES[key].title)


def is_osm_file(path: str) -> bool:
    return bool(path) and path.lower().endswith(EXTENSIONS)


def last_source() -> str:
    """Dernier extrait utilisé (dialogue ou Kpanlingan), « » si aucun."""
    from qgis.core import QgsSettings

    return QgsSettings().value(SOURCE_SETTING, "") or ""


def remember_source(path: str) -> None:
    from qgis.core import QgsSettings

    QgsSettings().setValue(SOURCE_SETTING, path)


# ----------------------------------------------------------------------
# Tri d'un objet OSM
# ----------------------------------------------------------------------
def classify(source: str, tags: dict) -> list:
    """Thèmes d'un objet : [(thème, type)] ; ``source`` = couche OSM, ``tags`` =
    étiquettes lues (valeurs absentes = None)."""
    found = []
    highway, amenity = tags.get("highway"), tags.get("amenity")
    if source == "lines":
        if highway in ROAD_TYPES:
            found.append(("routes", highway))
        if tags.get("waterway") in WATERWAY_TYPES:
            found.append(("cours_eau", tags["waterway"]))
        return found
    if source == "multipolygons":
        if tags.get("building"):
            found.append(("batiments", tags["building"]))
        if tags.get("natural") == "water" or tags.get("water") or \
                tags.get("landuse") in ("reservoir", "basin"):
            found.append(("plans_eau", tags.get("water") or tags.get("landuse")
                          or tags["natural"]))
    if amenity in SCHOOL_TYPES:
        found.append(("ecoles", amenity))
    if amenity in HEALTH_TYPES or tags.get("healthcare"):
        found.append(("sante", amenity if amenity in HEALTH_TYPES else tags["healthcare"]))
    if amenity == "marketplace":
        found.append(("marches", "marketplace"))
    if tags.get("place") in PLACE_TYPES and (source == "points" or not found):
        found.append(("localites", tags["place"]))
    return found


def parse_speed(value) -> int:
    """« 50 », « 50 km/h », « 30 mph » → km/h ; sinon None."""
    match = re.match(r"\s*(\d+(?:[.,]\d+)?)\s*(mph|km/h|kmh)?", str(value or ""))
    if not match:
        return None
    speed = float(match.group(1).replace(",", "."))
    if match.group(2) == "mph":
        speed *= 1.609
    return int(round(speed)) if speed > 0 else None


def road_speed(highway: str, maxspeed) -> int:
    """Vitesse de la route : limitation affichée, sinon vitesse type (module 22)."""
    from cafoui.core.network import DEFAULT_SPEED, OSM_SPEEDS

    return parse_speed(maxspeed) or int(OSM_SPEEDS.get(highway, DEFAULT_SPEED))


# ----------------------------------------------------------------------
# Zone d'extraction (toujours en EPSG:4326, comme les données OSM)
# ----------------------------------------------------------------------
def _to_osm(geometry: QgsGeometry, crs, project=None) -> QgsGeometry:
    geometry = QgsGeometry(geometry)
    target = QgsCoordinateReferenceSystem(OSM_CRS)
    if crs is not None and crs.isValid() and crs != target:
        context = (project or QgsProject.instance()).transformContext()
        geometry.transform(QgsCoordinateTransform(crs, target, context))
    return geometry


def zone_from_commune(name: str) -> QgsGeometry:
    from cafoui.core.benin import BoundariesError, commune_geometry

    try:
        return commune_geometry(name, QgsCoordinateReferenceSystem(OSM_CRS))
    except BoundariesError as error:
        raise OsmError(str(error)) from None


def zone_from_extent(extent: QgsRectangle, crs, project=None) -> QgsGeometry:
    return _to_osm(QgsGeometry.fromRect(extent), crs, project)


def zone_from_layer(layer: QgsVectorLayer, only_selected: bool = False,
                    project=None) -> QgsGeometry:
    """Union des polygones de ``layer`` (ou de leur emprise pour des points et lignes)."""
    from qgis.core import Qgis

    features = layer.selectedFeatures() if only_selected else layer.getFeatures()
    geometries = [QgsGeometry(f.geometry()) for f in features
                  if f.hasGeometry() and not f.geometry().isEmpty()]
    if not geometries:
        raise OsmError(tr("« {0} » ne contient aucune géométrie pour délimiter la zone.")
                       .format(layer.name()))
    if layer.geometryType() == Qgis.GeometryType.Polygon:
        zone = QgsGeometry.unaryUnion(geometries)
    else:
        extent = QgsRectangle(geometries[0].boundingBox())
        for geometry in geometries[1:]:
            extent.combineExtentWith(geometry.boundingBox())
        extent.grow(1.0 if layer.crs().isGeographic() is False else 1e-5)
        zone = QgsGeometry.fromRect(extent)
    return _to_osm(zone, layer.crs(), project)


# ----------------------------------------------------------------------
# Extraction
# ----------------------------------------------------------------------
@dataclass
class OsmResult:
    path: str = ""
    counts: dict = field(default_factory=dict)       # thème → nombre d'objets
    read: int = 0                                    # objets OSM lus (dans l'emprise)

    def total(self) -> int:
        return sum(self.counts.values())

    def message(self) -> str:
        if not self.total():
            return tr("Aucun objet des thèmes choisis dans la zone.")
        parts = [tr("{0} : {1}").format(theme_title(key), count)
                 for key, count in self.counts.items() if count]
        return tr("{0} objet(s) extraits — {1}.").format(self.total(), " ; ".join(parts))


_FIELDS = {
    "routes": ("osm_id", "nom", "highway", "vitesse", "revetement", "ref"),
    "batiments": ("osm_id", "nom", "type"),
}
_DEFAULT_FIELDS = ("osm_id", "nom", "type")


def _fields(theme: str) -> tuple:
    return _FIELDS.get(theme, _DEFAULT_FIELDS)


def _open_source(path: str):
    from osgeo import gdal

    if not path or not os.path.isfile(path):
        raise OsmError(tr("Fichier introuvable : « {0} ».").format(path))
    if not is_osm_file(path):
        raise OsmError(tr("« {0} » n'est pas un extrait OpenStreetMap (.osm.pbf ou .osm).")
                       .format(os.path.basename(path)))
    gdal.UseExceptions()
    try:
        dataset = gdal.OpenEx(path, gdal.OF_VECTOR, allowed_drivers=["OSM"],
                              open_options=[f"CONFIG_FILE={CONFIG_PATH}"])
    except RuntimeError as error:
        raise OsmError(tr("Lecture impossible de « {0} » : {1}")
                       .format(os.path.basename(path), error)) from None
    if dataset is None:     # pragma: no cover - selon la version de GDAL
        raise OsmError(tr("Lecture impossible de « {0} ».").format(os.path.basename(path)))
    return dataset


def _create_output(path: str, themes: list):
    """GeoPackage vide, une couche par thème, en UTM 31N."""
    from osgeo import ogr, osr

    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError as error:
            raise OsmError(tr("Impossible de remplacer « {0} » : {1}").format(path, error)) \
                from None
    driver = ogr.GetDriverByName("GPKG")
    target = driver.CreateDataSource(path)
    if target is None:
        raise OsmError(tr("Impossible de créer « {0} ».").format(path))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32631)
    kinds = {"point": ogr.wkbPoint, "line": ogr.wkbLineString, "polygon": ogr.wkbMultiPolygon}
    layers = {}
    for key in themes:
        layer = target.CreateLayer(key, srs, kinds[THEMES[key].geometry])
        for name in _fields(key):
            layer.CreateField(ogr.FieldDefn(name, ogr.OFTInteger if name == "vitesse"
                                            else ogr.OFTString))
        layers[key] = layer
    target.StartTransaction()       # une seule transaction pour tout le fichier : rapide
    return target, layers


def _shape(geometry, theme: str):
    """Géométrie OGR adaptée au thème (point intérieur d'un polygone, multipolygone…)."""
    from osgeo import ogr

    kind = THEMES[theme].geometry
    flat = ogr.GT_Flatten(geometry.GetGeometryType())
    if kind == "point":
        if flat == ogr.wkbPoint:
            return geometry.Clone()
        return geometry.PointOnSurface()
    if kind == "polygon":
        return ogr.ForceToMultiPolygon(geometry.Clone())
    if flat == ogr.wkbLineString:
        return geometry.Clone()
    return None             # multiligne (relation) : ignorée


def extract(source_path: str, output_path: str, themes=DEFAULT_THEMES,
            zone: QgsGeometry = None, progress=None, cancelled=None) -> OsmResult:
    """Extrait les ``themes`` de ``source_path`` qui touchent ``zone`` (EPSG:4326,
    ``None`` = tout le fichier) dans le GeoPackage ``output_path``.

    ``progress(pourcentage)`` est appelé au fil de la lecture ; ``cancelled()`` vrai
    arrête l'extraction (``OsmError``)."""
    from osgeo import ogr, osr

    themes = [key for key in THEMES if key in set(themes or ())]
    if not themes:
        raise OsmError(tr("Choisissez au moins un thème."))
    if zone is not None and (zone.isNull() or zone.isEmpty()):
        raise OsmError(tr("La zone d'extraction est vide."))
    dataset = _open_source(source_path)
    sources = {source for key in themes for source in THEMES[key].sources}
    zone_ogr = ogr.CreateGeometryFromWkb(bytes(zone.asWkb())) if zone is not None else None
    columns = {}       # couche OSM → [(étiquette, index du champ)] : lecture par index, rapide
    for index in range(dataset.GetLayerCount()):
        layer = dataset.GetLayer(index)
        definition = layer.GetLayerDefn()
        columns[layer.GetName()] = [(name, definition.GetFieldIndex(name)) for name in _TAGS
                                    if definition.GetFieldIndex(name) >= 0]
        if layer.GetName() not in sources:
            # Couche inutile : un filtre impossible évite de construire ses objets.
            layer.SetAttributeFilter("osm_id IS NULL")
        elif zone_ogr is not None:
            layer.SetSpatialFilter(_rectangle(zone_ogr))

    wgs84 = osr.SpatialReference()
    wgs84.ImportFromEPSG(4326)
    wgs84.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    utm = osr.SpatialReference()
    utm.ImportFromEPSG(32631)
    transform = osr.CoordinateTransformation(wgs84, utm)

    target, outputs = _create_output(output_path, themes)
    result = OsmResult(output_path, {key: 0 for key in themes})
    last = -1
    complete = False
    try:
        dataset.ResetReading()
        while True:
            feature, layer, pct = dataset.GetNextFeature(include_layer=True, include_pct=True)
            if feature is None:
                break
            if progress is not None and int(pct * 100) != last:
                last = int(pct * 100)
                progress(last)
                if cancelled is not None and cancelled():
                    raise OsmError(tr("Extraction annulée."))
            source = layer.GetName()
            if source not in sources:
                continue
            geometry = feature.GetGeometryRef()
            if geometry is None:
                continue
            tags = {name: feature.GetFieldAsString(index) or None
                    for name, index in columns[source]}
            found = [(key, kind) for key, kind in classify(source, tags)
                     if key in outputs and source in THEMES[key].sources]
            if not found:
                continue
            result.read += 1
            if zone_ogr is not None and not zone_ogr.Intersects(geometry):
                continue
            for key, kind in found:
                shape = _shape(geometry, key)
                if shape is None:
                    continue
                shape.Transform(transform)
                _write(outputs[key], key, shape, tags, kind)
                result.counts[key] += 1
        complete = True
    finally:
        target.CommitTransaction()
        outputs.clear()
        del target                # ferme le GeoPackage
        del dataset
        if not complete and os.path.exists(output_path):
            os.remove(output_path)    # pas de fichier à moitié écrit
    return result


_TAGS = ("osm_id", "name", "highway", "maxspeed", "surface", "ref", "building", "amenity",
         "healthcare", "place", "waterway", "natural", "water", "landuse")


def _rectangle(geometry):
    """Rectangle OGR de l'emprise de ``geometry`` (filtre rapide du lecteur OSM)."""
    from osgeo import ogr

    x_min, x_max, y_min, y_max = geometry.GetEnvelope()
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in ((x_min, y_min), (x_max, y_min), (x_max, y_max), (x_min, y_max),
                 (x_min, y_min)):
        ring.AddPoint_2D(x, y)
    polygon = ogr.Geometry(ogr.wkbPolygon)
    polygon.AddGeometry(ring)
    return polygon


def _write(layer, theme: str, shape, tags: dict, kind: str) -> None:
    """Écrit un objet ; les champs sont remplis par leur index (bien plus rapide que par
    leur nom en Python)."""
    from osgeo import ogr

    definition = layer.GetLayerDefn()
    out = ogr.Feature(definition)
    out.SetGeometry(shape)
    out.SetFieldString(0, tags.get("osm_id") or "")           # osm_id
    if tags.get("name"):
        out.SetFieldString(1, tags["name"])                    # nom
    if theme == "routes":
        out.SetFieldString(2, kind)                            # highway
        out.SetFieldInteger64(3, road_speed(kind, tags.get("maxspeed")))   # vitesse
        if tags.get("surface"):
            out.SetFieldString(4, tags["surface"])             # revetement
        if tags.get("ref"):
            out.SetFieldString(5, tags["ref"])
    else:
        out.SetFieldString(2, kind)                            # type
    layer.CreateFeature(out)


# ----------------------------------------------------------------------
# Couches du résultat
# ----------------------------------------------------------------------
_COLORS = {
    "batiments": ("#d8c3a5", "#9c7f5f"),
    "plans_eau": ("#a6cee3", "#1f78b4"),
}
_POINT_STYLES = {
    "ecoles": ("square", "#ffd23f", "#6b5200", "2.6"),
    "sante": ("cross_fill", "#d62828", "#ffffff", "3.2"),
    "marches": ("diamond", "#f77f00", "#5a2e00", "3"),
    "localites": ("circle", "#3a3a3a", "#ffffff", "2"),
}
_ROAD_WIDTHS = (("motorway", "trunk", "primary"), "1.2", "#c0392b"), \
    (("secondary", "tertiary", "motorway_link", "trunk_link", "primary_link",
      "secondary_link", "tertiary_link"), "0.8", "#e67e22"), \
    (("unclassified", "residential", "living_street", "service", "road"), "0.45", "#7f7f7f"), \
    (("track",), "0.4", "#a0522d"), \
    (("path", "footway", "pedestrian", "cycleway", "bridleway", "steps"), "0.3", "#b5a642")


def style_layer(layer: QgsVectorLayer, theme: str) -> None:
    """Symbologie simple et lisible de chaque thème."""
    from cafoui.core.symbology import apply_labels

    if theme == "routes":
        categories = []
        for values, width, color in _ROAD_WIDTHS:
            for value in values:
                symbol = QgsLineSymbol.createSimple({"color": color, "width": width,
                                                     "capstyle": "round"})
                categories.append(QgsRendererCategory(value, symbol, value))
        layer.setRenderer(QgsCategorizedSymbolRenderer("highway", categories))
    elif theme == "cours_eau":
        layer.setRenderer(QgsCategorizedSymbolRenderer("type", [
            QgsRendererCategory(value, QgsLineSymbol.createSimple(
                {"color": "#1f78b4", "width": "0.9" if value == "river" else "0.4"}), value)
            for value in WATERWAY_TYPES]))
    elif theme in _COLORS:
        fill, stroke = _COLORS[theme]
        layer.renderer().setSymbol(QgsFillSymbol.createSimple(
            {"color": fill, "outline_color": stroke, "outline_width": "0.2"}))
    elif theme in _POINT_STYLES:
        shape, color, outline, size = _POINT_STYLES[theme]
        layer.renderer().setSymbol(QgsMarkerSymbol.createSimple(
            {"name": shape, "color": color, "outline_color": outline, "size": size}))
        if theme == "localites":
            apply_labels(layer, "nom")
    layer.triggerRepaint()


def load_result(result: OsmResult) -> list:
    """Couches non vides du GeoPackage, polygones d'abord (dessous), points ensuite."""
    from cafoui.core.web_services import ATTRIBUTION_PROPERTY

    order = {"polygon": 0, "line": 1, "point": 2}
    layers = []
    for key in sorted((k for k, n in result.counts.items() if n),
                      key=lambda k: order[THEMES[k].geometry]):
        layer = QgsVectorLayer(f"{result.path}|layername={key}",
                               tr("{0} (OSM)").format(theme_title(key)), "ogr")
        if not layer.isValid():
            raise OsmError(tr("Le fichier « {0} » n'a pas pu être ouvert.").format(result.path))
        style_layer(layer, key)
        layer.setCustomProperty(OSM_PROPERTY, key)
        layer.setCustomProperty(ATTRIBUTION_PROPERTY, SOURCE_CREDIT)
        layers.append(layer)
    return layers


def is_osm_layer(layer) -> bool:
    return bool(layer is not None and layer.customProperty(OSM_PROPERTY, ""))


def run(source_path: str, output_path: str, themes=DEFAULT_THEMES, zone=None,
        progress=None, cancelled=None) -> tuple:
    """Extraction puis couches prêtes à ajouter : (couches, résultat)."""
    result = extract(source_path, output_path, themes, zone, progress, cancelled)
    return load_result(result), result
