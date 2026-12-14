"""Tests du dialogue « Aller à des coordonnées » (module 15b)."""

import pytest
from qgis.core import QgsPointXY, QgsProject
from qgis.PyQt import sip
from qgis.PyQt.QtWidgets import QApplication

from cafoui.core.coordinates import utm_crs, wgs84_crs
from cafoui.ui.coordinates_dialog import CoordinatesDialog
from cafoui.ui.main_window import GO_TO_POINT_SCALE, MainWindow


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    win.show()
    qgis_app.processEvents()
    yield win
    win.close()
    sip.delete(win)
    qgis_app.processEvents()


def test_dialog_converts_while_typing(qgis_app):
    dialog = CoordinatesDialog()
    assert not dialog.go_button.isEnabled()
    dialog.x_edit.setText("431 250,5")
    dialog.y_edit.setText("705120,3")
    assert dialog.go_button.isEnabled()
    text = dialog.result_label.text()
    assert "UTM 31N" in text and "Degrés, minutes, secondes" in text
    assert dialog.warning_label.text() == ""
    # Erreur lisible, bouton « Aller » désactivé.
    dialog.y_edit.setText("70a")
    assert "nombre" in dialog.result_label.text()
    assert not dialog.go_button.isEnabled()


def test_swapped_xy_warning(qgis_app):
    dialog = CoordinatesDialog()
    dialog.x_edit.setText("705120")
    dialog.y_edit.setText("431250")
    assert "inversés" in dialog.warning_label.text()


def test_changing_notation_rewrites_the_point(qgis_app):
    dialog = CoordinatesDialog()
    dialog.set_point(QgsPointXY(2.4183, 6.3654), wgs84_crs())
    x_utm = float(dialog.x_edit.text().replace(" ", "").replace(",", "."))
    assert 430_000 < x_utm < 440_000
    dialog.notation_combo.setCurrentIndex(dialog.notation_combo.findData("dms"))
    assert dialog.x_label.text() == "Longitude :"
    assert dialog.y_edit.text() == "6°21'55,44\" N"
    dialog.notation_combo.setCurrentIndex(dialog.notation_combo.findData("degrees"))
    assert dialog.x_edit.text() == "2,418300"
    point = dialog.current_point()
    assert point.y() == pytest.approx(6.3654, abs=1e-9)
    # Une saisie à la main est relue telle quelle.
    dialog.x_edit.setText("2,5")
    assert dialog.current_point().x() == 2.5


def test_copy_puts_three_notations_on_clipboard(qgis_app):
    dialog = CoordinatesDialog()
    dialog.notation_combo.setCurrentIndex(dialog.notation_combo.findData("degrees"))
    dialog.x_edit.setText("2.4183")
    dialog.y_edit.setText("6.3654")
    text = dialog.copy()
    assert QApplication.clipboard().text() == text
    assert text.count("\n") == 2 and "UTM 31N" in text


def test_go_to_point_centres_map_with_marker(window):
    assert window.action_go_to_xy.shortcut().toString() == "Ctrl+Shift+G"
    dialog = window.open_coordinates_dialog()
    assert dialog.isVisible() and dialog.x_edit.text()  # prérempli : centre de la carte
    dialog.x_edit.setText("431250")
    dialog.y_edit.setText("705120")
    assert dialog.go()
    centre = window.canvas.center()
    assert centre.x() == pytest.approx(431250, abs=1)
    assert centre.y() == pytest.approx(705120, abs=1)
    assert window.canvas.scale() == pytest.approx(GO_TO_POINT_SCALE, rel=0.05)
    assert window.position_marker is not None
    # En degrés, vers une carte en UTM : le point est converti.
    assert window.go_to_point(QgsPointXY(2.4183, 6.3654), wgs84_crs())
    assert window.canvas.center().x() == pytest.approx(
        435_000, abs=5_000)
    # Fermer le dialogue efface le repère.
    dialog.close()
    assert window.position_marker is None


def test_marker_cleared_by_new_project(window):
    window.go_to_point(QgsPointXY(431250, 705120), utm_crs())
    assert window.position_marker is not None
    window.new_project()
    assert window.position_marker is None
