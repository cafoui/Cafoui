"""Tests du module 23 : extraction hors ligne d'un extrait OpenStreetMap.

Pas d'Internet dans les tests : on écrit un petit fichier ``.osm`` (XML), que le
lecteur « OSM » de GDAL lit comme un ``.osm.pbf``."""

import pytest
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsGeometry,
    QgsPointXY,
    QgsRectangle,
    QgsVectorLayer,
)

from cafoui.core.osm import (
    DEFAULT_THEMES,
    OSM_PROPERTY,
    THEMES,
    OsmError,
    classify,
    extract,
    is_osm_file,
    is_osm_layer,
    load_result,
    parse_speed,
    road_speed,
    run,
    zone_from_commune,
    zone_from_extent,
    zone_from_layer,
)
from cafoui.core.web_services import ATTRIBUTION_PROPERTY

# Nœuds : (id, lon, lat, étiquettes). Cotonou vers 2,42° E, 6,37° N ; Parakou loin au nord.
NODES = [
    (1, 2.400, 6.370, {}), (2, 2.410, 6.370, {}), (3, 2.420, 6.370, {"highway": "crossing"}),
    (4, 2.430, 6.372, {}),
    (5, 2.415, 6.375, {"amenity": "school", "name": "EPP Akpakpa"}),
    (6, 2.418, 6.376, {"amenity": "pharmacy", "name": "Pharmacie du Port"}),
    (7, 2.421, 6.374, {"place": "suburb", "name": "Akpakpa"}),
    (8, 2.422, 6.378, {"healthcare": "centre", "name": "CS Gbégamey"}),
    # bâtiment fermé (école en polygone)
    (10, 2.4100, 6.3800, {}), (11, 2.4110, 6.3800, {}), (12, 2.4110, 6.3810, {}),
    (13, 2.4100, 6.3810, {}),
    # marché (polygone)
    (20, 2.4200, 6.3800, {}), (21, 2.4220, 6.3800, {}), (22, 2.4220, 6.3820, {}),
    (23, 2.4200, 6.3820, {}),
    # plan d'eau
    (30, 2.4300, 6.3800, {}), (31, 2.4350, 6.3800, {}), (32, 2.4350, 6.3850, {}),
    (33, 2.4300, 6.3850, {}),
    # rivière
    (40, 2.4000, 6.3600, {}), (41, 2.4300, 6.3600, {}),
    # Parakou : une route et un village hors de la commune de Cotonou
    (50, 2.6000, 9.3500, {}), (51, 2.6100, 9.3500, {}),
    (52, 2.6050, 9.3550, {"place": "village", "name": "Banikanni"}),
]
WAYS = [
    (100, [1, 2, 3], {"highway": "primary", "name": "Boulevard", "maxspeed": "50",
                      "ref": "RNIE1"}),
    (101, [3, 4], {"highway": "track", "surface": "unpaved"}),
    (102, [10, 11, 12, 13, 10], {"building": "school", "amenity": "school",
                                 "name": "CEG Le Littoral"}),
    (103, [20, 21, 22, 23, 20], {"amenity": "marketplace", "name": "Dantokpa"}),
    (104, [30, 31, 32, 33, 30], {"natural": "water", "water": "lagoon"}),
    (105, [40, 41], {"waterway": "river", "name": "Ouémé"}),
    (106, [50, 51], {"highway": "secondary"}),
    (107, [1, 4], {"power": "line"}),           # rien d'utile
]


def write_osm(path) -> str:
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<osm version="0.6" generator="test">']
    for node_id, lon, lat, tags in NODES:
        if tags:
            lines.append(f'<node id="{node_id}" lat="{lat}" lon="{lon}" version="1">')
            lines += [f'<tag k="{k}" v="{v}"/>' for k, v in tags.items()]
            lines.append("</node>")
        else:
            lines.append(f'<node id="{node_id}" lat="{lat}" lon="{lon}" version="1"/>')
    for way_id, refs, tags in WAYS:
        lines.append(f'<way id="{way_id}" version="1">')
        lines += [f'<nd ref="{ref}"/>' for ref in refs]
        lines += [f'<tag k="{k}" v="{v}"/>' for k, v in tags.items()]
        lines.append("</way>")
    lines.append("</osm>")
    with open(path, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines))
    return str(path)


@pytest.fixture
def source(qgis_app, tmp_path):
    return write_osm(tmp_path / "benin.osm")


def read(path, theme):
    layer = QgsVectorLayer(f"{path}|layername={theme}", theme, "ogr")
    assert layer.isValid()
    return {feature["osm_id"]: feature for feature in layer.getFeatures()}, layer


# ----------------------------------------------------------------------
# Tri et vitesses
# ----------------------------------------------------------------------
def test_classify():
    assert classify("lines", {"highway": "primary"}) == [("routes", "primary")]
    assert classify("lines", {"highway": "bus_stop"}) == []
    assert classify("lines", {"waterway": "stream"}) == [("cours_eau", "stream")]
    assert classify("points", {"amenity": "school"}) == [("ecoles", "school")]
    assert classify("points", {"healthcare": "centre"}) == [("sante", "centre")]
    assert classify("points", {"amenity": "hospital", "healthcare": "hospital"}) \
        == [("sante", "hospital")]
    assert classify("multipolygons", {"building": "yes", "amenity": "school"}) \
        == [("batiments", "yes"), ("ecoles", "school")]
    assert classify("multipolygons", {"natural": "water", "water": "lagoon"}) \
        == [("plans_eau", "lagoon")]
    assert classify("points", {"place": "village"}) == [("localites", "village")]
    # Un quartier en polygone ne double pas un marché qui porte aussi « place ».
    assert classify("multipolygons", {"place": "square", "amenity": "marketplace"}) \
        == [("marches", "marketplace")]


def test_speeds():
    assert parse_speed("50") == 50 and parse_speed("50 km/h") == 50
    assert parse_speed("30 mph") == 48 and parse_speed("none") is None
    assert parse_speed(None) is None and parse_speed("0") is None
    assert road_speed("primary", None) == 70 and road_speed("primary", "50") == 50
    assert road_speed("inconnu", "") == 30


def test_is_osm_file():
    assert is_osm_file("benin-latest.osm.pbf") and is_osm_file("x.OSM")
    assert not is_osm_file("routes.gpkg") and not is_osm_file("")


# ----------------------------------------------------------------------
# Extraction
# ----------------------------------------------------------------------
def test_extract_all_themes(source, tmp_path):
    output = str(tmp_path / "osm.gpkg")
    steps = []
    result = extract(source, output, list(THEMES), progress=steps.append)
    assert result.counts == {"routes": 3, "batiments": 1, "ecoles": 2, "sante": 2,
                             "marches": 1, "localites": 2, "cours_eau": 1, "plans_eau": 1}
    assert steps and steps[-1] <= 100
    assert "13 objet(s) extraits" in result.message()
    assert "Routes : 3" in result.message()

    roads, layer = read(output, "routes")
    assert layer.crs().authid() == "EPSG:32631"
    boulevard = roads["100"]
    assert boulevard["nom"] == "Boulevard" and boulevard["highway"] == "primary"
    assert boulevard["vitesse"] == 50 and boulevard["ref"] == "RNIE1"
    assert roads["101"]["vitesse"] == 20 and roads["101"]["revetement"] == "unpaved"
    # 2 km de route environ à 6° N : la longueur est en mètres (UTM).
    assert boulevard.geometry().length() == pytest.approx(2213, rel=0.01)

    schools, layer = read(output, "ecoles")
    assert {f["nom"] for f in schools.values()} == {"EPP Akpakpa", "CEG Le Littoral"}
    assert all(f.geometry().type() == 0 for f in schools.values())    # des points
    health, _ = read(output, "sante")
    assert {f["type"] for f in health.values()} == {"pharmacy", "centre"}
    water, layer = read(output, "plans_eau")
    assert next(iter(water.values()))["type"] == "lagoon"
    assert layer.geometryType() == 2


def test_extract_in_commune(source, tmp_path):
    output = str(tmp_path / "cotonou.gpkg")
    result = extract(source, output, ["routes", "localites"], zone_from_commune("Cotonou"))
    assert result.counts == {"routes": 2, "localites": 1}       # pas Parakou
    roads, _ = read(output, "routes")
    assert set(roads) == {"100", "101"}


def test_extract_in_extent_and_layer(source, tmp_path):
    utm = QgsCoordinateReferenceSystem("EPSG:32631")
    zone = zone_from_extent(QgsRectangle(0, 0, 1, 1), utm)   # bien loin de tout
    result = extract(source, str(tmp_path / "vide.gpkg"), DEFAULT_THEMES, zone)
    assert result.total() == 0 and "Aucun objet" in result.message()
    # Emprise d'une couche de points (Parakou) : la route et le village de Parakou.
    points = QgsVectorLayer("Point?crs=EPSG:4326", "p", "memory")
    from qgis.core import QgsFeature

    for x, y in ((2.59, 9.34), (2.62, 9.36)):
        feature = QgsFeature()
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
        points.dataProvider().addFeature(feature)
    result = extract(source, str(tmp_path / "parakou.gpkg"), ["routes", "localites"],
                     zone_from_layer(points))
    assert result.counts == {"routes": 1, "localites": 1}


def test_errors(source, tmp_path):
    output = str(tmp_path / "x.gpkg")
    with pytest.raises(OsmError, match="thème"):
        extract(source, output, [])
    with pytest.raises(OsmError, match="introuvable"):
        extract(str(tmp_path / "absent.osm.pbf"), output)
    other = tmp_path / "routes.csv"
    other.write_text("a")
    with pytest.raises(OsmError, match="OpenStreetMap"):
        extract(str(other), output)
    with pytest.raises(OsmError):
        zone_from_commune("Atlantide")
    with pytest.raises(OsmError, match="annulée"):
        extract(source, output, progress=lambda pct: None, cancelled=lambda: True)
    assert not (tmp_path / "x.gpkg").exists()
    empty = QgsVectorLayer("Polygon?crs=EPSG:32631", "vide", "memory")
    with pytest.raises(OsmError, match="aucune géométrie"):
        zone_from_layer(empty)


def test_run_loads_styled_layers(source, tmp_path):
    layers, result = run(source, str(tmp_path / "osm.gpkg"), list(THEMES))
    assert [layer.customProperty(OSM_PROPERTY) for layer in layers] == \
        ["batiments", "plans_eau", "routes", "cours_eau", "ecoles", "sante", "marches",
         "localites"]
    assert layers[2].name() == "Routes (OSM)"
    assert layers[2].renderer().type() == "categorizedSymbol"
    assert all(is_osm_layer(layer) for layer in layers)
    assert "OpenStreetMap" in layers[0].customProperty(ATTRIBUTION_PROPERTY)
    # Seules les couches non vides sont chargées.
    layers, _ = run(source, str(tmp_path / "eau.gpkg"), ["plans_eau", "batiments"],
                    zone_from_commune("Parakou"))
    assert layers == []
    assert load_result(result)[0].isValid()


def test_roads_work_with_the_network_module(source, tmp_path):
    """Les routes extraites servent directement au module 22 (vitesse devinée)."""
    from cafoui.core.network import NetworkSettings, guess_speed_field, shortest_path

    layers, _ = run(source, str(tmp_path / "osm.gpkg"), ["routes"])
    roads = layers[0]
    assert guess_speed_field(roads) == "vitesse"
    start = roads.getFeature(1).geometry().vertexAt(0)
    end = [f for f in roads.getFeatures() if f["osm_id"] == "101"][0].geometry().vertexAt(1)
    path, result = shortest_path(roads, QgsPointXY(start.x(), start.y()),
                                 QgsPointXY(end.x(), end.y()), roads.crs(),
                                 NetworkSettings("time", "vitesse"))
    assert result.length > 3000 and result.duration > 0
