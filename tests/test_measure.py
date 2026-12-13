"""Tests des mesures de distance et de surface (module 15c)."""

import pytest
from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsPointXY, QgsProject

from cafoui.core.measure import format_area, format_length, measure_line, measure_polygon

# Un carré de 100 m de côté à Cotonou (1 ha sur le plan UTM 31N).
SQUARE = [QgsPointXY(431250, 705120), QgsPointXY(431350, 705120),
          QgsPointXY(431350, 705220), QgsPointXY(431250, 705220)]


# Les SCR sont créés dans les tests, jamais à l'import du module : avant
# l'initialisation de QGIS, ils seraient invalides et resteraient en cache.
def utm():
    return QgsCoordinateReferenceSystem("EPSG:32631")


def wgs84():
    return QgsCoordinateReferenceSystem("EPSG:4326")


def to_wgs84(points):
    transform = QgsCoordinateTransform(utm(), wgs84(), QgsProject.instance())
    return [transform.transform(p) for p in points]


def test_format():
    assert format_length(845.2) == "845,20 m"
    assert format_length(12_345.6) == "12,346 km"
    assert format_area(850.54) == "850,5 m²"
    assert format_area(123_456.7) == "12,3457 ha"
    assert format_area(3_456_000) == "3,456 km²"


def test_measure_line(qgis_app):
    result = measure_line(SQUARE[:3], utm())
    assert result.plan_length == pytest.approx(200)
    assert len(result.segments) == 2
    # Sur le terrain, un peu plus que sur le plan (facteur d'échelle UTM < 1).
    assert 200.05 < result.length < 200.09
    lines = result.lines()
    assert lines[0] == "Distance : 200,07 m"
    assert lines[1] == "Dernier segment : " + format_length(result.segments[-1])
    assert lines[2] == "Sur le plan UTM 31N : 200,00 m"


def test_measure_polygon(qgis_app):
    result = measure_polygon(SQUARE, utm())
    assert result.plan_area == pytest.approx(10_000)
    assert result.plan_length == pytest.approx(400)
    # Environ 7 m² de plus par hectare sur le terrain, à Cotonou.
    assert 10_005 < result.area < 10_009
    assert result.lines()[1] == "soit 1 ha 00 a 07 ca"
    assert result.lines()[3] == "Sur le plan UTM 31N : 1,0000 ha"


def test_same_result_from_a_map_in_degrees(qgis_app):
    """La mesure ne dépend pas du SCR de la carte."""
    in_degrees = measure_polygon(to_wgs84(SQUARE), wgs84())
    in_metres = measure_polygon(SQUARE, utm())
    assert in_degrees.area == pytest.approx(in_metres.area, rel=1e-6)
    assert in_degrees.plan_area == pytest.approx(10_000, rel=1e-6)
    line = measure_line(to_wgs84(SQUARE[:2]), wgs84())
    assert line.length == pytest.approx(measure_line(SQUARE[:2], utm()).length, rel=1e-6)


def test_degenerate_inputs(qgis_app):
    assert measure_line([SQUARE[0]], utm()).length == 0
    two_points = measure_polygon(SQUARE[:2], utm())
    assert two_points.area == 0 and two_points.plan_length == pytest.approx(200)
