"""Tests de l'accessibilité par le réseau routier (core/network.py), sans affichage.

Réseau synthétique en UTM 31N : une grille de routes tous les 1 000 m, de
(430 000, 710 000) à (435 000, 715 000). Les routes est-ouest sont « primary »
(70 km/h), les routes nord-sud « track » (20 km/h). Les distances du graphe
sont mesurées au sol (ellipsoïde) : à peine différentes des distances UTM.
"""

import math

import pytest
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsGeometry,
    QgsPointXY,
    QgsVectorLayer,
)

from cafoui.core.network import (
    NETWORK_PROPERTY,
    NetworkError,
    NetworkSettings,
    _edge_pieces,
    build_network,
    dijkstra,
    is_network_layer,
    nearest_service,
    service_areas,
    guess_speed_field,
    shortest_path,
    speed_of,
)

X0, Y0, STEP, N = 430_000, 710_000, 1000, 5


def utm():
    return QgsCoordinateReferenceSystem("EPSG:32631")


def roads_layer(extra=()):
    """Grille : chaque route a un sommet à chaque carrefour (sinon pas de lien)."""
    layer = QgsVectorLayer("LineString?crs=EPSG:32631&field=highway:string", "routes", "memory")
    features = []
    for j in range(N + 1):
        horizontal = [QgsPointXY(X0 + i * STEP, Y0 + j * STEP) for i in range(N + 1)]
        vertical = [QgsPointXY(X0 + j * STEP, Y0 + i * STEP) for i in range(N + 1)]
        for points, kind in ((horizontal, "primary"), (vertical, "track")):
            feature = QgsFeature(layer.fields())
            feature.setGeometry(QgsGeometry.fromPolylineXY(points))
            feature["highway"] = kind
            features.append(feature)
    for wkt in extra:
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromWkt(wkt))
        feature["highway"] = "residential"
        features.append(feature)
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()
    return layer


def points_layer(points, names=None, name="lieux", crs="EPSG:32631"):
    uri = f"Point?crs={crs}" + ("&field=nom:string" if names else "")
    layer = QgsVectorLayer(uri, name, "memory")
    for position, (x, y) in enumerate(points):
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(x, y)))
        if names:
            feature["nom"] = names[position]
        layer.dataProvider().addFeature(feature)
    layer.updateExtents()
    return layer


def km(i, j):
    """Point d'un carrefour de la grille."""
    return X0 + i * STEP, Y0 + j * STEP


@pytest.fixture
def roads(qgis_app):
    return roads_layer()


# ----------------------------------------------------------------------
# Réglages et vitesses
# ----------------------------------------------------------------------
def test_speed_of():
    settings = NetworkSettings(default_speed=25)
    assert speed_of(50, settings) == 50
    assert speed_of("80", settings) == 80
    assert speed_of("Primary", settings) == 70
    assert speed_of("chemin inconnu", settings) == 25
    assert speed_of(None, settings) == 25
    assert speed_of(-3, settings) == 25


def test_guess_speed_field(qgis_app):
    assert guess_speed_field(roads_layer()) == "highway"
    layer = QgsVectorLayer("LineString?crs=EPSG:32631&field=nom:string&field=Vitesse:double&"
                           "field=fclass:string", "r", "memory")
    assert guess_speed_field(layer) == "Vitesse"      # la vitesse passe avant le type
    assert guess_speed_field(points_layer([km(0, 0)])) == ""
    assert guess_speed_field(None) == ""


def test_settings():
    settings = NetworkSettings("time")
    assert settings.to_cost(10) == 600 and settings.from_cost(600) == 10
    assert settings.access_cost(1000) == pytest.approx(720)       # 1 km à pied : 12 min
    assert settings.label(15) == "15 min"
    distance = NetworkSettings()
    assert distance.label(500) == "500 m" and distance.label(2500) == "2,5 km"
    assert distance.label(1000) == "1 km"
    for bad in (NetworkSettings("vol"), NetworkSettings(default_speed=0),
                NetworkSettings(tolerance=-1)):
        with pytest.raises(NetworkError):
            bad.check()


def test_edge_pieces():
    # Atteinte par un seul bout : coût 0 → 10 le long de l'arête ; seuils 4 et 20.
    assert _edge_pieces(0, math.inf, 10, [4, 20]) == [(0.0, 0.4, 0), (0.4, 1.0, 1)]
    # Par les deux bouts : le milieu est le plus loin (coût 5 + 5 = 10 au centre).
    pieces = _edge_pieces(5, 5, 10, [7])
    assert pieces == [(0.0, 0.2, 0), (0.8, 1.0, 0)]
    assert _edge_pieces(50, math.inf, 10, [20]) == []
    assert _edge_pieces(3, 8, 0, [5]) == [(0.0, 1.0, 0)]


# ----------------------------------------------------------------------
# Graphe et Dijkstra
# ----------------------------------------------------------------------
def test_build_network_and_dijkstra(roads):
    network = build_network(roads, [QgsPointXY(*km(0, 0)), QgsPointXY(X0 + 500, Y0 + 30)],
                            NetworkSettings())
    assert len(network.points) >= (N + 1) ** 2
    (corner, offset), (middle, offset2) = network.tied
    assert offset == pytest.approx(0, abs=1e-6) and offset2 == pytest.approx(30)
    paths = dijkstra(network, {corner: (0.0, 0.0, 0.0, "A")})
    assert paths.cost[middle] == pytest.approx(500, rel=1e-3)
    assert paths.label[middle] == "A"
    far = max(range(len(network.points)), key=lambda v: paths.cost[v])
    assert paths.cost[far] == pytest.approx(10_000, rel=1e-3)      # coin opposé


# ----------------------------------------------------------------------
# Plus court chemin
# ----------------------------------------------------------------------
def test_shortest_path_distance(roads):
    layer, result = shortest_path(roads, QgsPointXY(*km(0, 0)), QgsPointXY(*km(3, 2)), utm())
    assert result.length == pytest.approx(5000, rel=1e-3)
    feature = next(layer.getFeatures())
    assert feature["longueur_m"] == pytest.approx(5000, rel=1e-3)
    assert feature.geometry().length() == pytest.approx(5000, rel=1e-3)
    assert is_network_layer(layer) and layer.customProperty(NETWORK_PROPERTY) == "path"
    assert "km" in result.message()


def test_shortest_path_time_prefers_fast_roads(roads):
    # De (0, 0) à (4, 1) : 4 km sur route rapide + 1 km de piste, dans n'importe quel ordre.
    settings = NetworkSettings("time", speed_field="highway")
    _layer, result = shortest_path(roads, QgsPointXY(*km(0, 0)), QgsPointXY(*km(4, 1)),
                                   utm(), settings)
    expected = (4 / 70 + 1 / 20) * 60
    assert result.duration == pytest.approx(expected, rel=1e-2)
    # En distance, sans champ de vitesse : 30 km/h partout.
    _layer, slow = shortest_path(roads, QgsPointXY(*km(0, 0)), QgsPointXY(*km(4, 1)), utm())
    assert slow.duration == pytest.approx(10, rel=1e-2)


def test_shortest_path_off_network_and_other_crs(roads):
    from qgis.core import QgsCoordinateTransform, QgsProject

    to_wgs = QgsCoordinateTransform(utm(), QgsCoordinateReferenceSystem("EPSG:4326"),
                                    QgsProject.instance())
    start = to_wgs.transform(QgsPointXY(X0 + 200, Y0 - 300))      # 300 m au sud de la route
    end = to_wgs.transform(QgsPointXY(*km(1, 0)))
    _layer, result = shortest_path(roads, start, end, QgsCoordinateReferenceSystem("EPSG:4326"))
    assert result.off_network == pytest.approx(300, abs=1)
    assert result.length == pytest.approx(300 + 800, rel=2e-3)
    assert "hors des routes" in result.message()


def test_no_path_between_separate_networks(qgis_app):
    roads = roads_layer(extra=["LINESTRING(440000 710000, 441000 710000)"])
    with pytest.raises(NetworkError, match="Aucun chemin"):
        shortest_path(roads, QgsPointXY(*km(0, 0)), QgsPointXY(440_500, 710_000), utm())


# ----------------------------------------------------------------------
# Zones desservies
# ----------------------------------------------------------------------
def test_service_areas(roads):
    services = points_layer([km(0, 0)], ["Centre"], "centres")
    lines, zones, report = service_areas(roads, services, [2000, 1000])
    assert report.services == 1 and report.off_network == 0
    classes = {f["classe"]: f for f in lines.getFeatures()}
    # Moins de 1 km : deux routes de 1 km ; 1 à 2 km : quatre de plus.
    assert classes[1]["longueur_km"] == pytest.approx(2, rel=1e-2)
    assert classes[2]["longueur_km"] == pytest.approx(4, rel=1e-2)
    assert classes[1]["libelle"] == "moins de 1 km"
    assert classes[2]["libelle"] == "1 km à 2 km"
    areas = {f["classe"]: f["surface_km2"] for f in zones.getFeatures()}
    assert 0 < areas[1] < areas[2]          # zones cumulées
    labels = [label for label, _area in report.areas]
    assert labels == ["à moins de 1 km", "à moins de 2 km"]
    for layer in (lines, zones):
        assert is_network_layer(layer)
        assert layer.renderer().type() == "categorizedSymbol"


def test_service_areas_cut_in_the_middle_of_a_road(roads):
    services = points_layer([km(0, 0)])
    lines, _zones, _report = service_areas(roads, services, [500])
    # Deux demi-routes de 500 m.
    assert next(lines.getFeatures())["longueur_km"] == pytest.approx(1, rel=1e-2)


def test_service_areas_in_minutes(roads):
    services = points_layer([km(0, 0)])
    settings = NetworkSettings("time", speed_field="highway")
    lines, _zones, report = service_areas(roads, services, [3], settings)
    # 3 min à 70 km/h = 3,5 km vers l'est ; à 20 km/h = 1 km vers le nord.
    length = next(lines.getFeatures())["longueur_km"]
    assert length > 4.5
    assert "à moins de 3 min" in report.message()


def test_service_far_from_roads(roads):
    services = points_layer([(X0 - 3000, Y0)])
    _lines, _zones, report = service_areas(roads, services, [5000])
    assert report.off_network == 1 and "plus de 2 km" in report.message()


def test_service_area_errors(roads):
    services = points_layer([km(0, 0)])
    with pytest.raises(NetworkError, match="seuil"):
        service_areas(roads, services, [])
    with pytest.raises(NetworkError, match="seuil"):
        service_areas(roads, services, [0, 100])
    with pytest.raises(NetworkError, match="routes"):
        service_areas(services, services, [100])
    with pytest.raises(NetworkError, match="bande"):
        service_areas(roads, services, [100], band=0)
    with pytest.raises(NetworkError, match="sélectionnée"):
        service_areas(roads, services, [100], only_selected=True)
    with pytest.raises(NetworkError, match="n'existe pas"):
        service_areas(roads, services, [100], NetworkSettings(speed_field="vitesse"))


# ----------------------------------------------------------------------
# Service le plus proche
# ----------------------------------------------------------------------
def test_nearest_service(qgis_app):
    roads = roads_layer(extra=["LINESTRING(440000 710000, 441000 710000)"])
    services = points_layer([km(0, 0), km(5, 5)], ["Hôpital A", "Hôpital B"], "sante")
    places = points_layer([km(1, 0), km(4, 4), (X0 + 2500, Y0 + 2100), (440_500, 710_000)],
                          ["Ouest", "Est", "Centre", "Ailleurs"])
    result, report = nearest_service(roads, places, services, threshold=2500)
    rows = {f["nom"]: f for f in result.getFeatures()}
    assert rows["Ouest"]["service"] == "Hôpital A"
    assert rows["Ouest"]["distance_m"] == pytest.approx(1000, rel=1e-3)
    assert rows["Est"]["service"] == "Hôpital B"
    assert rows["Est"]["distance_m"] == pytest.approx(2000, rel=1e-3)
    assert rows["Centre"]["acces_m"] == pytest.approx(100)
    assert rows["Centre"]["distance_m"] == pytest.approx(4600, rel=1e-3)
    assert rows["Centre"]["isole"] == "oui" and rows["Ouest"]["isole"] == "non"
    assert rows["Ailleurs"]["service"] is None or str(rows["Ailleurs"]["service"]) == "NULL"
    assert rows["Ailleurs"]["isole"] == "oui"
    assert rows["Ouest"]["duree_min"] == pytest.approx(2, rel=1e-2)   # 1 km à 30 km/h
    assert report.places == 4 and report.reached == 3
    assert report.isolated == 2 and report.unreachable == 1
    assert "2 au-delà de 2,5 km" in report.message()
    assert "en moyenne à 2,53 km" in report.message()
    headers, table = report.table()
    assert headers == ["Service", "Lieux desservis", "Distance moyenne (km)"]
    assert {row[0]: row[1] for row in table} == {"Hôpital A": 2, "Hôpital B": 1}
    assert result.renderer().type() == "categorizedSymbol"
    assert is_network_layer(result)


def test_nearest_service_in_minutes_without_names(roads):
    services = points_layer([km(0, 0)], name="ecoles")
    places = points_layer([km(3, 0)])
    settings = NetworkSettings("time", speed_field="highway")
    result, report = nearest_service(roads, places, services, settings)
    feature = next(result.getFeatures())
    assert feature["service"] == "n° 1"
    assert feature["duree_min"] == pytest.approx(3 / 70 * 60, abs=0.06)   # arrondi à 0,1
    assert report.unit == "min" and "isole" not in result.fields().names()


def test_nearest_service_keeps_existing_fields(roads):
    services = points_layer([km(0, 0)])
    places = QgsVectorLayer("Point?crs=EPSG:32631&field=service:string", "lieux", "memory")
    feature = QgsFeature(places.fields())
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(*km(1, 1))))
    feature["service"] = "ancien"
    places.dataProvider().addFeature(feature)
    result, _report = nearest_service(roads, places, services)
    copy = next(result.getFeatures())
    assert copy["service"] == "ancien" and copy["service_2"] == "n° 1"


def test_polygon_services_use_an_inner_point(roads):
    services = QgsVectorLayer("Polygon?crs=EPSG:32631", "marches", "memory")
    feature = QgsFeature()
    feature.setGeometry(QgsGeometry.fromWkt(
        f"POLYGON(({X0 - 50} {Y0 - 50}, {X0 + 50} {Y0 - 50}, {X0 + 50} {Y0 + 50}, "
        f"{X0 - 50} {Y0 + 50}, {X0 - 50} {Y0 - 50}))"))
    services.dataProvider().addFeature(feature)
    places = points_layer([km(2, 0)])
    result, _report = nearest_service(roads, places, services)
    assert next(result.getFeatures())["distance_m"] == pytest.approx(2000, rel=1e-3)
