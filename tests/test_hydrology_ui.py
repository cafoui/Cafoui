"""Tests de l'interface du module 21 : dialogue « Hydrologie », exposition des
versants (dialogue Relief) et méthode « écoulement » (dialogue Inondation)."""

import pytest
from qgis.core import QgsPointXY, QgsProject, QgsRasterLayer
from qgis.PyQt import sip

from cafoui.core.hydrology import HYDRO_PROPERTY
from cafoui.core.layers import add_layer
from cafoui.ui.main_window import MainWindow
from tests.test_flood import vector, write_dem
from tests.test_hydrology import points_layer


@pytest.fixture
def window(qgis_app, tmp_path):
    win = MainWindow(QgsProject())
    add_layer(win.project, QgsRasterLayer(write_dem(str(tmp_path / "mnt.tif")), "mnt"))
    add_layer(win.project, points_layer(["POINT(431005 709000)"], ["Pont"]))
    win.show()
    qgis_app.processEvents()
    yield win
    win.ask_lose_temporary = lambda layers: True
    win.close_hydrology_dialog()
    win.close_flood_dialog()
    sip.delete(win)
    qgis_app.processEvents()


def compute(qgis_app, dialog) -> None:
    assert dialog.run(), dialog.status_label.text()
    dialog.wait()
    qgis_app.processEvents()      # « finished » est livré par la boucle d'événements
    assert not dialog.is_running()


def hydro_layers(window, kind=None):
    return [layer for layer in window.project.mapLayers().values()
            if layer.customProperty(HYDRO_PROPERTY, "") and
            (kind is None or layer.customProperty(HYDRO_PROPERTY) == kind)]


def test_ribbon_actions(window):
    window.action_streams.trigger()
    dialog = window.hydrology_dialog
    assert dialog.isVisible() and dialog.task() == "streams"
    assert dialog.dem_combo.currentText() == "mnt"
    assert dialog.output_edit.text().endswith("cours_eau.gpkg")
    window.action_watershed.trigger()
    assert window.hydrology_dialog is dialog and dialog.task() == "basins"
    assert dialog.output_edit.text().endswith("bassins_versants.gpkg")
    assert dialog.points_combo.currentText() == "exutoires"
    assert [dialog.name_combo.itemData(i) for i in range(dialog.name_combo.count())] \
        == ["", "nom"]
    window.action_aspect.trigger()
    assert window.relief_dialog.kind() == "aspect"
    assert window.relief_dialog.output_edit.text().endswith("exposition.tif")


def test_streams_with_rasters(window, qgis_app, tmp_path):
    dialog = window.open_hydrology_dialog("streams")
    dialog.output_edit.setText(str(tmp_path / "reseau.gpkg"))
    dialog.threshold_spin.setValue(0.5)
    dialog.accumulation_check.setChecked(True)
    dialog.direction_check.setChecked(True)
    compute(qgis_app, dialog)
    assert "tronçons" in dialog.status_label.text()
    assert {layer.customProperty(HYDRO_PROPERTY) for layer in hydro_layers(window)} \
        == {"streams", "accumulation", "direction"}
    assert (tmp_path / "reseau_surface_drainee.tif").exists()
    # Un 2e calcul remplace les couches au lieu de les doubler.
    compute(qgis_app, dialog)
    assert len(hydro_layers(window)) == 3


def test_basins_from_clicks(window, qgis_app, tmp_path):
    dialog = window.open_hydrology_dialog("basins")
    dialog.output_edit.setText(str(tmp_path / "bassins.gpkg"))
    assert not dialog.run()
    assert "Cliquez d'abord" in dialog.status_label.text()

    dialog.pick_button.setChecked(True)
    assert window.canvas.mapTool() is window.tool_outlet
    window._on_outlet_clicked(QgsPointXY(431_020, 709_000))
    window._on_outlet_clicked(QgsPointXY(431_005, 708_500))
    assert dialog.clicked_label.text() == "2 point(s)"
    assert len(window.outlet_markers) == 2
    compute(qgis_app, dialog)
    assert window.canvas.mapTool() is not window.tool_outlet   # le calcul relâche l'outil
    basins = hydro_layers(window, "basins")
    assert len(basins) == 1 and basins[0].featureCount() == 2
    assert {f["nom"] for f in basins[0].getFeatures()} == {"Bassin 1", "Bassin 2"}

    dialog.clear_outlets()
    assert window.outlet_markers == [] and dialog.clicked_label.text() == "Aucun point"


def test_other_tool_releases_the_pick_button(window):
    dialog = window.open_hydrology_dialog("basins")
    dialog.pick_button.setChecked(True)
    window.canvas.setMapTool(window.tool_pan)
    assert not dialog.pick_button.isChecked()


def test_basins_from_layer_and_auto(window, qgis_app, tmp_path):
    dialog = window.open_hydrology_dialog("basins")
    dialog.output_edit.setText(str(tmp_path / "b1.gpkg"))
    dialog.set_source("layer")
    assert dialog.points_combo.isEnabled() and not dialog.pick_button.isEnabled()
    dialog.name_combo.setCurrentIndex(dialog.name_combo.findData("nom"))
    compute(qgis_app, dialog)
    names = [f["nom"] for f in hydro_layers(window, "basins")[0].getFeatures()]
    assert names == ["Pont"]

    dialog.output_edit.setText(str(tmp_path / "b2.gpkg"))
    dialog.set_source("auto")
    assert not dialog.snap_spin.isEnabled()
    compute(qgis_app, dialog)
    assert len(hydro_layers(window, "basins")) == 2


def test_errors_are_shown(window, qgis_app, tmp_path):
    dialog = window.open_hydrology_dialog("streams")
    dialog.output_edit.setText(str(tmp_path / "r.gpkg"))
    dialog.threshold_spin.setValue(9000)
    compute(qgis_app, dialog)
    assert "baissez le seuil" in dialog.status_label.text().lower()
    assert hydro_layers(window) == []
    window.project.removeAllMapLayers()
    dialog.refresh_layers()
    assert not dialog.run()
    assert "Ajoutez d'abord un MNT" in dialog.status_label.text()


def test_aspect_from_relief_dialog(window, tmp_path):
    dialog = window.open_relief_dialog("aspect")
    dialog.output_edit.setText(str(tmp_path / "expo.tif"))
    assert dialog.run()
    layers = window.project.mapLayersByName("Exposition des versants")
    assert len(layers) == 1


def test_flood_dialog_flow_method(window, qgis_app, tmp_path):
    add_layer(window.project, vector("LineString",
                                     ["LINESTRING(431005 710000, 431005 708000)"], "riviere"))
    dialog = window.open_flood_dialog()
    assert dialog.method_combo.currentData() == "distance"
    dialog.method_combo.setCurrentIndex(dialog.method_combo.findData("flow"))
    assert dialog.settings().method == "flow"
    dialog.output_edit.setText(str(tmp_path / "zones.tif"))
    assert dialog.run_zones()
    dialog.wait()
    qgis_app.processEvents()
    assert "Zones inondables enregistrées" in dialog.status_label.text()
