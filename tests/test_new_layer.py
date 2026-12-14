"""Création d'une couche vide (module 12a)."""

import os

import pytest
from qgis.core import Qgis, QgsFeature, QgsGeometry, QgsVectorLayer

from cafoui.core.new_layer import FieldSpec, NewLayerError, create_layer, existing_layer_names


@pytest.mark.parametrize("geometry, expected", [
    ("point", Qgis.GeometryType.Point),
    ("line", Qgis.GeometryType.Line),
    ("polygon", Qgis.GeometryType.Polygon),
])
def test_create_empty_layer(qgis_app, tmp_path, geometry, expected):
    path = str(tmp_path / "terrain.gpkg")
    source = create_layer(path, geometry, [FieldSpec("nom", "text"), FieldSpec("niveaux", "integer"),
                                           FieldSpec("surface", "decimal"),
                                           FieldSpec("releve", "date")])
    layer = QgsVectorLayer(source, "terrain", "ogr")
    assert layer.isValid() and layer.featureCount() == 0
    assert layer.geometryType() == expected
    assert layer.crs().authid() == "EPSG:32631"
    assert layer.fields().names() == ["fid", "nom", "niveaux", "surface", "releve"]
    assert [layer.fields().field(n).isNumeric() for n in ("nom", "niveaux", "surface")] == \
        [False, True, True]


def test_new_layer_can_receive_features(qgis_app, tmp_path):
    source = create_layer(str(tmp_path / "bornes.gpkg"), "point", [FieldSpec("borne")],
                          crs_authid="EPSG:4326")
    layer = QgsVectorLayer(source, "bornes", "ogr")
    assert layer.crs().authid() == "EPSG:4326"
    layer.startEditing()
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromWkt("POINT(2.42 6.37)"))
    feature["borne"] = "B1"
    assert layer.addFeature(feature) and layer.commitChanges()
    assert [f["borne"] for f in QgsVectorLayer(source, "copie", "ogr").getFeatures()] == ["B1"]


def test_second_layer_is_added_to_existing_file(qgis_app, tmp_path):
    path = str(tmp_path / "projet.gpkg")
    create_layer(path, "polygon", name="parcelles")
    create_layer(path, "point", name="bornes")
    assert sorted(existing_layer_names(path)) == ["bornes", "parcelles"]
    with pytest.raises(NewLayerError, match="déjà une couche"):
        create_layer(path, "line", name="Parcelles")     # majuscules comprises
    assert sorted(existing_layer_names(path)) == ["bornes", "parcelles"]


@pytest.mark.parametrize("fields, message", [
    ([FieldSpec("")], "pas de nom"),
    ([FieldSpec("2e_nom")], "pas valide"),
    ([FieldSpec("propriétaire")], "pas valide"),
    ([FieldSpec("fid")], "réservé"),
    ([FieldSpec("nom"), FieldSpec("NOM")], "deux fois"),
    ([FieldSpec("nom", "couleur")], "inconnu"),
])
def test_invalid_fields(qgis_app, tmp_path, fields, message):
    path = str(tmp_path / "x.gpkg")
    with pytest.raises(NewLayerError, match=message):
        create_layer(path, "point", fields)
    assert not os.path.exists(path)


def test_other_errors(qgis_app, tmp_path):
    with pytest.raises(NewLayerError, match="GeoPackage"):
        create_layer(str(tmp_path / "x.shp"), "point")
    with pytest.raises(NewLayerError, match="géométrie inconnu"):
        create_layer(str(tmp_path / "x.gpkg"), "cercle")
    with pytest.raises(NewLayerError, match="coordonnées inconnu"):
        create_layer(str(tmp_path / "x.gpkg"), "point", crs_authid="EPSG:999999")
    with pytest.raises(NewLayerError, match="dossier n'existe pas"):
        create_layer(str(tmp_path / "absent" / "x.gpkg"), "point")
