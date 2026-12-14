"""Tests de la mise en forme française (sans QGIS)."""

from cafoui.core.formatting import THOUSANDS_SEPARATOR as S
from cafoui.core.formatting import format_coordinates, format_number


def test_format_number_uses_french_conventions():
    assert format_number(1234567.891, 2) == f"1{S}234{S}567,89"
    assert format_number(12.5, 1) == "12,5"
    assert format_number(999, 0) == "999"


def test_format_number_negative():
    assert format_number(-1234.5, 1) == f"-1{S}234,5"


def test_format_projected_coordinates():
    text = format_coordinates(432512.34, 1012345.81, geographic=False)
    assert text == f"X : 432{S}512,3 m   Y : 1{S}012{S}345,8 m"


def test_format_geographic_coordinates():
    text = format_coordinates(2.4012, 6.3654, geographic=True)
    assert text == "Lon : 2,40120°   Lat : 6,36540°"


def test_format_value():
    from cafoui.core.formatting import format_value

    assert format_value(None) == ""
    assert format_value(True) == "Oui"
    assert format_value(12) == "12"
    assert format_value(2.5) == "2,5"
    assert format_value(1 / 3) == "0,333333"
    assert format_value(3.0) == "3"
    assert format_value("Cotonou") == "Cotonou"
