"""Tests du chargement des CSV de points."""

import pytest

from cafoui.core.csv_xy import (
    CsvXyParams,
    csv_xy_uri,
    detect_encoding,
    guess_crs_authid,
    guess_delimiter,
    guess_params,
    guess_xy_fields,
    load_csv_xy,
    read_preview,
)
from cafoui.core.layers import LayerLoadError
from tests import data_factory as factory

EXCEL_FR = "nom;longitude;latitude\nCotonou;2,4183;6,3654\nPorto-Novo;2,6036;6,4969\nBohicon;2,0667;7,1786\n"
INTERNATIONAL = "name,x,y\nCotonou,2.4183,6.3654\nParakou,2.6289,9.3372\n"
UTM = "id;X;Y\n1;435000.5;704000.2\n2;455000;718000\n"


def test_guess_delimiter():
    assert guess_delimiter(EXCEL_FR) == ";"
    assert guess_delimiter(INTERNATIONAL) == ","
    assert guess_delimiter("a\tb\n1\t2\n") == "\t"


def test_guess_xy_fields():
    assert guess_xy_fields(["nom", "Longitude", "Latitude"]) == ("Longitude", "Latitude")
    assert guess_xy_fields(["id", "X", "Y"]) == ("X", "Y")
    assert guess_xy_fields(["site", "est", "nord"]) == ("est", "nord")
    assert guess_xy_fields(["a", "b"]) == (None, None)


def test_guess_crs():
    assert guess_crs_authid("lon", "lat", [], []) == "EPSG:4326"
    assert guess_crs_authid("X", "Y", ["2,41"], ["6,36"]) == "EPSG:4326"
    assert guess_crs_authid("X", "Y", ["435000"], ["704000"]) == "EPSG:32631"


def test_detect_encoding(tmp_path):
    utf8 = factory.make_csv(str(tmp_path), "a.csv", "nom;x;y\nDassa-Zoumé;1;2\n")
    cp1252 = factory.make_csv(str(tmp_path), "b.csv", "nom;x;y\nDassa-Zoumé;1;2\n", "cp1252")
    assert detect_encoding(utf8) == "UTF-8"
    assert detect_encoding(cp1252) == "windows-1252"


def test_read_preview(tmp_path):
    path = factory.make_csv(str(tmp_path), "villes.csv", EXCEL_FR)
    fields, rows, delimiter, encoding = read_preview(path)
    assert fields == ["nom", "longitude", "latitude"]
    assert rows[0] == ["Cotonou", "2,4183", "6,3654"]
    assert delimiter == ";"
    assert encoding == "UTF-8"


def test_guess_params_excel_french(tmp_path):
    params = guess_params(factory.make_csv(str(tmp_path), "villes.csv", EXCEL_FR))
    assert (params.x_field, params.y_field) == ("longitude", "latitude")
    assert params.delimiter == ";"
    assert params.decimal_comma
    assert params.crs_authid == "EPSG:4326"


def test_guess_params_utm(tmp_path):
    params = guess_params(factory.make_csv(str(tmp_path), "bornes.csv", UTM))
    assert params.crs_authid == "EPSG:32631"
    assert not params.decimal_comma


def test_uri_round_trip(tmp_path):
    """Les paramètres se relisent à l'identique, même avec des caractères spéciaux."""
    from qgis.PyQt.QtCore import QUrl, QUrlQuery

    path = str(tmp_path / "mes points & co.csv")
    params = CsvXyParams(path, "x&1", "y", delimiter="\t", decimal_comma=True)
    url = QUrl(csv_xy_uri(params))
    assert url.toLocalFile() == path
    query = QUrlQuery(url)
    decoded = QUrl.ComponentFormattingOption.FullyDecoded
    assert query.queryItemValue("delimiter", decoded) == "\t"
    assert query.queryItemValue("xField", decoded) == "x&1"
    assert query.queryItemValue("decimalPoint", decoded) == ","


@pytest.mark.parametrize("text,expected_crs", [(EXCEL_FR, "EPSG:4326"),
                                               (INTERNATIONAL, "EPSG:4326"),
                                               (UTM, "EPSG:32631")])
def test_load_csv(qgis_app, tmp_path, text, expected_crs):
    path = factory.make_csv(str(tmp_path), "points.csv", text)
    layer = load_csv_xy(guess_params(path)).layer
    assert layer.isValid()
    assert layer.crs().authid() == expected_crs
    assert layer.featureCount() == text.count("\n") - 1
    first = next(layer.getFeatures())
    assert not first.geometry().isNull()
    if text is EXCEL_FR:
        assert first.geometry().asPoint().x() == pytest.approx(2.4183)


def test_load_csv_cp1252(qgis_app, tmp_path):
    path = factory.make_csv(str(tmp_path), "w.csv", "nom;x;y\nDassa-Zoumé;2,2;7,7\n", "cp1252")
    layer = load_csv_xy(guess_params(path)).layer
    assert next(layer.getFeatures())["nom"] == "Dassa-Zoumé"


def test_load_csv_errors(qgis_app, tmp_path):
    with pytest.raises(LayerLoadError):
        load_csv_xy(CsvXyParams(str(tmp_path / "absent.csv"), "x", "y"))
    path = factory.make_csv(str(tmp_path), "p.csv", INTERNATIONAL)
    with pytest.raises(LayerLoadError):
        load_csv_xy(CsvXyParams(path, "", "y"))
