"""Tests du relief : courbes de niveau, pentes, ombrage, profil (module 16)."""

import pytest
from qgis.core import QgsCoordinateReferenceSystem, QgsPointXY, QgsRasterLayer

from cafoui.core.relief import (
    CONTOURS_PROPERTY,
    ReliefError,
    contours,
    elevation_profile,
    hillshade,
    slope,
)
from tests import data_factory as factory

# Centre de la colline (sommet à 60 m), en UTM 31N.
TOP = QgsPointXY(430_505, 709_495)


@pytest.fixture
def dem(qgis_app, tmp_path):
    return QgsRasterLayer(factory.make_dem(str(tmp_path)), "mnt")


def utm():
    return QgsCoordinateReferenceSystem("EPSG:32631")


def test_contours(dem, tmp_path):
    # Base 5 m : aucun niveau ne tombe pile sur le plateau (10 m) ni sur le sommet (60 m),
    # où les versions de GDAL ne tracent pas toutes une courbe.
    layer = contours(dem, str(tmp_path / "courbes"), 10, base=5)
    assert layer.isValid() and layer.source().startswith(str(tmp_path / "courbes.gpkg"))
    assert layer.name() == "Courbes de niveau (10 m)"
    altitudes = sorted({round(f["altitude"]) for f in layer.getFeatures()})
    assert altitudes == [15, 25, 35, 45, 55]
    masters = {round(f["altitude"]) for f in layer.getFeatures() if f["maitresse"]}
    assert masters == {55}            # (55 − 5) / 10 = 5 intervalles
    assert layer.customProperty(CONTOURS_PROPERTY) == 10
    assert layer.labelsEnabled()
    # Les courbes de la colline sont des cercles fermés autour du sommet.
    curve = next(f for f in layer.getFeatures() if round(f["altitude"]) == 35)
    assert curve.geometry().boundingBox().contains(TOP)


def test_contours_errors(dem, tmp_path):
    with pytest.raises(ReliefError, match="positif"):
        contours(dem, str(tmp_path / "c.gpkg"), 0)
    with pytest.raises(ReliefError, match="trop petit"):
        contours(dem, str(tmp_path / "c.gpkg"), 0.01)
    with pytest.raises(ReliefError, match="Aucune courbe"):
        contours(dem, str(tmp_path / "c.gpkg"), 100, base=5)
    with pytest.raises(ReliefError, match="n'existe pas"):
        contours(dem, str(tmp_path / "absent" / "c.gpkg"), 10)
    with pytest.raises(ReliefError, match="valide"):
        contours(None, str(tmp_path / "c.gpkg"), 10)


@pytest.mark.parametrize("unit, expected", [("percent", 12.5), ("degrees", 7.125)])
def test_slope(dem, tmp_path, unit, expected):
    layer = slope(dem, str(tmp_path / "pentes"), unit)
    assert layer.isValid() and layer.source().endswith("pentes.tif")
    # Sur le flanc de la colline : 50 m de dénivelé sur 400 m.
    value, ok = layer.dataProvider().sample(QgsPointXY(430_505 + 200, 709_495), 1)
    assert ok and value == pytest.approx(expected, rel=0.05)
    # Plateau : pente nulle.
    value, ok = layer.dataProvider().sample(QgsPointXY(430_020, 709_020), 1)
    assert ok and value == pytest.approx(0, abs=0.01)


def test_slope_of_a_dem_in_degrees(qgis_app, tmp_path):
    """MNT en EPSG:4326 : l'échelle en mètres par degré garde des pentes justes."""
    dem = QgsRasterLayer(factory.make_dem(str(tmp_path), 4326), "mnt")
    assert dem.crs().isGeographic()
    layer = slope(dem, str(tmp_path / "pentes.tif"))
    stats = layer.dataProvider().bandStatistics(1)
    assert 10 < stats.maximumValue < 16


def test_hillshade(dem, tmp_path):
    layer = hillshade(dem, str(tmp_path / "ombrage.tif"))
    provider = layer.dataProvider()
    # Soleil au nord-ouest : le flanc nord-ouest est plus clair que le flanc sud-est.
    lit, _ = provider.sample(QgsPointXY(430_505 - 150, 709_495 + 150), 1)
    shaded, _ = provider.sample(QgsPointXY(430_505 + 150, 709_495 - 150), 1)
    assert lit > shaded
    assert layer.opacity() == pytest.approx(0.6)
    with pytest.raises(ReliefError, match="éclairage"):
        hillshade(dem, str(tmp_path / "o.tif"), altitude=0)


def test_profile_across_the_hill(dem):
    start, end = QgsPointXY(430_105, 709_495), QgsPointXY(430_905, 709_495)
    profile = elevation_profile(dem, [start, end], utm())
    assert profile.length == pytest.approx(800, rel=0.002)   # au sol, ≈ plan
    assert len(profile.distances) == len(profile.elevations) == len(profile.points)
    info = profile.summary()
    assert info["max"] == pytest.approx(60, abs=1.5)
    assert info["start"] == pytest.approx(10, abs=0.5) and info["end"] == pytest.approx(10, abs=0.5)
    assert info["climb"] == pytest.approx(50, abs=2) and info["descent"] == pytest.approx(50, abs=2)
    assert info["slope"] == pytest.approx(0, abs=0.2)
    lines = profile.summary_lines()
    assert lines[0].startswith("Longueur : ") and lines[2].startswith("Dénivelé : +")
    csv = profile.csv().splitlines()
    assert csv[0] == "distance_m;altitude_m" and csv[1].startswith("0,00;")


def test_profile_outside_the_dem(dem):
    profile = elevation_profile(dem, [QgsPointXY(429_000, 709_495), QgsPointXY(430_505, 709_495)],
                                utm())
    assert profile.elevations[0] is None and profile.elevations[-1] is not None
    assert ";\n" in profile.csv() or profile.csv().splitlines()[1].endswith(";")
    away = elevation_profile(dem, [QgsPointXY(0, 0), QgsPointXY(100, 0)], utm())
    assert away.summary() == {}
    assert away.summary_lines() == ["Aucune altitude : la ligne est hors du MNT."]
    with pytest.raises(ReliefError, match="deux points"):
        elevation_profile(dem, [TOP], utm())


def test_profile_from_a_map_in_degrees(dem):
    """La ligne peut être tracée sur une carte en EPSG:4326."""
    from qgis.core import QgsCoordinateTransform, QgsProject

    wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
    transform = QgsCoordinateTransform(utm(), wgs84, QgsProject.instance())
    points = [transform.transform(QgsPointXY(430_105, 709_495)),
              transform.transform(QgsPointXY(430_905, 709_495))]
    profile = elevation_profile(dem, points, wgs84)
    assert profile.length == pytest.approx(800, rel=0.002)
    assert profile.summary()["max"] == pytest.approx(60, abs=1.5)
    assert profile.points[0].x() == pytest.approx(points[0].x())


def test_dem_candidates(dem, tmp_path):
    from qgis.core import QgsProject

    from cafoui.core.relief import dem_candidates, nice_step

    project = QgsProject()
    shade = hillshade(dem, str(tmp_path / "o.tif"))
    project.addMapLayers([dem, shade])
    assert dem_candidates(project) == [dem]
    assert [nice_step(s) for s in (800, 50, 3, 0)] == [200, 10, 1, 1]
    assert nice_step(12) == 2.5
