"""Tests de la configuration du projet (SCR et emprise du Bénin)."""

from qgis.core import QgsProject

from cafoui.core.project import (
    DEFAULT_CRS_AUTHID,
    GEOGRAPHIC_CRS_AUTHID,
    benin_extent,
    configure_project,
    default_crs,
    geographic_crs,
    new_project,
)


def test_default_crs_is_utm_31n(qgis_app):
    crs = default_crs()
    assert crs.isValid()
    assert crs.authid() == DEFAULT_CRS_AUTHID == "EPSG:32631"
    assert not crs.isGeographic()


def test_geographic_crs_is_supported(qgis_app):
    crs = geographic_crs()
    assert crs.isValid()
    assert crs.authid() == GEOGRAPHIC_CRS_AUTHID
    assert crs.isGeographic()


def test_benin_extent_in_wgs84(qgis_app):
    extent = benin_extent(geographic_crs())
    # Cotonou (2,42° E ; 6,37° N) et Malanville (3,39° E ; 11,87° N).
    assert extent.contains(2.42, 6.37)
    assert extent.contains(3.39, 11.87)


def test_benin_extent_in_utm(qgis_app):
    extent = benin_extent()
    # Ordres de grandeur en UTM 31N : X entre ~300 et ~600 km, Y entre ~680 et ~1 380 km.
    assert 250_000 < extent.xMinimum() < 350_000
    assert 550_000 < extent.xMaximum() < 650_000
    assert 650_000 < extent.yMinimum() < 700_000
    assert 1_350_000 < extent.yMaximum() < 1_400_000


def test_configure_and_new_project(qgis_app):
    project = QgsProject()
    configure_project(project, geographic_crs())
    assert project.crs().authid() == GEOGRAPHIC_CRS_AUTHID
    new_project(project)
    assert project.crs().authid() == DEFAULT_CRS_AUTHID
