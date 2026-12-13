"""Tests de l'interface « Vérifier la couche » (module 19)."""

import pytest
from qgis.core import QgsProject, QgsVectorLayer
from qgis.PyQt import sip

from cafoui.core.geoprocessing import is_temporary_result
from cafoui.ui.main_window import MainWindow
from tests.test_quality import make_layer


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    win.show()
    qgis_app.processEvents()
    yield win
    win.ask_lose_temporary = lambda layers: True
    win.close()
    sip.delete(win)
    qgis_app.processEvents()


def test_quality_dialog(window):
    layer = make_layer()
    window.project.addMapLayer(layer)
    dialog = window.open_quality_dialog()
    assert dialog.layer_combo.layer() is layer
    assert dialog.check_boxes["gap"].isEnabled()
    assert not dialog.layer_button.isEnabled()

    issues = dialog.run()
    assert len(issues) == dialog.table.rowCount() == 6
    assert dialog.summary_label.text().startswith("6 anomalie(s)")
    assert dialog.table.item(0, 0).text() == "Géométrie invalide"
    assert dialog.table.item(0, 1).text() == "P-5"

    # Double-clic : la carte se centre sur l'anomalie, avec un repère.
    dialog.go_to_issue(0)
    assert window.position_marker is not None
    assert window.canvas.center().x() == pytest.approx(350, abs=1)

    # Seulement les doublons.
    for key, box in dialog.check_boxes.items():
        box.setChecked(key == "duplicate")
    assert [i.kind for i in dialog.run()] == ["duplicate"]

    points = dialog.add_issues_layer()
    assert points.name() == "Anomalies — parcelles" and points.featureCount() == 1
    assert window.project.mapLayer(points.id()) is points and is_temporary_result(points)

    repaired, report = dialog.repair()
    assert window.project.mapLayer(repaired.id()) is repaired
    assert report.repaired == 1
    texts = [item.text() for item in window.message_bar.items()]
    assert any("réparée(s)" in text for text in texts)
    dialog.close()


def test_quality_dialog_points_layer(window):
    layer = QgsVectorLayer("Point?crs=EPSG:32631", "forages", "memory")
    window.project.addMapLayer(layer)
    dialog = window.open_quality_dialog()
    dialog.layer_combo.set_layer(layer)
    assert not dialog.check_boxes["overlap"].isEnabled()
    assert not dialog.gap_spin.isEnabled()
    assert dialog.run() == []
    assert dialog.summary_label.text() == "Aucune anomalie."
    dialog.close()
