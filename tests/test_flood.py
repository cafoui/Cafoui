"""Tests du module « risque d'inondation » (core/flood.py), sans affichage.

Les données sont synthétiques : un MNT de 200 × 200 cellules de 10 m avec une
vallée nord-sud au centre (altitude = 2 m + 0,1 m par cellule d'écart à l'axe),
et une rivière qui suit l'axe de la vallée.
"""

import os

import numpy
import pytest
from osgeo import gdal, osr
from qgis.core import (
    QgsFeature,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
)

from cafoui.core import flood
from cafoui.core.flood import (
    WATER,
    FloodError,
    FloodSettings,
    class_label,
    exposure,
    flood_zones,
    is_flood_layer,
    load_result,
)

SIZE = 200
ORIGIN = (430_000, 710_000)


def write_dem(path, epsg=32631):
    """MNT synthétique en vallée ; renvoie son chemin."""
    columns = numpy.arange(SIZE)
    dem = numpy.empty((SIZE, SIZE), numpy.float32)
    for row in range(SIZE):
        dem[row, :] = 2 + 0.1 * numpy.abs(columns - 100) + 0.01 * (SIZE - row)
    dataset = gdal.GetDriverByName("GTiff").Create(path, SIZE, SIZE, 1, gdal.GDT_Float32)
    dataset.SetGeoTransform((ORIGIN[0], 10, 0, ORIGIN[1], 0, -10))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32631)
    dataset.SetProjection(srs.ExportToWkt())
    dataset.GetRasterBand(1).WriteArray(dem)
    dataset = None
    if epsg != 32631:
        warped = path.replace(".tif", f"_{epsg}.tif")
        gdal.Warp(warped, path, dstSRS=f"EPSG:{epsg}")
        return warped
    return path


def vector(kind, wkts, name="couche", crs="EPSG:32631"):
    layer = QgsVectorLayer(f"{kind}?crs={crs}", name, "memory")
    for wkt in wkts:
        feature = QgsFeature()
        feature.setGeometry(QgsGeometry.fromWkt(wkt))
        layer.dataProvider().addFeature(feature)
    layer.updateExtents()
    return layer


@pytest.fixture
def dem(qgis_app, tmp_path):
    return QgsRasterLayer(write_dem(str(tmp_path / "mnt.tif")), "mnt")


@pytest.fixture
def river(qgis_app):
    return vector("LineString", ["LINESTRING(431005 710000, 431005 708000)"], "riviere")


@pytest.fixture
def zones(dem, river, tmp_path):
    return load_result(flood_zones(dem, river, str(tmp_path / "zones.tif")), "Zones")


# ----------------------------------------------------------------------
# Paramètres
# ----------------------------------------------------------------------
@pytest.mark.parametrize("thresholds", [(3, 1, 5), (0, 3, 5), (1, 3, 3)])
def test_thresholds_must_increase(thresholds):
    with pytest.raises(FloodError, match="croissants"):
        FloodSettings(thresholds=thresholds).check()


def test_distance_must_be_positive():
    with pytest.raises(FloodError, match="positive"):
        FloodSettings(max_distance=0).check()


def test_class_labels():
    assert class_label(1) == "Très élevé"
    assert class_label(4) == "Faible"
    assert class_label(WATER) == "Cours d'eau / plan d'eau"


# ----------------------------------------------------------------------
# Calcul des zones
# ----------------------------------------------------------------------
def test_flood_zones_classes_and_areas(dem, river, tmp_path):
    result = flood_zones(dem, river, str(tmp_path / "zones"))
    assert result.path.endswith("zones.tif") and os.path.exists(result.path)
    assert result.cell_size == pytest.approx(10)
    assert result.notes == []
    # 0,1 m par cellule : < 1 m sur 10 cellules de part et d'autre, etc.
    assert result.areas[1] == pytest.approx(36, abs=1)
    assert result.areas[2] == pytest.approx(80, abs=1)
    assert result.areas[3] == pytest.approx(80, abs=1)
    assert result.areas[4] == pytest.approx(202, abs=1)
    assert result.areas[WATER] == pytest.approx(2, abs=0.5)
    # Toute la surface du MNT (400 ha) est classée.
    assert sum(result.areas.values()) == pytest.approx(400, abs=0.5)

    dataset = gdal.Open(result.path)
    band = dataset.GetRasterBand(1)
    assert band.GetNoDataValue() == 0
    values = band.ReadAsArray()
    assert values[100, 100] == WATER and values[100, 105] == 1 and values[100, 0] == 4


def test_thresholds_change_the_classes(dem, river, tmp_path):
    narrow = flood_zones(dem, river, str(tmp_path / "a.tif"), FloodSettings((0.5, 1, 2)))
    assert narrow.areas[1] < 36 and narrow.areas[4] > 202


def test_max_distance_limits_the_study(dem, river, tmp_path):
    result = flood_zones(dem, river, str(tmp_path / "a.tif"), FloodSettings(max_distance=300))
    # Au-delà de 300 m de l'eau, plus de classe : la surface étudiée diminue.
    assert sum(result.areas.values()) < 400 - 50


def test_table(dem, river, tmp_path):
    headers, rows = flood_zones(dem, river, str(tmp_path / "a.tif")).table()
    assert headers == ["Classe de risque", "Surface (ha)", "Part des terres (%)"]
    assert [row[0] for row in rows] == ["Très élevé", "Élevé", "Modéré", "Faible",
                                        "Cours d'eau / plan d'eau"]
    assert sum(row[2] for row in rows[:4]) == pytest.approx(100, abs=0.2)
    assert rows[4][2] == ""


def test_geographic_dem_is_reprojected(qgis_app, river, tmp_path):
    dem = QgsRasterLayer(write_dem(str(tmp_path / "mnt.tif"), epsg=4326), "mnt4326")
    result = flood_zones(dem, river, str(tmp_path / "z.tif"))
    assert any("reprojeté" in note for note in result.notes)
    assert result.areas[1] > 20
    assert QgsRasterLayer(result.path).crs().authid() == "EPSG:32631"


def test_water_polygon(dem, tmp_path):
    lake = vector("Polygon", ["POLYGON((430980 709500, 431030 709500, 431030 709000, "
                              "430980 709000, 430980 709500))"], "lac")
    result = flood_zones(dem, lake, str(tmp_path / "z.tif"))
    assert result.areas[WATER] == pytest.approx(2.5, abs=1)


def test_water_outside_dem(dem, tmp_path):
    far = vector("LineString", ["LINESTRING(500000 710000, 500000 708000)"], "loin")
    with pytest.raises(FloodError, match="ne recouvre le MNT"):
        flood_zones(dem, far, str(tmp_path / "z.tif"))


def test_wrong_inputs(dem, river, tmp_path):
    points = vector("Point", ["POINT(431005 709000)"], "puits")
    with pytest.raises(FloodError, match="lignes"):
        flood_zones(dem, points, str(tmp_path / "z.tif"))
    with pytest.raises(FloodError, match="aucune entité"):
        flood_zones(dem, vector("LineString", [], "vide"), str(tmp_path / "z.tif"))
    with pytest.raises(FloodError, match="raster"):
        flood_zones(river, river, str(tmp_path / "z.tif"))
    with pytest.raises(FloodError, match="fichier du résultat"):
        flood_zones(dem, river, "")


def test_too_large(dem, river, tmp_path, monkeypatch):
    monkeypatch.setattr(flood, "MAX_CELLS", 1000)
    with pytest.raises(FloodError, match="trop grand"):
        flood_zones(dem, river, str(tmp_path / "z.tif"))


def test_progress_is_reported(dem, river, tmp_path):
    values = []
    flood.compute(flood.prepare(dem, river, str(tmp_path / "z.tif")), values.append)
    assert values and values == sorted(values) and values[-1] == 100


# ----------------------------------------------------------------------
# Couche résultat
# ----------------------------------------------------------------------
def test_result_layer(zones):
    assert zones.isValid() and is_flood_layer(zones)
    assert zones.renderer().type() == "paletted"
    labels = [entry.label for entry in zones.renderer().classes()]
    assert "Très élevé" in labels and "Faible" in labels
    assert "indicati" in zones.metadata().abstract()
    assert not is_flood_layer(QgsVectorLayer("Point", "x", "memory"))


# ----------------------------------------------------------------------
# Éléments exposés
# ----------------------------------------------------------------------
def test_exposure_points(zones):
    schools = vector("Point", [f"POINT({x} 709000)" for x in (431010, 431020, 431300, 431800)],
                     "ecoles")
    exposed, (headers, rows) = exposure(schools, zones, QgsProject.instance())
    assert [f["risque"] for f in exposed.getFeatures()] == ["Très élevé", "Très élevé",
                                                           "Modéré", "Faible"]
    assert exposed.featureCount() == 4 and schools.fields().indexOf("risque") < 0
    assert headers == ["Classe de risque", "Nombre", "Part (%)"]
    counts = {row[0]: row[1] for row in rows}
    assert counts["Très élevé"] == 2 and counts["Modéré"] == 1 and counts["Faible"] == 1


def test_exposure_lines_and_polygons(zones):
    road = vector("LineString", ["LINESTRING(431500 709500, 431900 709500)",
                                 "LINESTRING(430500 709500, 431500 709500)"], "routes")
    exposed, _ = exposure(road, zones)
    # La 2e route franchit la rivière : on retient la classe la plus grave des
    # terres traversées (le lit lui-même n'est pas une classe de risque).
    assert [f["risque"] for f in exposed.getFeatures()] == ["Faible", "Très élevé"]

    # 1er parc : déborde sur la bande « Très élevé » (x < 431100) ; 2e : tout en « Élevé ».
    parks = vector("Polygon", ["POLYGON((431040 709000, 431200 709000, 431200 709100, "
                               "431040 709100, 431040 709000))",
                               "POLYGON((431120 709000, 431200 709000, 431200 709100, "
                               "431120 709100, 431120 709000))"], "parcs")
    exposed, _ = exposure(parks, zones)
    assert [f["risque"] for f in exposed.getFeatures()] == ["Très élevé", "Élevé"]


def test_exposure_other_crs(zones):
    # Point de l'axe de la vallée exprimé en degrés.
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform
    transform = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:32631"),
                                       QgsCoordinateReferenceSystem("EPSG:4326"),
                                       QgsProject.instance())
    point = transform.transform(QgsPointXY(431300, 709000))
    wells = vector("Point", [f"POINT({point.x()} {point.y()})"], "puits", "EPSG:4326")
    exposed, _ = exposure(wells, zones)
    assert [f["risque"] for f in exposed.getFeatures()] == ["Modéré"]


def test_exposure_outside_is_empty(zones):
    far = vector("Point", ["POINT(500000 700000)"], "loin")
    exposed, (_, rows) = exposure(far, zones)
    value = next(exposed.getFeatures())["risque"]
    assert value in (None, "") or "Hors" in str(value)
    assert sum(row[1] for row in rows) == 1


def test_exposure_wrong_inputs(zones, river):
    with pytest.raises(FloodError):
        exposure(zones, zones)
    with pytest.raises(FloodError):
        exposure(river, river)
