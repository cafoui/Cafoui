"""Tests de l'interface du module 7c : dialogue « Zones inondables »."""

import pytest
from qgis.core import QgsProject, QgsRasterLayer
from qgis.PyQt import sip

from cafoui.core.flood import is_flood_layer
from cafoui.core.geoprocessing import is_temporary_result
from cafoui.core.layers import add_layer
from cafoui.ui.main_window import MainWindow
from tests.test_flood import vector, write_dem


@pytest.fixture
def window(qgis_app, tmp_path):
    win = MainWindow(QgsProject())
    add_layer(win.project, QgsRasterLayer(write_dem(str(tmp_path / "mnt.tif")), "mnt"))
    add_layer(win.project, vector("LineString", ["LINESTRING(431005 710000, 431005 708000)"],
                                  "riviere"))
    add_layer(win.project, vector("Point", ["POINT(431010 709000)", "POINT(431800 709000)"],
                                  "ecoles"))
    win.show()
    qgis_app.processEvents()
    yield win
    win.ask_lose_temporary = lambda layers: True
    win.close_flood_dialog()
    sip.delete(win)
    qgis_app.processEvents()


def compute(window, qgis_app, dialog):
    assert dialog.run_zones()
    dialog.wait()
    qgis_app.processEvents()      # « finished » est livré par la boucle d'événements
    assert not dialog.is_running()


def test_ribbon_action_opens_dialog(window):
    window.action_flood.trigger()
    dialog = window.flood_dialog
    assert dialog.isVisible()
    assert dialog.dem_combo.currentText() == "mnt"
    assert dialog.water_combo.currentText() == "riviere"
    assert {dialog.elements_combo.itemText(i) for i in range(dialog.elements_combo.count())} \
        == {"riviere", "ecoles"}
    assert dialog.flood_combo.count() == 0
    assert [spin.value() for spin in dialog.threshold_spins] == [1, 3, 5]
    assert dialog.output_edit.text().endswith("zones_inondables.tif")


def test_compute_then_exposure(window, qgis_app, tmp_path):
    dialog = window.open_flood_dialog()
    dialog.output_edit.setText(str(tmp_path / "zones.tif"))
    compute(window, qgis_app, dialog)
    assert "Zones inondables enregistrées" in dialog.status_label.text()
    layers = [l for l in window.project.mapLayers().values() if is_flood_layer(l)]
    assert len(layers) == 1 and layers[0].name() == "Zones inondables — mnt"
    assert dialog.flood_combo.currentData() is layers[0]
    assert dialog.table.rowCount() == 5
    assert dialog.table_text().splitlines()[1].startswith("Très élevé\t36")

    # Un 2e calcul sur le même fichier remplace la couche au lieu de la doubler.
    compute(window, qgis_app, dialog)
    assert len([l for l in window.project.mapLayers().values() if is_flood_layer(l)]) == 1

    dialog.elements_combo.setCurrentIndex(dialog.elements_combo.findText("ecoles"))
    assert dialog.run_exposure()
    exposed = window.project.mapLayersByName("ecoles — exposition aux inondations")
    assert exposed and is_temporary_result(exposed[0])
    assert [f["risque"] for f in exposed[0].getFeatures()] == ["Très élevé", "Faible"]


def test_errors_are_shown(window, qgis_app):
    dialog = window.open_flood_dialog()
    dialog.threshold_spins[0].setValue(4)
    assert not dialog.run_zones()
    assert "croissants" in dialog.status_label.text()
    assert not dialog.run_exposure()
    assert "zones inondables" in dialog.status_label.text()
