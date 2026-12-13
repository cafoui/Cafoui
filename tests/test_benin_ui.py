"""Tests de l'interface du module 7a : limites du Bénin, recherche de commune, résumé."""

import pytest
from qgis.core import QgsProject
from qgis.PyQt import sip

from cafoui.core.benin import COMMUNES_LAYER, DEPARTMENTS_LAYER, commune_geometry
from cafoui.core.layers import LoadedLayer
from cafoui.ui.commune_dialog import CommuneDialog
from cafoui.ui.main_window import MainWindow
from tests import data_factory as factory
from tests.test_geoprocessing_ui import wait_for_runner


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    win.show()
    qgis_app.processEvents()
    yield win
    win.ask_lose_temporary = lambda layers: True
    sip.delete(win)
    qgis_app.processEvents()


def test_ribbon_actions(window):
    labels = [a.text() for a in window.ribbon.tab("insert").groups()[1].actions_list()]
    assert labels == ["Communes", "Départements"]
    assert window.action_go_to_commune.shortcut().toString() == "Ctrl+G"


def test_add_boundaries_once(window):
    window.action_add_departments.trigger()
    communes = window.add_benin_boundaries(COMMUNES_LAYER)
    assert [layer.name() for layer in window.project.mapLayers().values()].count(
        "Communes du Bénin") == 1
    # Une seconde fois : la couche existante est reprise, pas dupliquée.
    assert window.add_benin_boundaries(COMMUNES_LAYER) is communes
    assert len(window.project.mapLayers()) == 2
    assert window.current_layer() is communes
    # La carte était vide : elle est centrée sur le Bénin.
    assert window.canvas.extent().contains(
        commune_geometry("Malanville", window.canvas.mapSettings().destinationCrs())
        .boundingBox().center())
    assert window.add_benin_boundaries(DEPARTMENTS_LAYER) is not None


def test_go_to_commune(window, monkeypatch):
    assert window.go_to_commune("Djougou")
    crs = window.canvas.mapSettings().destinationCrs()
    djougou = commune_geometry("Djougou", crs).boundingBox()
    extent = window.canvas.extent()
    assert extent.contains(djougou)
    assert extent.width() < djougou.width() * 2 and extent.height() < djougou.height() * 2
    assert not window.go_to_commune("Paris")
    assert "Commune inconnue" in window.message_bar.items()[-1].text()
    monkeypatch.setattr(window, "ask_commune", lambda: "")
    assert not window.go_to_commune()


def test_commune_dialog(window):
    dialog = CommuneDialog(window)
    assert dialog.results.count() == 77
    dialog.search_edit.setText("seme")
    assert dialog.results.count() == 1
    assert dialog.results.item(0).text() == "Sèmè-Podji  (Ouémé)"
    dialog.search_edit.setText("zzz")
    assert dialog.results.count() == 0
    dialog.accept()                       # rien à choisir : le dialogue reste ouvert
    assert dialog.selected == ""
    dialog.search_edit.setText("abomey")
    dialog.accept()
    assert dialog.selected == "Abomey"
    dialog.deleteLater()


def test_summary_tool_in_panel(window, qgis_app):
    points = factory.memory_points()
    window.add_loaded_layers([LoadedLayer(points)])
    window.layers_panel.view.setCurrentLayer(points)
    window.tool_actions["by_commune"].trigger()
    panel = window.geoprocessing_panel
    form = panel.form
    # Seuls les champs numériques sont proposés, plus « (aucun) ».
    field_combo = form.widgets["field"]
    assert [field_combo.itemText(i) for i in range(field_combo.count())] == ["(aucun)", "rang"]
    form.set_values({"field": "rang"})
    assert panel.run()
    wait_for_runner(panel)
    result = window.project.mapLayersByName("villes — résumé par commune")
    assert len(result) == 1 and result[0].featureCount() == 77
    assert panel.stats_table.isVisibleTo(panel)
    assert panel.stats_table.horizontalHeaderItem(3).text() == "Somme de rang"
    assert panel.stats_table.item(0, 2).text() == "1"
