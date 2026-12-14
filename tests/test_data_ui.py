"""Tests de l'interface du module 2 : ajout de données, dialogues, identification."""

import pytest
from qgis.core import QgsCoordinateTransform, QgsPointXY, QgsProject
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QMimeData, QPointF, Qt, QUrl
from qgis.PyQt.QtGui import QDropEvent

from cafoui.core.csv_xy import guess_params
from cafoui.core.layers import LayerLoadError, is_basemap, list_sublayers
from cafoui.core.web_services import OPENSTREETMAP, parse_wms_capabilities, xyz_layer
from cafoui.ui.basemap_dialog import BasemapDialog
from cafoui.ui.csv_dialog import CsvXyDialog
from cafoui.ui.main_window import MainWindow
from cafoui.ui.sublayers_dialog import SublayersDialog
from tests import data_factory as factory
from tests.test_web_services import CAPABILITIES_130

COTONOU_UTM = QgsPointXY(435_000, 704_000)


@pytest.fixture
def window(qgis_app):
    project = QgsProject()
    win = MainWindow(project)
    win.show()
    qgis_app.processEvents()
    yield win
    win.close()
    sip.delete(win)
    qgis_app.processEvents()


def messages(window) -> list:
    """Textes des messages affichés dans la barre de messages."""
    return [item.text() for item in window.message_bar.items()]


def layer_names(window) -> list:
    return [layer.name() for layer in window.project.layerTreeRoot().layerOrder()]


# ----------------------------------------------------------------------
# Ajout de fichiers
# ----------------------------------------------------------------------
def test_add_shapefile_zooms_on_first_layer(window, tmp_path):
    window.canvas.zoomScale(10_000_000)
    added = window.add_files([factory.make_shapefile(str(tmp_path))])
    assert [layer.name() for layer in added] == ["villes"]
    assert layer_names(window) == ["villes"]
    extent = window.canvas.extent()
    assert extent.contains(COTONOU_UTM)
    # La carte est cadrée sur les villes (≈ 330 km de haut), pas sur tout le pays.
    assert extent.height() < 600_000


def test_map_keeps_its_crs_when_layers_are_added(qgis_app, tmp_path):
    """Une couche en EPSG:4326 ne doit pas changer le SCR de la carte (32631).

    Ce test utilise le projet global de QGIS, comme l'application réelle :
    le pont arbre ↔ canevas de QGIS n'agit que sur ce projet-là.
    """
    project = QgsProject.instance()
    project.clear()
    win = MainWindow(project)
    try:
        win.add_files([factory.make_geojson(str(tmp_path))])
        qgis_app.processEvents()  # le pont agit en différé
        assert project.crs().authid() == "EPSG:32631"
        assert win.canvas.mapSettings().destinationCrs().authid() == "EPSG:32631"
        assert win.canvas.extent().contains(COTONOU_UTM)
    finally:
        sip.delete(win)
        project.clear()


def test_second_layer_does_not_change_view(window, tmp_path):
    window.add_files([factory.make_shapefile(str(tmp_path))])
    window.canvas.zoomScale(50_000)
    before = window.canvas.extent()
    window.add_files([factory.make_geotiff(str(tmp_path))])
    assert window.canvas.extent() == before
    assert layer_names(window) == ["altitude", "villes"]


def test_geopackage_asks_which_layers(window, tmp_path, monkeypatch):
    path = factory.make_geopackage(str(tmp_path))
    asked = []
    monkeypatch.setattr(window, "ask_sublayers",
                        lambda p, details: asked.append(len(details)) or ["villes_bis"])
    window.add_files([path])
    assert asked == [2]
    assert layer_names(window) == ["villes_bis"]


def test_geopackage_cancel_adds_nothing(window, tmp_path, monkeypatch):
    monkeypatch.setattr(window, "ask_sublayers", lambda p, details: None)
    assert window.add_files([factory.make_geopackage(str(tmp_path))]) == []
    assert layer_names(window) == []


def test_add_csv(window, tmp_path, monkeypatch):
    path = factory.make_csv(str(tmp_path), "villes.csv",
                            "nom;longitude;latitude\nCotonou;2,4183;6,3654\n")
    monkeypatch.setattr(window, "ask_csv_params", guess_params)
    added = window.add_files([path])
    assert added[0].featureCount() == 1


def test_errors_are_reported_without_blocking(window, tmp_path):
    good = factory.make_geojson(str(tmp_path))
    added = window.add_files([str(tmp_path / "absent.shp"), good])
    assert [layer.name() for layer in added] == ["villes"]
    assert any("introuvable" in text for text in messages(window))


def test_missing_crs_warning(window, tmp_path):
    window.add_files([factory.make_shapefile(str(tmp_path), with_prj=False)])
    assert any("EPSG:32631" in text for text in messages(window))


def test_drag_and_drop(window, tmp_path, qgis_app):
    shp = factory.make_shapefile(str(tmp_path))
    other = tmp_path / "notes.docx"
    other.write_text("x")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(shp), QUrl.fromLocalFile(str(other))])
    assert window.dropped_paths(mime) == [shp]

    event = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    window.dropEvent(event)
    assert layer_names(window) == ["villes"]


# ----------------------------------------------------------------------
# Fonds de carte
# ----------------------------------------------------------------------
def test_basemap_goes_to_bottom_with_attribution(window, tmp_path):
    window.add_files([factory.make_geojson(str(tmp_path))])
    view_before = window.canvas.extent()
    window.add_loaded_layers([xyz_layer(OPENSTREETMAP)], basemap=True)
    assert layer_names(window) == ["villes", "OpenStreetMap"]
    # Ajouter un fond ne déplace pas la vue.
    assert window.canvas.extent() == view_before
    assert window.attribution_label.text() == "© contributeurs OpenStreetMap"

    osm = window.project.mapLayersByName("OpenStreetMap")[0]
    window.project.layerTreeRoot().findLayer(osm.id()).setItemVisibilityChecked(False)
    assert window.attribution_label.text() == ""


def test_basemap_dialog_xyz(qgis_app):
    dialog = BasemapDialog()
    loaded = dialog.create_layer(check_connection=False)
    assert loaded.layer.name() == "OpenStreetMap"

    dialog.custom_radio.setChecked(True)
    dialog.custom_name.setText("Tuiles IGN")
    dialog.custom_url.setText("https://exemple.bj/{z}/{x}/{y}.png")
    assert dialog.create_layer(check_connection=False).layer.name() == "Tuiles IGN"

    dialog.custom_url.setText("https://exemple.bj/tuiles.png")
    with pytest.raises(LayerLoadError):
        dialog.create_layer(check_connection=False)


def test_basemap_dialog_wms(qgis_app):
    dialog = BasemapDialog("EPSG:32631")
    dialog.tabs.setCurrentIndex(BasemapDialog.WMS_TAB)
    with pytest.raises(LayerLoadError, match="Connectez-vous"):
        dialog.create_layer()

    dialog.set_wms_capabilities("http://127.0.0.1:9/wms", parse_wms_capabilities(CAPABILITIES_130))
    assert dialog.wms_layers.count() == 2
    assert dialog.wms_format.currentText() == "image/png"
    # La couche « communes » propose le SCR de la carte : il est choisi.
    assert dialog.wms_crs.currentText() == "EPSG:32631"
    # Service injoignable (port fermé) : message clair, pas de plantage.
    with pytest.raises(LayerLoadError, match="connexion Internet"):
        dialog.create_layer()


# ----------------------------------------------------------------------
# Dialogues
# ----------------------------------------------------------------------
def test_csv_dialog(qgis_app, tmp_path):
    path = factory.make_csv(str(tmp_path), "bornes.csv", "id,X,Y\n1,435000.5,704000.2\n")
    dialog = CsvXyDialog(path)
    params = dialog.params()
    assert (params.x_field, params.y_field) == ("X", "Y")
    assert params.delimiter == ","
    assert not params.decimal_comma
    assert params.crs_authid == "EPSG:32631"
    assert dialog.preview.rowCount() == 1

    # Avec un mauvais séparateur, il n'y a plus qu'une colonne.
    dialog.delimiter_combo.setCurrentIndex(dialog.delimiter_combo.findData(";"))
    assert dialog.x_combo.count() == 1


def test_sublayers_dialog(qgis_app, tmp_path):
    path = factory.make_geopackage(str(tmp_path))
    dialog = SublayersDialog(path, list_sublayers(path))
    assert sorted(dialog.selected_names()) == ["villes", "villes_bis"]
    dialog._toggle_all()
    assert dialog.selected_names() == []


def test_sublayers_dialog_gpx(qgis_app, tmp_path):
    """Fichier GPS : libellés en français, points des traces décochés."""
    path = factory.make_gpx(str(tmp_path))
    dialog = SublayersDialog(path, list_sublayers(path))
    texts = [item.text() for item in dialog._items()]
    assert any(text.startswith("Points GPS") for text in texts)
    assert dialog.selected_names() == ["waypoints", "tracks"]


# ----------------------------------------------------------------------
# Identification et panneau Contenu
# ----------------------------------------------------------------------
def pixel_of(window, map_point):
    pixel = window.canvas.getCoordinateTransform().transform(map_point)
    return int(round(pixel.x())), int(round(pixel.y()))


def test_identify_vector_feature(window, tmp_path, qgis_app):
    window.add_files([factory.make_geojson(str(tmp_path))])
    qgis_app.processEvents()  # le canevas reçoit la nouvelle couche en différé
    window.canvas.zoomScale(50_000)
    window.canvas.setCenter(COTONOU_UTM)
    window.action_identify.trigger()
    assert window.canvas.mapTool() is window.tool_identify
    assert window.identify_panel.isVisible()

    layer = window.project.mapLayersByName("villes")[0]
    feature = next(f for f in layer.getFeatures() if f["nom"] == "Cotonou")
    transform = QgsCoordinateTransform(layer.crs(), window.project.crs(), window.project)
    point = transform.transform(feature.geometry().asPoint())
    window.canvas.setCenter(point)

    results = window.tool_identify.identify_at(*pixel_of(window, point))
    assert len(results) == 1
    rows = window.identify_panel.rows()
    assert ("nom", "Cotonou") in rows
    assert len(window.tool_identify._highlights) == 1

    # Un clic dans le vide : message « aucune entité », surlignage effacé.
    window.tool_identify.identify_at(2, 2)
    assert window.identify_panel.rows()[0][0] == "Aucune entité à cet endroit."
    assert window.tool_identify._highlights == []


def test_identify_raster_value(window, tmp_path, qgis_app):
    window.add_files([factory.make_geotiff(str(tmp_path))])
    qgis_app.processEvents()
    # Centre de la 4e ligne du raster (valeur 3) : Y = 710 000 - 3,5 × 100.
    point = QgsPointXY(430_500, 709_650)
    window.canvas.zoomScale(20_000)
    window.canvas.setCenter(point)
    window.tool_identify.identify_at(*pixel_of(window, point))
    assert ("Bande 1", "3") in window.identify_panel.rows()


def test_identify_ignores_basemaps(window, qgis_app):
    window.add_loaded_layers([xyz_layer(OPENSTREETMAP)], basemap=True)
    qgis_app.processEvents()
    assert len(window.canvas.layers()) == 1
    assert window.tool_identify.identifiable_layers() == []


def test_layers_panel_menu(window, tmp_path):
    window.add_files([factory.make_geojson(str(tmp_path))])
    layer = window.project.mapLayersByName("villes")[0]
    panel = window.layers_panel
    panel.view.setCurrentLayer(layer)
    menu = panel.create_context_menu()
    texts = [action.text() for action in menu.actions() if not action.isSeparator()]
    assert texts == ["Ouvrir la table attributaire", "Symbologie…", "Zoomer sur la couche",
                     "Exporter…", "Renommer", "Supprimer"]

    window.zoom_to_benin()
    next(a for a in menu.actions() if a.text() == "Zoomer sur la couche").trigger()
    assert window.canvas.extent().height() < 600_000

    panel.remove_selected_layers()
    assert window.project.count() == 0


def test_zoom_full_ignores_basemap(window, tmp_path):
    window.add_loaded_layers([xyz_layer(OPENSTREETMAP)], basemap=True)
    assert is_basemap(window.project.mapLayersByName("OpenStreetMap")[0])
    window.zoom_full()  # pas de données : retour sur le Bénin
    assert window.canvas.extent().contains(COTONOU_UTM)
    assert window.canvas.extent().height() > 600_000
