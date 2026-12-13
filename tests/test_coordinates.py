"""Tests de la saisie et de la conversion de coordonnées (module 15b)."""

import pytest
from qgis.core import QgsPointXY

from cafoui.core.coordinates import (
    CoordinateError,
    format_dms,
    in_benin,
    parse_angle,
    parse_number,
    parse_point,
    point_report,
    transform_point,
    utm_crs,
    wgs84_crs,
)


@pytest.mark.parametrize("text, expected", [
    ("6.3654", 6.3654),
    ("6,3654", 6.3654),
    ("-2.5", -2.5),
    ("6°21'55.4\" N", 6 + 21 / 60 + 55.4 / 3600),
    ("6° 21′ 55,4″ N", 6 + 21 / 60 + 55.4 / 3600),
    ("6 21 55.4", 6 + 21 / 60 + 55.4 / 3600),
    ("N 6°21,5'", 6 + 21.5 / 60),
    ("6°21'55\" S", -(6 + 21 / 60 + 55 / 3600)),
    ("6.5°", 6.5),
])
def test_parse_latitude(text, expected):
    assert parse_angle(text, "lat") == pytest.approx(expected)


@pytest.mark.parametrize("text, expected", [
    ("2°25'05\" E", 2 + 25 / 60 + 5 / 3600),
    ("1°30' O", -1.5),
    ("1 30 W", -1.5),
    ("2,4183", 2.4183),
])
def test_parse_longitude(text, expected):
    assert parse_angle(text, "lon") == pytest.approx(expected)


@pytest.mark.parametrize("text, axis, message", [
    ("", "lat", "vide"),
    ("abc", "lat", "lisible"),
    ("6°61'", "lat", "0 à 59"),
    ("6,5° 21'", "lat", "dernière partie"),
    ("95", "lat", "90"),
    ("200", "lon", "180"),
    ("2°25' N", "lon", "lettre N"),
    ("6 21 55 4", "lat", "lisible"),
])
def test_parse_angle_errors(text, axis, message):
    with pytest.raises(CoordinateError, match=message):
        parse_angle(text, axis)


def test_parse_number():
    assert parse_number("431 250,5") == 431250.5
    assert parse_number("431 250.5") == 431250.5
    with pytest.raises(CoordinateError):
        parse_number("12a")


@pytest.mark.parametrize("value, axis, expected", [
    (6 + 21 / 60 + 55.4 / 3600, "lat", "6°21'55,4\" N"),
    (-(6 + 5 / 3600), "lat", "6°00'05,0\" S"),
    (-1.5, "lon", "1°30'00,0\" O"),
    (2.999999999, "lon", "3°00'00,0\" E"),  # l'arrondi ne donne jamais 60"
])
def test_format_dms(value, axis, expected):
    assert format_dms(value, axis) == expected


def test_dms_round_trip():
    for value in (0.0, 2.41837, 6.36542, 11.9, -1.23456):
        assert parse_angle(format_dms(value, "lat", 3), "lat") == pytest.approx(value, abs=1e-6)


def test_parse_point(qgis_app):
    point = parse_point("431 250,5", "705120.3", utm_crs())
    assert (point.x(), point.y()) == (431250.5, 705120.3)
    point = parse_point("2°25'05\" E", "6°21'55\" N", wgs84_crs())
    assert point.x() == pytest.approx(2.41806, abs=1e-5)
    assert point.y() == pytest.approx(6.36528, abs=1e-5)
    with pytest.raises(CoordinateError, match="Y"):
        parse_point("431250", "", utm_crs())
    # En degrés, X est la longitude : une lettre N y est refusée.
    with pytest.raises(CoordinateError):
        parse_point("6°21' N", "2°25' E", wgs84_crs())


def test_utm_round_trip(qgis_app):
    """Cotonou : aller-retour UTM 31N ↔ WGS 84 à moins d'un centimètre."""
    lonlat = QgsPointXY(2.4183, 6.3654)
    utm = transform_point(lonlat, wgs84_crs(), utm_crs())
    assert 430_000 < utm.x() < 440_000 and 700_000 < utm.y() < 710_000
    back = transform_point(utm, utm_crs(), wgs84_crs())
    assert back.x() == pytest.approx(2.4183, abs=1e-7)
    assert back.y() == pytest.approx(6.3654, abs=1e-7)


def test_point_report(qgis_app):
    report = point_report(QgsPointXY(2.4183, 6.3654), wgs84_crs())
    assert report.inside_benin
    assert report.longitude == pytest.approx(2.4183)
    labels = [label for label, _ in report.lines()]
    assert labels == ["UTM 31N", "Degrés décimaux", "Degrés, minutes, secondes"]
    assert "6°21'55,4\" N" in report.text()
    assert "2,418300°" in report.text()


def test_swapped_coordinates_are_outside_benin(qgis_app):
    """X et Y inversés : le point tombe hors du Bénin, on peut le signaler."""
    assert in_benin(QgsPointXY(431250, 705120), utm_crs())
    assert not in_benin(QgsPointXY(705120, 431250), utm_crs())
    assert not in_benin(QgsPointXY(6.3654, 2.4183), wgs84_crs())
