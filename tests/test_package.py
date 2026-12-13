"""Tests du paquet de projet (module 18b)."""

import os
import zipfile

import pytest
from qgis.core import QgsProject, QgsRasterLayer, QgsVectorLayer
from qgis.PyQt import sip

from cafoui.core.benin import load_boundaries
from cafoui.core.csv_xy import guess_params, load_csv_xy
from cafoui.core.geoprocessing import TEMPORARY_RESULT_PROPERTY
from cafoui.core.package import (
    PackageError,
    companion_files,
    format_size,
    package_project,
    safe_name,
)
from cafoui.core.project import configure_project
from cafoui.core.web_services import OPENSTREETMAP, xyz_layer
from tests import data_factory as factory


@pytest.fixture
def project(qgis_app, tmp_path):
    source = tmp_path / "source"
    (source / "sous").mkdir(parents=True)
    project = QgsProject()
    configure_project(project)
    shapefile = factory.make_shapefile(str(source))
    # Deux fichiers différents de même nom : le second ne doit pas écraser le premier.
    other = factory.make_shapefile(str(source / "sous"))
    gpkg = factory.make_geopackage(str(source))
    tif = factory.make_geotiff(str(source))
    # Nom avec espace et accent : la source d'un CSV XY est une URL encodée.
    csv = factory.make_csv(str(source), "relevés terrain.csv",
                           "nom;x;y\nForage 1;431100;705000\nForage 2;431400;705000\n")
    layers = [
        QgsVectorLayer(shapefile, "villes", "ogr"),
        QgsVectorLayer(other, "villes (copie)", "ogr"),
        QgsVectorLayer(f"{gpkg}|layername=villes", "villes gpkg", "ogr"),
        QgsVectorLayer(f"{gpkg}|layername=villes_bis", "villes bis", "ogr"),
        QgsRasterLayer(tif, "altitude"),
        load_csv_xy(guess_params(csv), "relevés").layer,
        load_boundaries("communes"),
        xyz_layer(OPENSTREETMAP).layer,
    ]
    parcels = factory.memory_parcels()
    parcels.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
    layers.append(parcels)
    project.addMapLayers(layers)
    project.setDirty(True)
    yield project
    project.clear()
    sip.delete(project)


def test_small_helpers(tmp_path):
    assert format_size(850) == "850 o"
    assert format_size(12_700) == "12,4 Ko"
    assert format_size(3_250_000) == "3,1 Mo"
    assert safe_name('Abomey: plan "2026"') == "Abomey_ plan _2026_"
    assert safe_name("  ") == "projet"
    for name in ("a.shp", "a.shx", "a.dbf", "a.prj", "ab.shp", "a.tif.aux.xml", "b.shp"):
        (tmp_path / name).write_text("x")
    assert [os.path.basename(p) for p in companion_files(str(tmp_path / "a.shp"))] == \
        ["a.dbf", "a.prj", "a.shp", "a.shx"]
    (tmp_path / "ortho.tif").write_text("x")
    (tmp_path / "ortho.tif.aux.xml").write_text("x")
    (tmp_path / "ortho.tfw").write_text("x")
    assert [os.path.basename(p) for p in companion_files(str(tmp_path / "ortho.tif"))] == \
        ["ortho.tfw", "ortho.tif", "ortho.tif.aux.xml"]


def test_package_copies_everything(project, tmp_path):
    report = package_project(project, str(tmp_path / "sortie"), "Mon projet", make_zip=True)
    folder = tmp_path / "sortie" / "Mon projet"
    assert report.folder == str(folder)
    assert os.path.isfile(folder / "Mon projet.qgz")
    data = sorted(os.listdir(folder / "donnees"))
    assert {"villes.shp", "villes.dbf", "villes_2.shp", "villes_2.dbf", "benin.gpkg",
            "altitude.tif", "relevés terrain.csv", "couches_temporaires.gpkg"} <= set(data)
    assert report.saved_layers == ["parcelles"]
    assert report.online_layers == ["OpenStreetMap"]
    assert not report.missing_layers
    assert report.size_bytes > 0 and "fichier(s) de données" in report.lines()[0]
    # Le projet ouvert n'a pas changé.
    assert project.fileName() == "" and project.isDirty()
    assert project.mapLayersByName("parcelles")[0].providerType() == "memory"

    # Zip : tout le dossier, sous « Mon projet/ ».
    with zipfile.ZipFile(report.zip_path) as archive:
        names = archive.namelist()
    assert "Mon projet/Mon projet.qgz" in names
    assert "Mon projet/donnees/altitude.tif" in names

    # Déplacer le paquet ailleurs, puis l'ouvrir : toutes les couches fichier sont valides.
    moved = tmp_path / "ailleurs"
    os.rename(folder, moved)
    copy = QgsProject()
    assert copy.read(str(moved / "Mon projet.qgz"))
    by_name = {layer.name(): layer for layer in copy.mapLayers().values()}
    assert by_name["relevés"].featureCount() == 2
    for name in ("villes", "villes (copie)", "villes gpkg", "villes bis", "altitude", "relevés",
                 "Communes du Bénin", "parcelles"):
        layer = by_name[name]
        assert layer.isValid(), name
        assert os.path.normcase(str(moved)) in os.path.normcase(layer.source()), name
    assert by_name["villes bis"].featureCount() == by_name["villes gpkg"].featureCount()
    assert by_name["parcelles"].featureCount() == 4
    assert not by_name["parcelles"].customProperty(TEMPORARY_RESULT_PROPERTY)
    copy.clear()
    sip.delete(copy)


def test_package_refuses_non_empty_folder(project, tmp_path):
    (tmp_path / "p").mkdir()
    (tmp_path / "p" / "x.txt").write_text("x")
    with pytest.raises(PackageError, match="existe déjà"):
        package_project(project, str(tmp_path), "p")


def test_package_dialog(qgis_app, tmp_path):
    from cafoui.ui.main_window import MainWindow

    window = MainWindow(QgsProject())
    window.show()
    window.add_files([factory.make_shapefile(str(tmp_path))])
    dialog = window.open_package_dialog()
    assert dialog.name_edit.text() == "projet_cafoui"
    dialog.folder_edit.setText(str(tmp_path / "absent"))
    assert dialog.run() is None and "dossier existant" in dialog.report_label.text()
    (tmp_path / "sortie").mkdir()
    dialog.folder_edit.setText(str(tmp_path / "sortie"))
    dialog.name_edit.setText("Terrain Abomey")
    dialog.zip_check.setChecked(True)
    report = dialog.run()
    assert report is not None and not dialog.create_button.isEnabled()
    assert os.path.isfile(tmp_path / "sortie" / "Terrain Abomey" / "Terrain Abomey.qgz")
    assert os.path.isfile(tmp_path / "sortie" / "Terrain Abomey.zip")
    assert "Paquet créé" in dialog.report_label.text()
    assert any("Paquet créé" in item.text() for item in window.message_bar.items())
    dialog.close()
    window.close()
    sip.delete(window)
    qgis_app.processEvents()
