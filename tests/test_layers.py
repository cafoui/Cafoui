"""Tests du chargement des fichiers (shapefile, GeoPackage, GeoJSON, GeoTIFF)."""

import pytest
from qgis.core import Qgis, QgsProject, QgsRasterLayer, QgsVectorLayer

from cafoui.core.layers import (
    LayerLoadError,
    add_layer,
    file_kind,
    is_basemap,
    layer_extent_in_crs,
    list_sublayers,
    load_file,
)
from cafoui.core.project import default_crs
from tests import data_factory as factory


def test_file_kind():
    assert file_kind("a/b/routes.SHP") == "vector"
    assert file_kind("x.gpkg") == "vector"
    assert file_kind("x.geojson") == "vector"
    assert file_kind("mnt.tif") == "raster"
    assert file_kind("points.csv") == "csv"
    assert file_kind("notes.docx") is None


def test_load_shapefile(qgis_app, tmp_path):
    loaded = load_file(factory.make_shapefile(str(tmp_path)))
    assert len(loaded) == 1
    layer = loaded[0].layer
    assert isinstance(layer, QgsVectorLayer)
    assert layer.name() == "villes"
    assert layer.featureCount() == 3
    assert layer.crs().authid() == "EPSG:4326"
    assert not loaded[0].crs_was_missing


def test_shapefile_without_prj_gets_default_crs(qgis_app, tmp_path):
    loaded = load_file(factory.make_shapefile(str(tmp_path), with_prj=False))
    assert loaded[0].crs_was_missing
    assert loaded[0].layer.crs().authid() == "EPSG:32631"


def test_load_geojson(qgis_app, tmp_path):
    loaded = load_file(factory.make_geojson(str(tmp_path)))
    assert loaded[0].layer.featureCount() == 3
    assert loaded[0].layer.name() == "villes"


def test_geopackage_sublayers(qgis_app, tmp_path):
    path = factory.make_geopackage(str(tmp_path))
    names = sorted(detail.name() for detail in list_sublayers(path))
    assert names == ["villes", "villes_bis"]

    all_layers = load_file(path)
    assert sorted(item.layer.name() for item in all_layers) == ["villes", "villes_bis"]

    only_one = load_file(path, ["villes_bis"])
    assert [item.layer.name() for item in only_one] == ["villes_bis"]

    with pytest.raises(LayerLoadError):
        load_file(path, ["inexistante"])


def test_load_geotiff(qgis_app, tmp_path):
    loaded = load_file(factory.make_geotiff(str(tmp_path)))
    layer = loaded[0].layer
    assert isinstance(layer, QgsRasterLayer)
    assert layer.crs().authid() == "EPSG:32631"
    assert layer.width() == 10


def test_errors(qgis_app, tmp_path):
    with pytest.raises(LayerLoadError, match="introuvable"):
        load_file(str(tmp_path / "absent.shp"))
    other = tmp_path / "notes.docx"
    other.write_text("x")
    with pytest.raises(LayerLoadError, match="non pris en charge"):
        load_file(str(other))
    broken = tmp_path / "casse.geojson"
    broken.write_text("{ ceci n'est pas du json")
    with pytest.raises(LayerLoadError):
        load_file(str(broken))


def test_add_layer_order(qgis_app):
    project = QgsProject()
    basemap = factory.memory_points(name="fond")
    first = factory.memory_points(name="premiere")
    second = factory.memory_points(name="seconde")
    add_layer(project, first)
    add_layer(project, basemap, basemap=True)
    add_layer(project, second)
    order = [layer.name() for layer in project.layerTreeRoot().layerOrder()]
    # Les données sont au-dessus, le fond de carte tout en bas.
    assert order == ["seconde", "premiere", "fond"]
    assert is_basemap(basemap) and not is_basemap(first)


def test_layer_extent_in_crs(qgis_app):
    layer = factory.memory_points()
    extent = layer_extent_in_crs(layer, default_crs())
    # Cotonou en UTM 31N : X ≈ 435 km, Y ≈ 704 km.
    assert extent.xMinimum() == pytest.approx(435_000, abs=2_000)
    assert extent.yMinimum() == pytest.approx(704_000, abs=2_000)

    empty = QgsVectorLayer("Point?crs=EPSG:4326", "vide", "memory")
    assert layer_extent_in_crs(empty, default_crs()) is None


@pytest.mark.parametrize("extension", [".gpkg", ".shp", ".geojson"])
def test_export_layer(qgis_app, tmp_path, extension):
    from cafoui.core.layers import export_layer

    parcels = factory.memory_parcels()
    source = export_layer(parcels, str(tmp_path / f"export{extension}"))
    copy = QgsVectorLayer(source, "copie", "ogr")
    assert copy.isValid() and copy.featureCount() == 4
    assert "L'Akpakpa" in [f["nom"] for f in copy.getFeatures()]
    expected_crs = "EPSG:4326" if extension == ".geojson" else "EPSG:32631"
    assert copy.crs().authid() == expected_crs


def test_export_selected_and_errors(qgis_app, tmp_path):
    from cafoui.core.layers import export_layer

    parcels = factory.memory_parcels()
    with pytest.raises(LayerLoadError, match="Aucune entité"):
        export_layer(parcels, str(tmp_path / "a.gpkg"), only_selected=True)
    parcels.selectByExpression('"code" = 2')
    source = export_layer(parcels, str(tmp_path / "a.gpkg"), only_selected=True)
    assert QgsVectorLayer(source, "c", "ogr").featureCount() == 1
    with pytest.raises(LayerLoadError, match="non pris en charge"):
        export_layer(parcels, str(tmp_path / "a.dxf"))


# ----------------------------------------------------------------------
# Données de terrain : GPX, KML, KMZ (module 15a)
# ----------------------------------------------------------------------
def test_gpx_sublayers(qgis_app, tmp_path):
    from cafoui.core.layers import checked_by_default, sublayer_label

    path = factory.make_gpx(str(tmp_path))
    assert file_kind(path) == "vector"
    details = list_sublayers(path)
    # Les couches vides (itinéraires) sont écartées.
    assert [d.name() for d in details] == ["waypoints", "tracks", "track_points"]
    assert [sublayer_label(d, path) for d in details] == ["Points GPS", "Traces",
                                                          "Points des traces"]
    assert [checked_by_default(d, path) for d in details] == [True, True, False]
    loaded = load_file(path, ["waypoints", "tracks"])
    names = [item.layer.name() for item in loaded]
    assert names == ["releve — Points GPS", "releve — Traces"]
    waypoints, tracks = (item.layer for item in loaded)
    assert waypoints.featureCount() == 2 and tracks.featureCount() == 1
    assert waypoints.crs().authid() == "EPSG:4326"
    assert sorted(f["name"] for f in waypoints.getFeatures()) == ["Borne B1", "Borne B2"]
    assert tracks.geometryType() == Qgis.GeometryType.Line


@pytest.mark.parametrize("zipped", [False, True])
def test_kml_and_kmz(qgis_app, tmp_path, zipped):
    path = factory.make_kml(str(tmp_path), zipped)
    details = list_sublayers(path)
    assert [d.name() for d in details] == ["Puits", "Zones"]
    loaded = {item.layer.name(): item.layer for item in load_file(path)}
    assert set(loaded) == {"Puits", "Zones"}
    assert loaded["Puits"].featureCount() == 2
    assert loaded["Puits"].geometryType() == Qgis.GeometryType.Point
    assert loaded["Zones"].geometryType() == Qgis.GeometryType.Polygon
    assert "Puits 1" in [f["Name"] for f in loaded["Puits"].getFeatures()]


# ----------------------------------------------------------------------
# Export vers GPS et téléphone : GPX, KML (module 17c)
# ----------------------------------------------------------------------
def _memory(kind, rows, fields="nom:string&field=prof:double"):
    layer = QgsVectorLayer(f"{kind}?crs=EPSG:32631&field={fields}", "forages", "memory")
    from qgis.core import QgsFeature, QgsGeometry

    for wkt, values in rows:
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromWkt(wkt))
        feature.setAttributes(values)
        layer.dataProvider().addFeature(feature)
    return layer


def test_export_gpx_points_and_tracks(qgis_app, tmp_path):
    from cafoui.core.layers import export_layer

    wells = _memory("MultiPoint", [("MULTIPOINT((431250 705120), (431300 705150))", ["F1", 42.5]),
                                   ("MULTIPOINT((431400 705200))", ["F2", 30.0])])
    source = export_layer(wells, str(tmp_path / "forages.gpx"))
    assert source.endswith("|layername=waypoints")
    loaded = {item.layer.name(): item.layer for item in load_file(str(tmp_path / "forages.gpx"))}
    points = next(layer for name, layer in loaded.items() if "Points GPS" in name or
                  name == "forages")
    assert points.crs().authid() == "EPSG:4326"
    assert sorted(f["name"] for f in points.getFeatures()) == ["F1", "F1", "F2"]
    assert points.extent().xMinimum() == pytest.approx(2.3783, abs=0.001)   # degrés

    road = _memory("LineString", [("LINESTRING(431250 705120, 432000 706000)", ["Piste", 0])])
    source = export_layer(road, str(tmp_path / "piste.gpx"))
    tracks = QgsVectorLayer(source, "traces", "ogr")
    assert tracks.featureCount() == 1 and next(tracks.getFeatures())["name"] == "Piste"

    with pytest.raises(LayerLoadError, match="KML"):
        export_layer(factory.memory_parcels(), str(tmp_path / "parcelles.gpx"))


def test_export_kml_keeps_polygons_and_names(qgis_app, tmp_path):
    from cafoui.core.layers import export_layer, name_field

    parcels = factory.memory_parcels()
    assert name_field(parcels) == "nom"
    source = export_layer(parcels, str(tmp_path / "parcelles.kml"))
    copy = QgsVectorLayer(source, "copie", "ogr")
    assert copy.isValid() and copy.featureCount() == 4
    assert copy.crs().authid() == "EPSG:4326"
    assert "L'Akpakpa" in [f["Name"] for f in copy.getFeatures()]
