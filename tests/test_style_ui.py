"""Interface de la symbologie (module 13)."""

import pytest
from qgis.core import QgsProject, QgsRasterLayer
from qgis.PyQt import sip
from qgis.PyQt.QtGui import QColor

from cafoui.core.symbology import label_settings, legend_items, style_kind
from cafoui.ui.main_window import MainWindow
from cafoui.ui.style_dialog import StyleDialog
from tests import data_factory as factory


@pytest.fixture
def zones(qgis_app):
    rows = [(factory.square(431000 + i * 100, 705000, 80),
             [f"Z{i}", ("argile", "sable")[i % 2], i * 10]) for i in range(8)]
    return factory.memory_polygons(rows, fields=(("nom", "text"), ("sol", "text"),
                                                 ("population", "integer")))


def test_single_symbol_and_labels(zones):
    dialog = StyleDialog(zones)
    assert dialog.kind_combo.currentData() == "single"
    assert not dialog.labels_box.isChecked() and not dialog.items_list.isVisibleTo(dialog)
    dialog.color_button.setColor(QColor("#336699"))
    dialog.opacity_spin.setValue(60)
    dialog.labels_box.setChecked(True)
    dialog.label_field.setCurrentText("nom")
    assert dialog.apply()
    assert zones.renderer().symbol().color().name() == "#336699"
    assert zones.opacity() == pytest.approx(0.6)
    assert label_settings(zones)["field"] == "nom"


def test_categories_and_item_colors(zones):
    dialog = StyleDialog(zones)
    dialog.kind_combo.setCurrentIndex(1)
    dialog.category_field.setCurrentText("sol")
    assert dialog.apply() and style_kind(zones) == "categories"
    assert dialog.items_list.count() == 2
    dialog.choose_color = lambda current: "#010203"
    dialog.items_list.itemDoubleClicked.emit(dialog.items_list.item(1))
    assert legend_items(zones)[1][1] == "#010203"
    dialog.items_list.item(0).setText("Sol argileux")       # libellé de légende
    assert legend_items(zones)[0][0] == "Sol argileux"


def test_classes_reopen_and_error(zones):
    dialog = StyleDialog(zones)
    dialog.kind_combo.setCurrentIndex(2)
    assert dialog.class_field.count() == 1                    # seul « population » est numérique
    dialog.class_count.setValue(3)
    dialog.ramp_combo.setCurrentIndex(dialog.ramp_combo.findData("verts"))
    dialog.method_combo.setCurrentIndex(dialog.method_combo.findData("equal"))
    dialog.accept()
    assert dialog.result() == 1 and len(legend_items(zones)) == 3
    # À la réouverture, le dialogue montre la représentation actuelle.
    again = StyleDialog(zones)
    assert again.kind_combo.currentData() == "classes" and again.class_count.value() == 3
    assert again.items_list.count() == 3


def test_classes_without_numeric_field(qgis_app):
    layer = factory.memory_polygons([(factory.square(0, 0, 10), ["a"])])
    dialog = StyleDialog(layer)
    dialog.kind_combo.setCurrentIndex(2)
    assert not dialog.apply()
    assert "pas de champ numérique" in dialog.error_label.text()


def test_cancel_restores_the_layer(zones):
    dialog = StyleDialog(zones)
    dialog.kind_combo.setCurrentIndex(1)
    dialog.labels_box.setChecked(True)
    assert dialog.apply() and style_kind(zones) == "categories"
    dialog.reject()
    assert style_kind(zones) == "single" and not zones.labelsEnabled()


def test_raster_dialog(qgis_app, tmp_path):
    dem = QgsRasterLayer(factory.make_geotiff(str(tmp_path)), "mnt")
    dialog = StyleDialog(dem)
    assert (dialog.min_spin.value(), dialog.max_spin.value()) == (0, 9)
    dialog.max_spin.setValue(5)
    dialog.steps_spin.setValue(5)
    assert dialog.apply() and style_kind(dem) == "raster"
    assert dem.renderer().classificationMax() == 5


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    win.show()
    qgis_app.processEvents()
    yield win
    win.close()
    sip.delete(win)
    qgis_app.processEvents()


def test_style_from_ribbon_menu_and_double_click(window, zones, monkeypatch):
    opened = []
    monkeypatch.setattr(StyleDialog, "exec", lambda self: opened.append(self.layer.name()))
    window.action_style.trigger()                              # aucune couche
    assert opened == []
    window.project.addMapLayer(zones)
    window.layers_panel.view.setCurrentLayer(zones)
    window.action_style.trigger()
    menu = window.layers_panel.create_context_menu()
    [action for action in menu.actions() if action.text() == "Symbologie…"][0].trigger()
    index = window.layers_panel.view.currentIndex()
    window.layers_panel.view.doubleClicked.emit(index)
    assert opened == ["zones", "zones", "zones"]


def test_save_and_load_style_from_dialog(zones, tmp_path):
    dialog = StyleDialog(zones)
    dialog.kind_combo.setCurrentIndex(1)
    dialog.category_field.setCurrentText("sol")
    dialog.ask_save_path = lambda: str(tmp_path / "sols")
    written = dialog.save_style_file()
    assert written.endswith("sols.qml") and "Style enregistré" in dialog.error_label.text()

    other = factory.memory_polygons(
        [(factory.square(0, 0, 10), ["a", "argile", 1])],
        fields=(("nom", "text"), ("sol", "text"), ("population", "integer")))
    second = StyleDialog(other)
    assert second.kind_combo.currentData() == "single"
    second.ask_open_path = lambda: written
    assert second.load_style_file()
    assert second.kind_combo.currentData() == "categories"
    assert second.category_field.currentText() == "sol" and second.items_list.count() == 2
    assert second.error_label.text() == "Style chargé."
    second.ask_open_path = lambda: ""                     # annulé : rien ne change
    assert not second.load_style_file()
