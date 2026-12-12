"""Tests de la configuration du projet (SCR et emprise du Bénin)."""

import os
import shutil
import zipfile

import pytest
from qgis.core import QgsProject, QgsRectangle
from qgis.PyQt import sip

from cafoui.core.geoprocessing import TEMPORARY_RESULT_PROPERTY
from cafoui.core.layers import add_layer, load_file
from cafoui.core.project import (
    DEFAULT_CRS_AUTHID,
    GEOGRAPHIC_CRS_AUTHID,
    ProjectError,
    benin_extent,
    configure_project,
    default_crs,
    geographic_crs,
    is_project_file,
    new_project,
    open_project,
    project_path,
    save_project,
    saved_view_extent,
)
from tests import data_factory as factory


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


# ----------------------------------------------------------------------
# Ouverture et enregistrement
# ----------------------------------------------------------------------
@pytest.fixture
def make_project(qgis_app):
    """Fabrique des projets détruits à la fin du test (avant la sortie de Python)."""
    created = []

    def make():
        project = QgsProject()
        configure_project(project)
        created.append(project)
        return project

    yield make
    for project in created:
        project.clear()
        sip.delete(project)


def project_with_data(make_project, folder):
    """Projet avec un shapefile du dossier ``folder/donnees``."""
    data_folder = os.path.join(folder, "donnees")
    os.makedirs(data_folder)
    project = make_project()
    for loaded in load_file(factory.make_shapefile(data_folder)):
        add_layer(project, loaded.layer)
    return project


def test_project_path_and_extensions():
    assert project_path("/tmp/carte") == "/tmp/carte.qgz"
    assert project_path("/tmp/carte.qgz") == "/tmp/carte.qgz"
    assert project_path("/tmp/carte.QGS") == "/tmp/carte.QGS"
    assert is_project_file("a.qgz") and is_project_file("b.qgs")
    assert not is_project_file("c.shp")


def test_save_and_open_roundtrip(make_project, tmp_path):
    project = project_with_data(make_project, str(tmp_path))
    project.setCrs(geographic_crs())
    view = QgsRectangle(1.5, 6.2, 2.8, 7.4)
    path = save_project(project, str(tmp_path / "zou"), view, geographic_crs())
    assert path == str(tmp_path / "zou.qgz")
    assert zipfile.is_zipfile(path)  # .qgz = projet compressé
    assert not project.isDirty()

    reopened = make_project()
    report = open_project(reopened, path)
    assert report.missing_layers == [] and report.emptied_layers == []
    assert [layer.name() for layer in reopened.mapLayers().values()] == ["villes"]
    assert reopened.crs().authid() == "EPSG:4326"
    assert not reopened.isDirty()
    extent = saved_view_extent(reopened, geographic_crs())
    assert extent.xMinimum() == pytest.approx(1.5) and extent.yMaximum() == pytest.approx(7.4)
    # La vue est reprojetée si la carte est dans un autre SCR.
    utm = saved_view_extent(reopened, default_crs())
    assert 300_000 < utm.center().x() < 500_000


def test_paths_are_relative_and_folder_can_move(make_project, tmp_path):
    original = tmp_path / "terrain"
    original.mkdir()
    project = project_with_data(make_project, str(original))
    path = save_project(project, str(original / "projet.qgz"))
    with zipfile.ZipFile(path) as archive:
        xml = archive.read([n for n in archive.namelist() if n.endswith(".qgs")][0]).decode()
    assert "./donnees/villes.shp" in xml
    assert str(original) not in xml

    # Copie du dossier complet ailleurs (clé USB, autre PC) : les couches restent valides.
    moved = tmp_path / "cle_usb"
    shutil.copytree(original, moved)
    shutil.rmtree(original)
    reopened = make_project()
    report = open_project(reopened, str(moved / "projet.qgz"))
    assert report.missing_layers == []
    layer = reopened.mapLayersByName("villes")[0]
    assert layer.isValid() and layer.featureCount() == len(factory.CITIES)


def test_missing_data_is_reported(make_project, tmp_path):
    project = project_with_data(make_project, str(tmp_path))
    path = save_project(project, str(tmp_path / "projet.qgz"))
    shutil.rmtree(tmp_path / "donnees")
    reopened = make_project()
    report = open_project(reopened, path)
    assert report.missing_layers == ["villes"]


def test_temporary_results_are_reported_empty(make_project, tmp_path):
    project = make_project()
    temporary = factory.memory_parcels(name="tampon")
    temporary.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
    add_layer(project, temporary)
    path = save_project(project, str(tmp_path / "projet.qgz"))
    reopened = make_project()
    report = open_project(reopened, path)
    assert report.emptied_layers == ["tampon"]
    assert reopened.mapLayersByName("tampon")[0].featureCount() == 0


def test_open_errors(make_project, tmp_path):
    project = make_project()
    with pytest.raises(ProjectError, match="introuvable"):
        open_project(project, str(tmp_path / "absent.qgz"))
    not_project = tmp_path / "notes.txt"
    not_project.write_text("x")
    with pytest.raises(ProjectError, match="n'est pas un projet"):
        open_project(project, str(not_project))
    broken = tmp_path / "abime.qgz"
    broken.write_bytes(b"pas un zip")
    with pytest.raises(ProjectError, match="Impossible d'ouvrir"):
        open_project(project, str(broken))
    # Après un échec, le projet reste utilisable, avec le SCR de Cafoui.
    assert project.crs().authid() == DEFAULT_CRS_AUTHID


def test_save_error(make_project, tmp_path):
    blocker = tmp_path / "fichier.txt"
    blocker.write_text("x")
    with pytest.raises(ProjectError, match="Impossible d'enregistrer"):
        save_project(make_project(), str(blocker / "projet.qgz"))
