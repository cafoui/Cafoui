"""Foncier : parcelles levées à partir des coordonnées de leurs bornes.

Tout est calculé en EPSG:32631 (WGS 84 / UTM zone 31N), le système des levés
au Bénin : surfaces et distances sont planes, en mètres. Les gisements sont
comptés depuis le nord, dans le sens des aiguilles d'une montre, en grades
(400 gr = un tour), comme en topographie.
"""

import math
import os
import re
from dataclasses import dataclass, field

from qgis.core import (
    Qgis,
    QgsFeature,
    QgsField,
    QgsFillSymbol,
    QgsGeometry,
    QgsMarkerSymbol,
    QgsPalLayerSettings,
    QgsPointXY,
    QgsRectangle,
    QgsSpatialIndex,
    QgsTextFormat,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)
from qgis.PyQt.QtGui import QColor, QFont

from cafoui.core.attributes import qt_field_types
from cafoui.core.i18n import tr, tr_noop

# Types de champ sous la forme attendue par cette version de QGIS (QMetaType ou QVariant).
_T = qt_field_types()

LAND_CRS = "EPSG:32631"
# Emprise du Bénin en UTM 31N, élargie de 20 km (contrôle des saisies).
BENIN_UTM_EXTENT = QgsRectangle(320_000, 650_000, 720_000, 1_370_000)
MIN_OVERLAP_M2 = 0.01  # en dessous : simple imprécision de saisie

PARCELS_PROPERTY = "cafoui/land_parcels"
MARKERS_PROPERTY = "cafoui/land_markers"


class LandError(Exception):
    """Erreur de saisie ou de calcul foncier (message en français)."""


@dataclass
class Marker:
    name: str
    x: float
    y: float

    def point(self) -> QgsPointXY:
        return QgsPointXY(self.x, self.y)


@dataclass
class Side:
    start: str
    end: str
    length: float       # m
    bearing_gr: float   # gisement en grades


@dataclass
class ParcelReport:
    area: float                 # m²
    perimeter: float            # m
    sides: list = field(default_factory=list)
    commune: str = ""
    department: str = ""


# ----------------------------------------------------------------------
# Formats
# ----------------------------------------------------------------------
def format_area_haca(area_m2: float) -> str:
    """Surface en hectares, ares, centiares : ``12345.6`` → ``1 ha 23 a 46 ca``.

    1 ha = 100 a = 10 000 ca ; 1 ca = 1 m². Les centiares sont arrondis.
    """
    total = int(round(area_m2))
    hectares, rest = divmod(total, 10_000)
    ares, centiares = divmod(rest, 100)
    parts = []
    if hectares:
        parts.append(f"{hectares} ha")
    if hectares or ares:
        parts.append(f"{ares:02d} a" if hectares else f"{ares} a")
    parts.append(f"{centiares:02d} ca" if (hectares or ares) else f"{centiares} ca")
    return " ".join(parts)


def bearing_grades(x1: float, y1: float, x2: float, y2: float) -> float:
    """Gisement de 1 vers 2, en grades, de 0 à 400 (0 = nord, 100 = est)."""
    angle = math.atan2(x2 - x1, y2 - y1)   # depuis le nord, sens horaire
    grades = angle * 200 / math.pi
    return grades % 400


# ----------------------------------------------------------------------
# Lecture des bornes
# ----------------------------------------------------------------------
def parse_number(text: str) -> float:
    # Les espaces servent parfois de séparateur de milliers (« 431 250,50 »).
    text = re.sub(r"[\s\u202f\xa0]", "", text)
    return float(text.replace(",", "."))


def _split(line: str) -> list:
    """Découpe une ligne en colonnes.

    Tabulations (copier-coller d'Excel) ou points-virgules s'ils sont présents ;
    sinon espaces ; sinon virgules (« B1,431250.5,705120.3 »).
    """
    line = line.strip()
    if "\t" in line or ";" in line:
        return [t for t in re.split(r"[\t;]", line) if t.strip()]
    tokens = line.split()
    if len(tokens) < 2:
        tokens = [t for t in line.split(",") if t.strip()]
    return tokens


def parse_markers(text: str) -> list:
    """Lit des bornes, une par ligne : ``nom X Y`` ou ``X Y`` (nom automatique).

    Séparateurs admis : espaces, tabulations (copier-coller d'Excel),
    points-virgules, ou virgules si les nombres n'en contiennent pas. La virgule
    décimale est acceptée. Une première ligne d'en-têtes est ignorée.
    """
    markers = []
    lines = [line for line in str(text or "").splitlines() if line.strip()]
    for index, line in enumerate(lines, start=1):
        tokens = _split(line)
        try:
            if len(tokens) >= 3:
                name, x, y = tokens[0].strip(), parse_number(tokens[1]), parse_number(tokens[2])
            elif len(tokens) == 2:
                name, x, y = "", parse_number(tokens[0]), parse_number(tokens[1])
            else:
                raise ValueError
        except ValueError:
            if index == 1 and not markers:
                continue  # ligne d'en-têtes (ex. « Borne X Y »)
            raise LandError(tr("Ligne {0} illisible : « {1} ».").format(index, line.strip())) from None
        markers.append(Marker(name or f"B{len(markers) + 1}", x, y))
    return markers


def check_markers(markers: list) -> list:
    """Contrôle les bornes ; retourne la liste nettoyée (borne de fermeture retirée).

    Lève ``LandError`` si la parcelle ne peut pas être construite.
    """
    markers = list(markers)
    if len(markers) >= 2 and (markers[0].x, markers[0].y) == (markers[-1].x, markers[-1].y):
        markers.pop()  # le levé répète souvent la première borne pour fermer
    if len(markers) < 3:
        raise LandError(tr("Il faut au moins 3 bornes pour former une parcelle."))
    names = [m.name for m in markers]
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        raise LandError(tr("Borne en double : {0}.").format(", ".join(duplicates)))
    seen = {}
    for marker in markers:
        key = (round(marker.x, 3), round(marker.y, 3))
        if key in seen:
            raise LandError(tr("Les bornes {0} et {1} ont les mêmes coordonnées.")
                            .format(seen[key], marker.name))
        seen[key] = marker.name
    for marker in markers:
        if not BENIN_UTM_EXTENT.contains(marker.point()):
            swapped = BENIN_UTM_EXTENT.contains(QgsPointXY(marker.y, marker.x))
            hint = tr(" X et Y semblent inversés.") if swapped else \
                tr(" Les coordonnées doivent être en UTM 31N (EPSG:32631), en mètres.")
            raise LandError(tr("La borne {0} ({1} ; {2}) est hors du Bénin.")
                            .format(marker.name, marker.x, marker.y) + hint)
    return markers


# ----------------------------------------------------------------------
# Parcelle
# ----------------------------------------------------------------------
def parcel_geometry(markers: list) -> QgsGeometry:
    """Polygone de la parcelle, dans l'ordre des bornes."""
    markers = check_markers(markers)
    ring = [m.point() for m in markers] + [markers[0].point()]
    geometry = QgsGeometry.fromPolygonXY([ring])
    if not geometry.isGeosValid():
        raise LandError(tr("Le contour se recoupe : vérifiez l'ordre des bornes "
                           "(elles doivent se suivre le long de la limite)."))
    return geometry


def parcel_report(markers: list) -> ParcelReport:
    """Surface, périmètre, côtés et localisation (commune, département)."""
    markers = check_markers(markers)
    geometry = parcel_geometry(markers)
    sides = []
    for index, start in enumerate(markers):
        end = markers[(index + 1) % len(markers)]
        sides.append(Side(start.name, end.name,
                          math.hypot(end.x - start.x, end.y - start.y),
                          bearing_grades(start.x, start.y, end.x, end.y)))
    report = ParcelReport(geometry.area(), geometry.length(), sides)
    report.commune, report.department = locate(geometry)
    return report


def locate(geometry: QgsGeometry) -> tuple:
    """(commune, département) qui contient le centre de la parcelle, ou ("", "")."""
    from cafoui.core.benin import BoundariesError, communes_layer_cached

    try:
        layer = communes_layer_cached()
    except BoundariesError:
        return "", ""
    point = geometry.pointOnSurface()
    request_rect = point.boundingBox()
    for feature in layer.getFeatures(request_rect):
        if feature.geometry().contains(point):
            return feature["nom"], feature["departement"]
    return "", ""


# ----------------------------------------------------------------------
# Couches « Parcelles » et « Bornes »
# ----------------------------------------------------------------------
PARCEL_FIELDS = [("numero", _T["text"]), ("proprietaire", _T["text"]),
                 ("commune", _T["text"]), ("departement", _T["text"]),
                 ("surface_m2", _T["decimal"]), ("surface", _T["text"]),
                 ("perimetre_m", _T["decimal"]), ("observations", _T["text"])]
MARKER_FIELDS = [("parcelle", _T["text"]), ("borne", _T["text"]),
                 ("x", _T["decimal"]), ("y", _T["decimal"])]


def _memory_layer(geometry: str, name: str, fields: list) -> QgsVectorLayer:
    layer = QgsVectorLayer(f"{geometry}?crs={LAND_CRS}", name, "memory")
    layer.dataProvider().addAttributes([QgsField(n, t) for n, t in fields])
    layer.updateFields()
    return layer


def _labels(layer: QgsVectorLayer, field_name: str, size: float, bold: bool,
            offset: bool = False) -> None:
    settings = QgsPalLayerSettings()
    settings.fieldName = field_name
    text = QgsTextFormat()
    font = QFont()
    font.setBold(bold)
    text.setFont(font)
    text.setSize(size)
    buffer = text.buffer()
    buffer.setEnabled(True)
    buffer.setSize(0.8)
    buffer.setColor(QColor(255, 255, 255))
    text.setBuffer(buffer)
    settings.setFormat(text)
    if offset:
        settings.dist = 1.2  # à côté du point, pas dessus
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    layer.setLabelsEnabled(True)


def new_parcels_layer() -> QgsVectorLayer:
    """Couche « Parcelles » : contour rouge, numéro en étiquette."""
    layer = _memory_layer("Polygon", tr("Parcelles"), PARCEL_FIELDS)
    layer.setCustomProperty(PARCELS_PROPERTY, True)
    layer.renderer().setSymbol(QgsFillSymbol.createSimple({
        "color": "255,235,160,110", "outline_color": "200,30,30,255",
        "outline_width": "0.6"}))
    _labels(layer, "numero", 10, True)
    return layer


def new_markers_layer() -> QgsVectorLayer:
    """Couche « Bornes » : petits points noirs, nom de la borne à côté."""
    layer = _memory_layer("Point", tr("Bornes"), MARKER_FIELDS)
    layer.setCustomProperty(MARKERS_PROPERTY, True)
    layer.renderer().setSymbol(QgsMarkerSymbol.createSimple({
        "name": "circle", "color": "20,20,20,255", "size": "1.8",
        "outline_color": "255,255,255,255", "outline_width": "0.2"}))
    _labels(layer, "borne", 8, False, offset=True)
    return layer


def add_parcel(parcels: QgsVectorLayer, markers_layer: QgsVectorLayer, markers: list,
               number: str, owner: str = "", notes: str = "") -> QgsFeature:
    """Ajoute la parcelle et ses bornes aux deux couches ; retourne l'entité parcelle."""
    number = (number or "").strip()
    if not number:
        raise LandError(tr("Donnez un numéro à la parcelle."))
    if any(f["numero"] == number for f in parcels.getFeatures()):
        raise LandError(tr("La parcelle n° {0} existe déjà.").format(number))
    markers = check_markers(markers)
    geometry = parcel_geometry(markers)
    report = parcel_report(markers)
    feature = QgsFeature(parcels.fields())
    feature.setGeometry(geometry)
    feature.setAttributes([number, owner.strip(), report.commune, report.department,
                           round(report.area, 2), format_area_haca(report.area),
                           round(report.perimeter, 2), notes.strip()])
    ok, added = parcels.dataProvider().addFeatures([feature])
    if not ok:
        raise LandError(tr("La parcelle n'a pas pu être ajoutée."))
    points = []
    for marker in markers:
        point = QgsFeature(markers_layer.fields())
        point.setGeometry(QgsGeometry.fromPointXY(marker.point()))
        point.setAttributes([number, marker.name, marker.x, marker.y])
        points.append(point)
    markers_layer.dataProvider().addFeatures(points)
    for layer in (parcels, markers_layer):
        layer.updateExtents()
        layer.triggerRepaint()
    return added[0]


def parcel_markers(markers_layer: QgsVectorLayer, number: str) -> list:
    """Bornes d'une parcelle, dans l'ordre de saisie."""
    return [Marker(f["borne"], f["x"], f["y"]) for f in markers_layer.getFeatures()
            if f["parcelle"] == number]


# ----------------------------------------------------------------------
# Chevauchements
# ----------------------------------------------------------------------
@dataclass
class Overlap:
    first: str
    second: str
    area: float           # m²
    geometry: QgsGeometry


def _label(feature, label_field: str) -> str:
    if label_field and feature.fields().indexOf(label_field) >= 0 and feature[label_field]:
        return str(feature[label_field])
    return f"#{feature.id()}"


def find_overlaps(layer: QgsVectorLayer, label_field: str = "",
                  min_area: float = MIN_OVERLAP_M2) -> list:
    """Paires de polygones qui se superposent (surface en m², dans le SCR de la couche).

    La couche doit être en mètres (ex. EPSG:32631) pour que les surfaces aient un sens.
    """
    from cafoui.core.geoprocessing import _uses_meters

    if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
        raise LandError(tr("Choisissez une couche de parcelles valide."))
    if layer.geometryType() != Qgis.GeometryType.Polygon:
        raise LandError(tr("« {0} » ne contient pas de polygones.").format(layer.name()))
    if not _uses_meters(layer.crs()):
        raise LandError(tr("« {0} » n'est pas en mètres ({1}) : reprojetez-la d'abord en "
                           "UTM 31N (EPSG:32631).").format(layer.name(), layer.crs().authid()))
    features = {f.id(): f for f in layer.getFeatures() if f.hasGeometry()}
    index = QgsSpatialIndex()
    for feature in features.values():
        index.addFeature(feature)
    overlaps = []
    for fid, feature in features.items():
        geometry = feature.geometry()
        for other_id in index.intersects(geometry.boundingBox()):
            if other_id <= fid:
                continue  # chaque paire une seule fois
            common = geometry.intersection(features[other_id].geometry())
            if common.isEmpty() or common.area() < min_area:
                continue
            # Une intersection peut mêler surfaces et segments : on garde les surfaces.
            common = common.convertToType(Qgis.GeometryType.Polygon, True) or common
            overlaps.append(Overlap(_label(feature, label_field),
                                    _label(features[other_id], label_field),
                                    common.area(), common))
    overlaps.sort(key=lambda o: -o.area)
    return overlaps


def style_overlaps(layer: QgsVectorLayer) -> None:
    """Zones de conflit : hachures rouges bien visibles."""
    layer.renderer().setSymbol(QgsFillSymbol.createSimple({
        "color": "220,0,0,255", "style": "b_diagonal", "outline_color": "220,0,0,255",
        "outline_width": "0.5"}))


def overlaps_layer(overlaps: list, crs_authid: str, name: str) -> QgsVectorLayer:
    """Couche des zones de chevauchement (pour les voir sur la carte)."""
    layer = QgsVectorLayer(f"MultiPolygon?crs={crs_authid}", name, "memory")
    layer.dataProvider().addAttributes([QgsField("parcelle_a", _T["text"]),
                                        QgsField("parcelle_b", _T["text"]),
                                        QgsField("surface_m2", _T["decimal"])])
    layer.updateFields()
    features = []
    for overlap in overlaps:
        feature = QgsFeature(layer.fields())
        geometry = QgsGeometry(overlap.geometry)
        geometry.convertToMultiType()
        feature.setGeometry(geometry)
        feature.setAttributes([overlap.first, overlap.second, round(overlap.area, 2)])
        features.append(feature)
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()
    return layer


# ----------------------------------------------------------------------
# Registre des parcelles (tableau CSV ou Excel)
# ----------------------------------------------------------------------
REGISTER_COLUMNS = [
    tr_noop("N°"), tr_noop("Propriétaire"), tr_noop("Commune"), tr_noop("Département"),
    tr_noop("Surface (m²)"), tr_noop("Surface (ha a ca)"), tr_noop("Périmètre (m)"),
    tr_noop("Bornes"), tr_noop("Observations"),
]


def _text(value) -> str:
    return "" if value is None or str(value) == "NULL" else str(value)


def parcel_register(parcels: QgsVectorLayer, markers_layer: QgsVectorLayer = None) -> list:
    """Une ligne par parcelle, triée par numéro.

    Surface et périmètre sont recalculés sur la géométrie (UTM 31N), au cas où la
    parcelle aurait été modifiée après sa saisie.
    """
    counts = {}
    if markers_layer is not None:
        for feature in markers_layer.getFeatures():
            counts[feature["parcelle"]] = counts.get(feature["parcelle"], 0) + 1
    rows = []
    for feature in parcels.getFeatures():
        number = _text(feature["numero"])
        geometry = feature.geometry()
        area = geometry.area() if not geometry.isEmpty() else 0.0
        rows.append([number, _text(feature["proprietaire"]), _text(feature["commune"]),
                     _text(feature["departement"]), round(area, 2), format_area_haca(area),
                     round(geometry.length(), 2) if not geometry.isEmpty() else 0.0,
                     counts.get(number, 0), _text(feature["observations"])])
    return sorted(rows, key=lambda row: _natural_key(row[0]))


def _natural_key(text: str) -> list:
    """« P-2 » avant « P-10 » : les nombres sont comparés comme des nombres."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part.lower())
            for part in re.split(r"(\d+)", text) if part]


def export_register(rows: list, path: str) -> str:
    """Écrit le registre en CSV (Excel français : « ; », virgule décimale) ou en XLSX."""
    import csv

    headings = [tr(column) for column in REGISTER_COLUMNS]
    extension = os.path.splitext(path)[1].lower()
    if extension not in (".csv", ".xlsx"):
        path += ".csv"
        extension = ".csv"
    try:
        if extension == ".csv":
            with open(path, "w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle, delimiter=";")
                writer.writerow(headings)
                for row in rows:
                    writer.writerow([str(v).replace(".", ",") if isinstance(v, float) else v
                                     for v in row])
        else:
            _write_xlsx(headings, rows, path)
    except OSError as error:
        raise LandError(tr("Impossible d'écrire « {0} » : {1}").format(
            os.path.basename(path), error.strerror or error)) from error
    return path


def _write_xlsx(headings: list, rows: list, path: str) -> None:
    """Classeur Excel par GDAL/OGR (aucune bibliothèque de plus à installer)."""
    from osgeo import ogr

    if os.path.exists(path):
        os.remove(path)
    dataset = ogr.GetDriverByName("XLSX").CreateDataSource(path)
    if dataset is None:
        raise OSError(0, tr("format XLSX indisponible"))
    layer = dataset.CreateLayer(tr("Registre"), geom_type=ogr.wkbNone)
    kinds = [ogr.OFTString, ogr.OFTString, ogr.OFTString, ogr.OFTString, ogr.OFTReal,
             ogr.OFTString, ogr.OFTReal, ogr.OFTInteger, ogr.OFTString]
    for heading, kind in zip(headings, kinds):
        layer.CreateField(ogr.FieldDefn(heading, kind))
    for row in rows:
        feature = ogr.Feature(layer.GetLayerDefn())
        for index, value in enumerate(row):
            if value != "":
                feature.SetField(index, value)
        layer.CreateFeature(feature)
    dataset = None
