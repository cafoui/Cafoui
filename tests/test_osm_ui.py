"""Tests de l'interface du module 23 : dialogue « OpenStreetMap hors ligne »."""

import pytest
from qgis.core import QgsGeometry, QgsProject, QgsRectangle, QgsSettings, QgsVectorLayer
from qgis.PyQt import sip

from cafoui.core.layers import add_layer
from cafoui.core.osm import OSM_PROPERTY
from cafoui.ui.main_window import MainWindow
from cafoui.ui.osm_dialog import SOURCE_KEY
from tests.test_osm import write_osm


@pytest.fixture
def window(qgis_app):
    QgsSettings().remove(SOURCE_KEY)
    win = MainWindow(QgsProject())
    win.show()
    qgis_app.processEvents()
    yield win
    win.ask_lose_temporary = lambda layers: True
    win.close_osm_dialog()
    sip.delete(win)
    qgis_app.processEvents()
    QgsSettings().remove(SOURCE_KEY)


@pytest.fixture
def dialog(window, tmp_path):
    dialog = window.open_osm_dialog()
    dialog.source_edit.setText(write_osm(tmp_path / "benin.osm"))
    dialog.output_edit.setText(str(tmp_path / "osm.gpkg"))
    return dialog


def extract(qgis_app, dialog) -> None:
    assert dialog.run(), dialog.status_label.text()
    dialog.wait()
    qgis_app.processEvents()      # « finished » est livré par la boucle d'événements
    assert not dialog.is_running()


def osm_layers(window):
    return {layer.customProperty(OSM_PROPERTY): layer
            for layer in window.project.mapLayers().values()
            if layer.customProperty(OSM_PROPERTY, "")}


def test_ribbon_action_opens_dialog(window):
    labels = [a.text() for g in window.ribbon.tab("insert").groups() for a in g.actions_list()]
    assert "OpenStreetMap" in labels
    window.action_osm.trigger()
    dialog = window.osm_dialog
    assert dialog.isVisible() and dialog.zone() == "commune"
    assert dialog.themes() == ["routes", "ecoles", "sante", "marches", "localites",
                               "cours_eau"]
    dialog.commune_combo.setCurrentText("Sèmè-Podji")
    assert dialog.output_edit.text().endswith("osm_seme_podji.gpkg")
    dialog.set_zone("all")
    assert dialog.output_edit.text().endswith("osm.gpkg")
    assert not dialog.zone_radios["layer"].isEnabled()       # aucune couche de polygones
    assert window.open_osm_dialog() is dialog


def test_extract_commune(window, dialog, qgis_app):
    dialog.set_zone("commune", "Cotonou")
    dialog.output_edit.setText(dialog.output_edit.text())    # garde le chemin du test
    extract(qgis_app, dialog)
    layers = osm_layers(window)
    assert set(layers) == {"routes", "ecoles", "sante", "marches", "localites", "cours_eau"}
    assert layers["routes"].featureCount() == 2               # pas la route de Parakou
    assert dialog.status_label.text().startswith("✔")
    assert QgsSettings().value(SOURCE_KEY) == dialog.source_edit.text()
    # Une 2e extraction remplace les couches au lieu de les doubler.
    dialog.set_themes(["routes"])
    extract(qgis_app, dialog)
    assert set(osm_layers(window)) == {"routes"}


def test_extract_extent_and_layer(window, dialog, qgis_app, tmp_path):
    # Emprise de la carte loin de toute donnée : rien, pas de couche ajoutée.
    window.canvas.setDestinationCrs(QgsVectorLayer("Point?crs=EPSG:32631", "x", "memory").crs())
    window.canvas.setExtent(QgsRectangle(0, 0, 1000, 1000))
    dialog.set_zone("extent")
    extract(qgis_app, dialog)
    assert "Aucun objet" in dialog.status_label.text() and osm_layers(window) == {}
    # Polygones d'une couche : un carré autour de Cotonou (en degrés).
    zone = QgsVectorLayer("Polygon?crs=EPSG:4326", "zone", "memory")
    from qgis.core import QgsFeature

    feature = QgsFeature()
    feature.setGeometry(QgsGeometry.fromRect(QgsRectangle(2.39, 6.35, 2.44, 6.39)))
    zone.dataProvider().addFeature(feature)
    add_layer(window.project, zone)
    dialog.refresh_layers()
    dialog.set_zone("layer")
    dialog.set_themes(["batiments", "plans_eau"])
    dialog.output_edit.setText(str(tmp_path / "zone"))       # .gpkg ajouté tout seul
    extract(qgis_app, dialog)
    assert set(osm_layers(window)) == {"batiments", "plans_eau"}
    assert dialog.output_edit.text().endswith("zone.gpkg")


def test_errors(window, dialog, tmp_path):
    dialog.set_themes([])
    assert not dialog.run() and "thème" in dialog.status_label.text()
    dialog.set_themes(["routes"])
    dialog.source_edit.setText("")
    assert not dialog.run() and "extrait" in dialog.status_label.text()
    dialog.source_edit.setText(str(tmp_path / "absent.osm.pbf"))
    dialog.commune_combo.setCurrentText("Atlantide")
    assert not dialog.run() and dialog.status_label.text().startswith("✖")
    dialog.cancel()                                           # sans extraction : sans effet


def test_missing_file_reported_by_thread(window, dialog, qgis_app, tmp_path):
    dialog.source_edit.setText(str(tmp_path / "absent.osm.pbf"))
    extract(qgis_app, dialog)
    assert "introuvable" in dialog.status_label.text()
    assert dialog.run_button.isEnabled() and dialog.cancel_button.isHidden()
