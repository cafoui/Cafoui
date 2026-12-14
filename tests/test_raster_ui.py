"""Tests du dialogue « Rasters » (module 20) dans la fenêtre principale."""

import numpy
import pytest
from qgis.core import QgsProject, QgsRasterLayer
from qgis.PyQt import sip

from cafoui.core.geoprocessing import TEMPORARY_RESULT_PROPERTY
from cafoui.core.layers import LoadedLayer
from cafoui.core.raster import Rule
from tests.test_raster import SIZE, X0, Y0, square, write_tif


@pytest.fixture
def window(qgis_app, tmp_path):
    from cafoui.ui.main_window import MainWindow

    win = MainWindow(QgsProject())
    win.show()
    red = numpy.full((SIZE, SIZE), 50.0)
    nir = numpy.full((SIZE, SIZE), 200.0)
    red[:, :10] = 100
    nir[:, :10] = 100
    rows = numpy.repeat(numpy.arange(SIZE, dtype=float)[:, None], SIZE, axis=1)
    win.project.addMapLayer(QgsRasterLayer(write_tif(tmp_path / "img.tif",
                                                     [red, red, red, nir]), "image"))
    win.project.addMapLayer(QgsRasterLayer(write_tif(tmp_path / "mnt.tif", [rows]), "mnt"))
    win.add_loaded_layers([LoadedLayer(square(0, 0, 0, features=[
        ("A", X0, Y0, 50), ("B", X0 + 100, Y0 - 100, 50)]))])
    qgis_app.processEvents()
    yield win
    win.ask_lose_temporary = lambda layers: True
    for dialog in (getattr(win, "raster_dialog", None),):
        if dialog is not None and not sip.isdeleted(dialog):
            dialog.close()
    sip.delete(win)
    qgis_app.processEvents()


def open_tool(win, tool, tmp_path=None, name="resultat.tif"):
    dialog = win.open_raster_dialog(tool)
    if tmp_path is not None:
        dialog.output_edit.setText(str(tmp_path / name))
    return dialog


def test_imagery_tab(window):
    texts = [action.text() for action in window.raster_actions.values()]
    assert texts == ["Statistiques zonales", "Calculatrice raster", "NDVI", "Reclassifier",
                     "Découper un raster"]
    window.raster_actions["ndvi"].trigger()
    assert window.raster_dialog.tool() == "ndvi"
    assert window.raster_dialog.tabs.tabText(2) == "NDVI"


def test_zonal_statistics_dialog(window):
    dialog = open_tool(window, "zonal")
    assert not dialog.output_edit.isVisible()           # résultat en mémoire, pas de fichier
    dialog.zonal_raster_combo.set_layer(window.project.mapLayersByName("mnt")[0])
    dialog.stat_checks["sum"].setChecked(True)
    dialog.prefix_edit.setText("alt_")
    assert dialog.run()
    (result,) = [layer for layer in window.project.mapLayers().values()
                 if layer.name() == "zones — statistiques de mnt"]
    assert result.customProperty(TEMPORARY_RESULT_PROPERTY)
    assert "alt_moyenne" in result.fields().names() and "alt_somme" in result.fields().names()
    values = {f["nom"]: f["alt_moyenne"] for f in result.getFeatures()}
    assert values == {"A": 2, "B": 12}
    window.project.removeMapLayer(result.id())


def test_calculator_dialog(window, tmp_path):
    dialog = open_tool(window, "calculator", tmp_path, "calcul.tif")
    assert dialog.bands_list.count() == 5                 # 4 bandes de l'image + le MNT
    dialog.expression_edit.setPlainText("")
    dialog.insert_text('"image@4"')
    dialog.insert_text(" * 2")
    assert dialog.expression_label.text() == "✔ Expression correcte"
    dialog.expression_edit.setPlainText('"inconnu@1" + 1')
    assert dialog.expression_label.text().startswith("✖")
    assert not dialog.run()
    assert "inconnu" in dialog.status_label.text()
    dialog.expression_edit.setPlainText('"image@4" ET "mnt@1" > 10')
    assert dialog.run()
    assert window.project.mapLayersByName("Calcul raster")
    assert (tmp_path / "calcul.tif").is_file()


def test_ndvi_dialog(window, tmp_path):
    dialog = open_tool(window, "ndvi", tmp_path, "ndvi.tif")
    dialog.red_combo.set_layer(window.project.mapLayersByName("image")[0])
    dialog.sensor_combo.setCurrentIndex(dialog.sensor_combo.findData("rgbnir"))
    assert (dialog.red_band_combo.band(), dialog.nir_band_combo.band()) == (1, 4)
    assert dialog.nir_combo.layer().name() == "image"
    assert dialog.run()
    (layer,) = window.project.mapLayersByName("NDVI")
    stats = layer.dataProvider().bandStatistics(1)
    assert stats.minimumValue == pytest.approx(0) and stats.maximumValue == pytest.approx(0.6)


def test_reclassify_dialog(window, tmp_path):
    dialog = open_tool(window, "reclassify", tmp_path, "classes.tif")
    dialog.reclass_raster_combo.set_layer(window.project.mapLayersByName("mnt")[0])
    assert dialog.fill_equal_classes()
    assert dialog.rules_table.rowCount() == 5
    assert dialog.rules()[1] == Rule(3.8, 7.6, 2.0, "")
    dialog.set_rules([Rule(None, 10, 1, "Bas"), Rule(10, None, 2, "Haut")])
    dialog.rules_table.item(0, 1).setText("10,0")          # virgule française acceptée
    assert dialog.rules()[0].maximum == 10
    dialog.rules_table.item(1, 2).setText("abc")
    assert not dialog.run()
    assert "Ligne 2" in dialog.status_label.text()
    dialog.rules_table.item(1, 2).setText("2")
    dialog.add_rule()
    dialog.remove_rule()
    assert dialog.rules_table.rowCount() == 2
    assert dialog.run()
    (layer,) = window.project.mapLayersByName("mnt (reclassé)")
    assert [c.label for c in layer.renderer().classes()] == ["1 — Bas", "2 — Haut"]


def test_clip_dialog(window, tmp_path):
    dialog = open_tool(window, "clip", tmp_path, "decoupe.tif")
    dialog.clip_raster_combo.set_layer(window.project.mapLayersByName("mnt")[0])
    assert dialog.mask_combo.layer().name() == "zones"
    assert not dialog.commune_combo.isEnabled()
    dialog.by_commune_radio.setChecked(True)
    assert dialog.commune_combo.isEnabled() and dialog.commune_combo.count() == 77
    dialog.commune_combo.setCurrentText("Parakou")         # loin du raster (Cotonou)
    assert not dialog.run()
    assert "ne recouvre pas" in dialog.status_label.text()
    dialog.by_layer_radio.setChecked(True)
    assert dialog.run()
    (layer,) = window.project.mapLayersByName("mnt (découpé)")
    assert (layer.width(), layer.height()) == (15, 15)


def test_missing_layers_are_explained(qgis_app):
    from cafoui.ui.main_window import MainWindow

    win = MainWindow(QgsProject())
    try:
        for tool, words in (("zonal", "polygones"), ("ndvi", "raster"),
                            ("reclassify", "raster"), ("clip", "raster")):
            dialog = win.open_raster_dialog(tool)
            assert not dialog.run()
            assert words in dialog.status_label.text()
            dialog.close()
    finally:
        sip.delete(win)
