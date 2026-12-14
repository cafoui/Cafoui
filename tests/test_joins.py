"""Tests de la jointure attributaire (module 17a)."""

import os

import pytest
from qgis.core import QgsFeature, QgsField, QgsVectorLayer

from cafoui.core.attributes import qt_field_types
from cafoui.core.benin import load_boundaries
from cafoui.core.geoprocessing import TEMPORARY_RESULT_PROPERTY
from cafoui.core.joins import (
    JoinError,
    join_key,
    join_table,
    read_table,
    sheet_names,
)

# Recensement fictif : noms en majuscules, sans accents, une commune inconnue,
# un doublon, une ligne sans nom.
CENSUS = """COMMUNE;POPULATION;TAUX_URBAIN;CODE
SEME-PODJI;222701;45,5;0901
ABOMEY-CALAVI;656358;60,2;0902
N'DALI;113604;12;0403
Cotonou;679012;100;1001
Commune imaginaire;1;0;9999
COTONOU;1;1;1001
;5;5;0000
"""


def write(path, text, encoding="utf-8"):
    with open(path, "w", encoding=encoding, newline="") as handle:
        handle.write(text)
    return str(path)


def test_join_key():
    assert join_key("Sèmè-Podji") == join_key("SEME PODJI") == "seme podji"
    assert join_key(12) == join_key("12") == join_key("012") == join_key(12.0) == "12"
    assert join_key("12,5") != join_key("12")
    assert join_key("") is None and join_key(None) is None


def test_read_csv_guesses_types(tmp_path):
    table = read_table(write(tmp_path / "recensement.csv", CENSUS, "cp1252"))
    assert table.name == "recensement"
    assert table.fields == ["COMMUNE", "POPULATION", "TAUX_URBAIN", "CODE"]
    assert table.types == ["text", "integer", "decimal", "text"]   # « 0901 » reste un code
    assert table.rows[0] == ["SEME-PODJI", 222701, 45.5, "0901"]
    assert table.rows[-1][0] is None


def test_read_spreadsheet(tmp_path):
    from osgeo import ogr

    path = str(tmp_path / "classeur.xlsx")
    dataset = ogr.GetDriverByName("XLSX").CreateDataSource(path)
    for sheet, rows in (("Notes", [("x",)]), ("Population", [("Djougou", "267812"),
                                                              ("Parakou", "255478")])):
        layer = dataset.CreateLayer(sheet, geom_type=ogr.wkbNone)
        for index in range(len(rows[0])):
            layer.CreateField(ogr.FieldDefn(f"Field{index + 1}", ogr.OFTString))
        header = ("commune", "habitants") if sheet == "Population" else ("note",)
        for values in [header] + rows:
            feature = ogr.Feature(layer.GetLayerDefn())
            for index, value in enumerate(values):
                feature.SetField(index, value)
            layer.CreateFeature(feature)
    dataset = None
    assert sheet_names(path) == ["Notes", "Population"]
    table = read_table(path, "Population")
    assert table.fields == ["commune", "habitants"]
    assert table.types == ["text", "integer"]
    assert table.rows == [["Djougou", 267812], ["Parakou", 255478]]
    with pytest.raises(JoinError, match="introuvable"):
        read_table(path, "Absente")


def test_read_errors(tmp_path):
    with pytest.raises(JoinError, match="introuvable"):
        read_table(str(tmp_path / "absent.csv"))
    with pytest.raises(JoinError, match="non pris en charge"):
        read_table(write(tmp_path / "a.shp", "x"))
    with pytest.raises(JoinError, match="vide"):
        read_table(write(tmp_path / "vide.csv", "\n\n"))


def test_join_communes_with_census(qgis_app, tmp_path):
    communes = load_boundaries("communes")
    table = read_table(write(tmp_path / "recensement.csv", CENSUS))
    result, report = join_table(communes, "nom", table, "COMMUNE",
                                ["POPULATION", "TAUX_URBAIN"])
    assert result.featureCount() == 77 and result.isSpatial()
    assert result.customProperty(TEMPORARY_RESULT_PROPERTY)
    assert result.name() == "Communes du Bénin + recensement"
    assert report.matched == 4 and report.total == 77
    assert report.added_fields == ["POPULATION", "TAUX_URBAIN"]
    values = {f["nom"]: (f["POPULATION"], f["TAUX_URBAIN"]) for f in result.getFeatures()}
    assert values["Sèmè-Podji"] == (222701, 45.5)
    assert values["N'Dali"][0] == 113604
    assert values["Cotonou"][0] == 679012            # première ligne retenue
    assert values["Djougou"][0] is None or str(values["Djougou"][0]) == "NULL"
    assert report.unused_rows == ["Commune imaginaire"]
    assert report.duplicates == ["COTONOU"]
    assert len(report.unmatched_features) == 73
    lines = report.lines()
    assert lines[0] == "4 entité(s) sur 77 ont trouvé leur ligne dans le tableau."
    assert lines[1].startswith("Sans correspondance dans le tableau (73) : ")
    assert lines[1].endswith("…")
    # La couche d'origine n'est pas modifiée.
    assert communes.fields().indexOf("POPULATION") < 0


def test_join_name_conflicts_and_numeric_keys(qgis_app, tmp_path):
    types = qt_field_types()
    layer = QgsVectorLayer("Point?crs=EPSG:32631", "puits", "memory")
    layer.dataProvider().addAttributes([QgsField("code", types["integer"]),
                                        QgsField("nom", types["text"])])
    layer.updateFields()
    for code in (1, 2):
        feature = QgsFeature(layer.fields())
        feature.setAttributes([code, f"Puits {code}"])
        layer.dataProvider().addFeature(feature)
    table = read_table(write(tmp_path / "analyses.csv", "code,nom,ph\n001,Analyse A,7.2\n"))
    result, report = join_table(layer, "code", table, "code", prefix="")
    assert report.added_fields == ["nom_2", "ph"]
    assert [f["ph"] for f in result.getFeatures()][0] == 7.2
    with pytest.raises(JoinError, match="Colonne inconnue"):
        join_table(layer, "code", table, "absente")
    with pytest.raises(JoinError, match="Champ inconnu"):
        join_table(layer, "absent", table, "code")
    with pytest.raises(JoinError, match="au moins une colonne"):
        join_table(layer, "code", table, "code", [])
    assert os.path.exists(tmp_path / "analyses.csv")


def test_best_key_column(qgis_app, tmp_path):
    from cafoui.core.joins import best_key_column

    communes = load_boundaries("communes")
    table = read_table(write(tmp_path / "recensement.csv", CENSUS))
    assert best_key_column(communes, "nom", table) == "COMMUNE"
    assert best_key_column(communes, "absent", table) == "COMMUNE"   # première colonne
