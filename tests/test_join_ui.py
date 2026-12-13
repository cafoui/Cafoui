"""Tests de l'interface de jointure et de sélection par localisation (module 17)."""

import pytest
from qgis.core import QgsFeature, QgsGeometry, QgsProject, QgsVectorLayer
from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt

from cafoui.core.benin import load_boundaries
from cafoui.core.geoprocessing import TEMPORARY_RESULT_PROPERTY
from cafoui.ui.main_window import MainWindow

CENSUS = "COMMUNE;POPULATION;TAUX_URBAIN\nSEME-PODJI;222701;45,5\nCOTONOU;679012;100\n"


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    win.show()
    qgis_app.processEvents()
    yield win
    win.close()
    sip.delete(win)
    qgis_app.processEvents()


def points(name, wkts):
    layer = QgsVectorLayer("Point?crs=EPSG:32631", name, "memory")
    for wkt in wkts:
        feature = QgsFeature()
        feature.setGeometry(QgsGeometry.fromWkt(wkt))
        layer.dataProvider().addFeature(feature)
    layer.updateExtents()
    return layer


def test_join_dialog_end_to_end(window, tmp_path):
    communes = load_boundaries("communes")
    window.project.addMapLayer(communes)
    path = tmp_path / "recensement.csv"
    path.write_text(CENSUS, encoding="utf-8")

    dialog = window.open_join_dialog()
    assert dialog.layer_combo.layer() is communes
    assert not dialog.join_button.isEnabled()
    dialog.set_path(str(path))
    assert not dialog.sheet_combo.isVisible()
    assert dialog.key_combo.currentText() == "COMMUNE"        # deviné
    assert dialog.selected_columns() == ["POPULATION", "TAUX_URBAIN"]
    assert dialog.join_button.isEnabled()

    # On décoche le taux : seule la population est ajoutée, avec un préfixe.
    dialog.columns_list.item(1).setCheckState(Qt.CheckState.Unchecked)
    dialog.prefix_edit.setText("rgph_")
    before = len(window.project.mapLayers())
    result, report = dialog.run()
    assert report.matched == 2
    assert len(window.project.mapLayers()) == before + 1
    assert result.customProperty(TEMPORARY_RESULT_PROPERTY)
    assert "rgph_POPULATION" in result.fields().names()
    assert "rgph_TAUX_URBAIN" not in result.fields().names()
    assert "2" in dialog.report_label.text()
    dialog.close()
    # Couche temporaire : on la retire pour éviter la question « garder ? » à la fermeture.
    window.project.removeMapLayer(result.id())


def test_join_dialog_reports_bad_file(window, tmp_path):
    window.project.addMapLayer(load_boundaries("communes"))
    dialog = window.open_join_dialog()
    dialog.set_path(str(tmp_path / "absent.csv"))
    assert dialog.report_label.text()
    assert not dialog.join_button.isEnabled()
    dialog.close()


def test_location_dialog(window):
    wells = points("forages", ["POINT(431100 705000)", "POINT(431400 705000)",
                               "POINT(431900 705000)"])
    river = QgsVectorLayer("LineString?crs=EPSG:32631", "riviere", "memory")
    feature = QgsFeature()
    feature.setGeometry(QgsGeometry.fromWkt("LINESTRING(431000 704000, 431000 706000)"))
    river.dataProvider().addFeature(feature)
    window.project.addMapLayers([wells, river])

    dialog = window.open_location_dialog()
    dialog.layer_combo.set_layer(wells)
    dialog.refresh_layers(wells)
    assert dialog.reference_combo.layer() is river      # une autre couche par défaut
    assert not dialog.distance_spin.isVisible()
    dialog.relation_combo.setCurrentIndex(dialog.relation_combo.findData("near"))
    assert dialog.distance_spin.isVisible()
    dialog.distance_spin.setValue(500)
    assert dialog.run() == 2
    assert wells.selectedFeatureCount() == 2
    assert "2" in dialog.status_label.text()

    # Couche identique comme référence : message d'erreur, rien ne change.
    dialog.reference_combo.set_layer(wells)
    assert dialog.run() in (-1, 3)
    dialog.close()


def test_ribbon_has_new_actions(window):
    assert window.action_join.text() == "Joindre une table"
    assert window.action_select_location.text() == "Par localisation"
