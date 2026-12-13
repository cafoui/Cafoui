"""Tests de l'interface du module 4 : panneau Géotraitement, exécution, statistiques, export."""

import pytest
from qgis.core import QgsProject, QgsVectorLayer
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEventLoop, Qt, QTimer
from qgis.PyQt.QtWidgets import QApplication

from cafoui.core.geoprocessing import is_temporary_result
from cafoui.ui.main_window import MainWindow
from tests import data_factory as factory
from tests.data_factory import square


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    win.show()
    qgis_app.processEvents()
    yield win
    win.ask_lose_temporary = lambda layers: True
    sip.delete(win)
    qgis_app.processEvents()


@pytest.fixture
def parcels(window, qgis_app):
    layer = factory.memory_parcels()
    window.add_loaded_layers([_loaded(layer)])
    window.layers_panel.view.setCurrentLayer(layer)
    qgis_app.processEvents()
    return layer


def _loaded(layer):
    from cafoui.core.layers import LoadedLayer
    return LoadedLayer(layer)


def add(window, layer):
    window.add_loaded_layers([_loaded(layer)])
    return layer


def wait_for_runner(panel, timeout_ms=10000) -> None:
    """Attend la fin du traitement en arrière-plan (succès ou échec)."""
    if not panel.runner.is_running():
        return
    loop = QEventLoop()
    panel.runner.finished.connect(lambda _r: QTimer.singleShot(0, loop.quit))
    panel.runner.failed.connect(lambda _e: QTimer.singleShot(0, loop.quit))
    QTimer.singleShot(timeout_ms, loop.quit)
    loop.exec()


def messages(window) -> list:
    return [item.text() for item in window.message_bar.items()]


# ----------------------------------------------------------------------
# Ouverture des outils
# ----------------------------------------------------------------------
def test_ribbon_opens_tool_with_current_layer(window, parcels):
    labels = [a.text() for g in window.ribbon.tab("analysis").groups() for a in g.actions_list()]
    assert labels == ["Tampon", "Intersection", "Découpe", "Union", "Fusion", "Reprojection",
                      "Statistiques", "Résumer par commune", "Zones inondables",
                      "Boîte à outils"]
    window.tool_actions["buffer"].trigger()
    panel = window.geoprocessing_panel
    assert panel.isVisible()
    assert panel.title_label.text() == "Tampon"
    assert panel.form.input_layer() is parcels

    window.action_toolbox.trigger()
    assert panel.stack.currentIndex() == panel.LIST_PAGE
    assert panel.tools_list.count() == 8


def test_overlay_defaults_to_another_layer(window, parcels):
    zone = add(window, factory.memory_polygons([(square(435_500, 703_000, 3_000), ["A"])], name="zone"))
    window.layers_panel.view.setCurrentLayer(parcels)
    form = window.open_tool("clip")
    assert form.input_layer() is parcels
    assert form.widgets["overlay"].currentData() is zone


def test_clip_overlay_lists_only_polygons(window, parcels):
    add(window, factory.memory_points())
    form = window.open_tool("clip")
    overlay_names = [form.widgets["overlay"].itemText(i) for i in range(form.widgets["overlay"].count())]
    assert "villes" not in overlay_names
    input_names = [form.widgets["input"].itemText(i) for i in range(form.widgets["input"].count())]
    assert "villes" in input_names


def test_dissolve_fields_follow_input(window, parcels):
    points = add(window, factory.memory_points())
    form = window.open_tool("dissolve")
    fields_widget = form.widgets["fields"]
    form.widgets["input"].setCurrentIndex(form.widgets["input"].findData(parcels))
    assert [fields_widget.item(i).text() for i in range(fields_widget.count())] == ["nom", "code", "valeur"]
    form.widgets["input"].setCurrentIndex(form.widgets["input"].findData(points))
    assert [fields_widget.item(i).text() for i in range(fields_widget.count())] == ["nom", "rang"]


# ----------------------------------------------------------------------
# Exécution
# ----------------------------------------------------------------------
def test_run_buffer_in_background(window, parcels):
    panel = window.geoprocessing_panel
    form = window.open_tool("buffer")
    form.widgets["distance"].setValue(50)
    assert panel.run()
    assert panel.cancel_button.isVisible() or not panel.runner.is_running()
    wait_for_runner(panel)
    result = window.project.mapLayersByName("parcelles — tampon 50 m")
    assert len(result) == 1 and result[0].featureCount() == 4
    assert is_temporary_result(result[0])
    # Le résultat est placé en haut du panneau Contenu.
    assert window.project.layerTreeRoot().layerOrder()[0] is result[0]
    assert "✔" in panel.status_label.text()
    assert any("temporaire" in text for text in messages(window))
    assert panel.run_button.isEnabled()


def test_only_selected_checkbox(window, parcels):
    form = window.open_tool("buffer")
    assert not form.only_selected_check.isEnabled()
    parcels.selectByExpression('"code" <= 2')
    assert form.only_selected_check.isEnabled()
    assert form.only_selected_check.text() == "Seulement les entités sélectionnées (2)"
    form.only_selected_check.setChecked(True)
    window.geoprocessing_panel.run()
    wait_for_runner(window.geoprocessing_panel)
    assert window.project.mapLayersByName("parcelles — tampon 100 m")[0].featureCount() == 2


def test_invalid_parameters_are_shown(window, parcels):
    panel = window.geoprocessing_panel
    form = window.open_tool("buffer")
    form.widgets["distance"].setValue(0)
    assert not panel.run()
    assert "nulle" in panel.status_label.text()
    assert not panel.runner.is_running()


def test_invalid_geometry_offers_fix(window, qgis_app):
    broken = add(window, factory.memory_polygons([("POLYGON((0 0, 10 10, 10 0, 0 10, 0 0))", ["x"])],
                                                 name="cassée"))
    add(window, factory.memory_polygons([(square(-5, -5, 30), ["t"])], name="cadre"))
    window.layers_panel.view.setCurrentLayer(broken)
    panel = window.geoprocessing_panel
    form = window.open_tool("intersection")
    assert form.input_layer() is broken
    panel.run()
    wait_for_runner(panel)
    assert panel.fix_button.isVisible()
    assert "géométrie invalide" in panel.status_label.text()

    panel.fix_button.click()
    wait_for_runner(panel)
    assert not panel.fix_button.isVisible()
    assert window.project.mapLayersByName("cassée ∩ cadre")
    assert any("corrigées" in text for text in messages(window))


def test_cancel(window, parcels):
    panel = window.geoprocessing_panel
    window.open_tool("buffer")
    panel.run()
    panel.cancel_button.click()
    wait_for_runner(panel)
    QApplication.processEvents()
    assert not panel.runner.is_running()
    if not window.project.mapLayersByName("parcelles — tampon 100 m"):
        assert "annulé" in panel.status_label.text()


# ----------------------------------------------------------------------
# Statistiques
# ----------------------------------------------------------------------
def test_field_statistics_table_and_copy(window, parcels):
    panel = window.geoprocessing_panel
    form = window.open_tool("statistics")
    assert panel.run_button.text() == "Calculer"
    field_combo = form.widgets["field"]
    # Champs, puis mesures géométriques pour une couche de polygones.
    items = [field_combo.itemText(i) for i in range(field_combo.count())]
    assert items[:3] == ["nom", "code", "valeur"] and "Superficie (ha)" in items
    field_combo.setCurrentIndex(field_combo.findData("valeur"))
    assert panel.run()
    table = panel.stats_table
    rows = {table.item(r, 0).text(): table.item(r, 1).text() for r in range(table.rowCount())}
    assert rows["Somme"] == "15" and rows["Moyenne"] == "3,75"
    panel.copy_button.click()
    assert QApplication.clipboard().text().splitlines()[0] == "Statistique\tValeur"
    assert "Moyenne\t3,75" in QApplication.clipboard().text()


def test_statistics_by_category(window, qgis_app):
    communes = add(window, factory.memory_polygons(
        [(square(435_000, 704_000, 100), ["Abomey"]), (square(435_200, 704_000, 100), ["Abomey"]),
         (square(435_400, 704_000, 100), ["Bohicon"])], name="parcelles_communes",
        fields=(("commune", "text"),)))
    window.layers_panel.view.setCurrentLayer(communes)
    panel = window.geoprocessing_panel
    form = window.open_tool("statistics")
    form.widgets["field"].setCurrentIndex(form.widgets["field"].findData("$area / 10000"))
    form.widgets["category"].setCurrentIndex(form.widgets["category"].findData("commune"))
    assert panel.run()
    table = panel.stats_table
    assert table.horizontalHeaderItem(0).text() == "commune"
    assert [table.item(r, 0).text() for r in range(table.rowCount())] == ["Abomey", "Bohicon"]
    assert table.item(0, 1).text() == "2"  # effectif


# ----------------------------------------------------------------------
# Export et résultats temporaires
# ----------------------------------------------------------------------
def test_export_temporary_result_makes_it_permanent(window, parcels, tmp_path, monkeypatch):
    window.open_tool("buffer")
    window.geoprocessing_panel.run()
    wait_for_runner(window.geoprocessing_panel)
    result = window.project.mapLayersByName("parcelles — tampon 100 m")[0]
    path = str(tmp_path / "tampon.gpkg")
    monkeypatch.setattr(window, "ask_export_path", lambda layer: path)
    assert window.export_layer_interactive(result)
    assert not is_temporary_result(result)
    assert result.providerType() == "ogr" and result.isValid()
    assert result.featureCount() == 4
    assert QgsVectorLayer(path, "relue", "ogr").featureCount() == 4
    assert window.temporary_results() == []


def test_export_selection_only(window, parcels, tmp_path, monkeypatch):
    parcels.selectByExpression('"code" = 1')
    path = str(tmp_path / "une.shp")
    monkeypatch.setattr(window, "ask_export_path", lambda layer: path)
    monkeypatch.setattr(window, "ask_export_selected", lambda layer: True)
    assert window.export_layer_interactive(parcels)
    assert QgsVectorLayer(path, "relue", "ogr").featureCount() == 1


@pytest.mark.parametrize("accept", [False, True])
def test_new_project_warns_about_temporary_results(window, parcels, monkeypatch, accept):
    window.open_tool("buffer")
    window.geoprocessing_panel.run()
    wait_for_runner(window.geoprocessing_panel)
    asked = []
    monkeypatch.setattr(window, "ask_lose_temporary",
                        lambda layers: asked.append([l.name() for l in layers]) or accept)
    assert window.new_project() is accept
    assert asked == [["parcelles — tampon 100 m"]]
    assert (window.project.count() == 0) is accept
