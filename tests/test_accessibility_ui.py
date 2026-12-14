"""Tests de l'interface du module 22 : dialogue « Accessibilité » (itinéraire,
zones desservies, service le plus proche)."""

import pytest
from qgis.core import QgsPointXY, QgsProject
from qgis.PyQt import sip

from cafoui.core.layers import add_layer
from cafoui.core.network import NETWORK_PROPERTY, NetworkError
from cafoui.ui.accessibility_dialog import parse_thresholds
from cafoui.ui.main_window import MainWindow
from tests.test_network import km, points_layer, roads_layer, utm


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    add_layer(win.project, roads_layer())
    add_layer(win.project, points_layer([km(0, 0), km(5, 5)], ["Nord", "Sud"], "services"))
    add_layer(win.project, points_layer([km(1, 0), km(4, 5), km(2, 2)], ["A", "B", "C"],
                                        "villages"))
    win.show()
    qgis_app.processEvents()
    yield win
    win.ask_lose_temporary = lambda layers: True
    win.close_accessibility_dialog()
    sip.delete(win)
    qgis_app.processEvents()


def network_layers(window, kind=None):
    return [layer for layer in window.project.mapLayers().values()
            if layer.customProperty(NETWORK_PROPERTY, "") and
            (kind is None or layer.customProperty(NETWORK_PROPERTY) == kind)]


def test_parse_thresholds():
    assert parse_thresholds("1; 2,5 ; 5", "distance") == [1000, 2500, 5000]
    assert parse_thresholds("30 10 20", "time") == [10, 20, 30]
    with pytest.raises(NetworkError):
        parse_thresholds("", "distance")
    with pytest.raises(NetworkError):
        parse_thresholds("un ; deux", "time")


def test_ribbon_action_opens_dialog(window):
    window.action_accessibility.trigger()
    dialog = window.accessibility_dialog
    assert dialog.isVisible() and dialog.task() == "route"
    assert dialog.roads_combo.currentText() == "routes"
    assert dialog.speed_combo.currentData() == "highway"      # champ deviné
    # Lieux : la couche la plus fournie ; services : la moins fournie.
    assert dialog.places_combo.currentText() == "villages"
    assert dialog.nearest_services_combo.currentText() == "services"
    assert dialog.services_combo.currentText() == "services"
    dialog.places_combo.setCurrentIndex(dialog.places_combo.findText("services"))
    dialog.nearest_services_combo.setCurrentIndex(
        dialog.nearest_services_combo.findText("villages"))
    dialog.refresh_layers()
    assert dialog.places_combo.currentText() == "services"   # le choix est gardé
    assert window.open_accessibility_dialog("nearest") is dialog
    assert dialog.task() == "nearest"


def test_route_from_clicks(window, qgis_app):
    dialog = window.open_accessibility_dialog("route")
    assert not dialog.run()
    assert "Cliquez d'abord" in dialog.status_label.text()
    dialog.pick_buttons["start"].click()
    assert window.canvas.mapTool() is window.tool_route_point
    crs = window.canvas.mapSettings().destinationCrs()
    window._on_route_point_clicked(QgsPointXY(*km(0, 0)))
    assert dialog.picking() == "end"                       # enchaîne sur l'arrivée
    window._on_route_point_clicked(QgsPointXY(*km(3, 2)))
    assert dialog.picking() == ""
    assert len(window.route_markers) == 2
    assert crs.isValid()
    assert dialog.run(), dialog.status_label.text()
    assert "5" in dialog.status_label.text()               # 5 km par la grille
    assert len(network_layers(window, "path")) == 1


def test_route_in_minutes(window):
    dialog = window.open_accessibility_dialog("route")
    dialog.mode_combo.setCurrentIndex(dialog.mode_combo.findData("time"))
    dialog.set_point(QgsPointXY(*km(0, 0)), utm(), "start")
    dialog.set_point(QgsPointXY(*km(5, 0)), utm(), "end")
    assert dialog.run(), dialog.status_label.text()
    assert "min" in dialog.status_label.text()


def test_service_areas(window):
    dialog = window.open_accessibility_dialog("areas")
    dialog.services_combo.setCurrentIndex(dialog.services_combo.findText("services"))
    dialog.thresholds_edit.setText("1; 2")
    assert dialog.run(), dialog.status_label.text()
    kinds = {layer.customProperty(NETWORK_PROPERTY) for layer in network_layers(window)}
    assert len(kinds) == 2
    dialog.thresholds_edit.setText("")
    assert not dialog.run()
    assert dialog.status_label.text().startswith("✖")


def test_nearest_service_with_table(window):
    dialog = window.open_accessibility_dialog("nearest")
    dialog.places_combo.setCurrentIndex(dialog.places_combo.findText("villages"))
    dialog.nearest_services_combo.setCurrentIndex(
        dialog.nearest_services_combo.findText("services"))
    assert dialog.name_combo.currentData() == "nom"
    dialog.isolated_check.setChecked(True)
    dialog.isolated_spin.setValue(2.5)
    assert dialog.run(), dialog.status_label.text()
    assert not dialog.table.isHidden()
    assert dialog.table.rowCount() == 2
    assert dialog.table.horizontalHeaderItem(2).text() == "Distance moyenne (km)"
    result = network_layers(window, "nearest")[0]
    assert result.featureCount() == 3
    services = {feature["service"] for feature in result.getFeatures()}
    assert services == {"Nord", "Sud"}


def test_tool_change_releases_pick_buttons(window):
    dialog = window.open_accessibility_dialog("route")
    dialog.pick_buttons["start"].click()
    assert dialog.picking() == "start"
    window.canvas.setMapTool(window.tool_pan)
    assert dialog.picking() == ""
    dialog.pick_buttons["start"].click()
    dialog.tabs.setCurrentIndex(1)                         # changer d'onglet arrête le clic
    assert window.canvas.mapTool() is not window.tool_route_point


def test_close_removes_markers(window):
    dialog = window.open_accessibility_dialog("route")
    dialog.set_point(QgsPointXY(*km(0, 0)), utm(), "start")
    assert len(window.route_markers) == 1
    window.close_accessibility_dialog()
    assert window.route_markers == []
    assert window.accessibility_dialog is None
