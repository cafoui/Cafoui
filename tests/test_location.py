"""Tests de la sélection par localisation (module 17b)."""

import pytest
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsGeometry,
    QgsProject,
    QgsVectorLayer,
)

from cafoui.core.location import LocationError, find_by_location, select_by_location


def layer_of(kind, wkts, name, crs="EPSG:32631"):
    layer = QgsVectorLayer(f"{kind}?crs={crs}", name, "memory")
    for wkt in wkts:
        feature = QgsFeature()
        feature.setGeometry(QgsGeometry.fromWkt(wkt))
        layer.dataProvider().addFeature(feature)
    layer.updateExtents()
    return layer


@pytest.fixture
def wells(qgis_app):
    # Forages à 100 m, 400 m et 900 m à l'est de la rivière (x = 431 000),
    # le dernier dans la zone B.
    return layer_of("Point", ["POINT(431100 705000)", "POINT(431400 705000)",
                              "POINT(431900 705000)"], "forages")


@pytest.fixture
def river(qgis_app):
    return layer_of("LineString", ["LINESTRING(431000 704000, 431000 706000)"], "riviere")


@pytest.fixture
def zones(qgis_app):
    return layer_of("Polygon", ["POLYGON((431050 704900, 431500 704900, 431500 705100, "
                                "431050 705100, 431050 704900))",
                                "POLYGON((431500 704900, 432000 704900, 432000 705100, "
                                "431500 705100, 431500 704900))"], "zones")


def names(layer, ids):
    order = {f.id(): i + 1 for i, f in enumerate(layer.getFeatures())}
    return sorted(order[i] for i in ids)


def test_near(wells, river):
    assert names(wells, find_by_location(wells, river, "near", 500)) == [1, 2]
    assert names(wells, find_by_location(wells, river, "near", 100)) == [1]
    assert find_by_location(wells, river, "near", 50) == []


def test_within_intersects_outside(wells, zones):
    assert names(wells, find_by_location(wells, zones, "within")) == [1, 2, 3]
    road = layer_of("LineString", ["LINESTRING(431100 705000, 431900 705000)",
                                   "LINESTRING(431100 705000, 431100 706000)"], "routes")
    # La première route traverse les deux zones : « dans » leur réunion.
    assert names(road, find_by_location(road, zones, "within")) == [1]
    assert names(road, find_by_location(road, zones, "intersects")) == [1, 2]
    # Tous les forages sont sur la première route : aucun n'est « hors » des routes.
    assert find_by_location(wells, road, "outside") == []
    zone_b = layer_of("Polygon", ["POLYGON((431500 704900, 432000 704900, 432000 705100, "
                                  "431500 705100, 431500 704900))"], "zone B")
    assert names(wells, find_by_location(wells, zone_b, "outside")) == [1, 2]


def test_reference_in_degrees(wells, river):
    transform = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:32631"),
                                       QgsCoordinateReferenceSystem("EPSG:4326"),
                                       QgsProject.instance())
    line = QgsGeometry.fromWkt("LINESTRING(431000 704000, 431000 706000)")
    line.transform(transform)
    river_wgs = layer_of("LineString", [line.asWkt()], "riviere", "EPSG:4326")
    assert names(wells, find_by_location(wells, river_wgs, "near", 500)) == [1, 2]


def test_select_modes_and_selected_reference(wells, zones, river):
    assert select_by_location(wells, river, "near", 500) == 2
    assert select_by_location(wells, river, "near", 1000, mode="add") == 3
    assert select_by_location(wells, river, "near", 150, mode="remove") == 2
    assert select_by_location(wells, river, "near", 500, mode="intersect") == 1
    first_zone = next(zones.getFeatures()).id()
    zones.selectByIds([first_zone])
    assert select_by_location(wells, zones, "within", only_selected_reference=True) == 2


def test_errors(wells, river):
    with pytest.raises(LocationError, match="positive"):
        find_by_location(wells, river, "near", 0)
    with pytest.raises(LocationError, match="inconnue"):
        find_by_location(wells, river, "loin")
    with pytest.raises(LocationError, match="sélectionnée"):
        find_by_location(wells, river, "intersects", only_selected_reference=True)
    table = QgsVectorLayer("None", "tableau", "memory")
    with pytest.raises(LocationError, match="géométries"):
        find_by_location(wells, table, "intersects")
    with pytest.raises(LocationError, match="Mode"):
        select_by_location(wells, river, "intersects", mode="tout")
