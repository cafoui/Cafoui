"""Tests de l'interface du relief : dialogue, outil Profil, fenêtre du profil (module 16)."""

import os

import pytest
from qgis.core import QgsPointXY, QgsProject, QgsRasterLayer, QgsVectorLayer
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEvent, QPointF, Qt
from qgis.PyQt.QtGui import QMouseEvent

from cafoui.core.relief import elevation_profile
from cafoui.ui.main_window import MainWindow
from cafoui.ui.profile_dialog import ProfileDialog
from cafoui.ui.relief_dialog import ReliefDialog
from tests import data_factory as factory
from tests.test_measure_ui import click

WEST, EAST = QgsPointXY(430_105, 709_495), QgsPointXY(430_905, 709_495)


@pytest.fixture
def window(qgis_app, tmp_path):
    win = MainWindow(QgsProject())
    win.resize(1000, 700)
    win.show()
    win.add_files([factory.make_dem(str(tmp_path))])
    win.canvas.zoomScale(10_000)
    win.canvas.setCenter(QgsPointXY(430_505, 709_495))
    qgis_app.processEvents()
    yield win
    win.close()
    sip.delete(win)
    qgis_app.processEvents()


def dem_of(window):
    return window.project.mapLayersByName("mnt")[0]


def test_relief_dialog_contours(window, tmp_path):
    dialog = window.open_relief_dialog("contours")
    assert isinstance(dialog, ReliefDialog) and dialog.kind() == "contours"
    assert dialog.dem_combo.layer() is dem_of(window)
    assert dialog.output_edit.text().endswith("courbes_niveau.gpkg")
    dialog.output_edit.setText(str(tmp_path / "courbes.gpkg"))
    dialog.interval_spin.setValue(10)
    assert dialog.run()
    layers = [layer for layer in window.project.mapLayers().values()
              if isinstance(layer, QgsVectorLayer)]
    assert [layer.name() for layer in layers] == ["Courbes de niveau (10 m)"]


def test_relief_dialog_switches_page_and_file(window, tmp_path):
    dialog = window.open_relief_dialog("slope")
    assert dialog.pages.currentIndex() == 1
    assert dialog.output_edit.text().endswith("pentes.tif")
    dialog.set_kind("hillshade")
    assert dialog.output_edit.text().endswith("ombrage.tif")
    dialog.output_edit.setText(str(tmp_path / "ombrage.tif"))
    assert dialog.run()
    assert os.path.exists(tmp_path / "ombrage.tif")
    # L'ombrage n'est pas proposé comme MNT.
    again = window.open_relief_dialog("slope")
    assert again.dem_combo.count() == 1
    assert window.profile_dem() is dem_of(window)


def test_relief_dialog_error_is_shown(window, tmp_path):
    dialog = window.open_relief_dialog("contours")
    dialog.output_edit.setText(str(tmp_path / "absent" / "c.gpkg"))
    assert not dialog.run()
    assert "n'existe pas" in dialog.status_label.text()


def test_profile_tool_opens_chart(window, tmp_path):
    window.action_profile.trigger()
    assert window.canvas.mapTool() is window.tool_profile
    click(window, WEST.x(), WEST.y())
    click(window, EAST.x(), EAST.y())
    click(window, EAST.x(), EAST.y(), Qt.MouseButton.RightButton)
    dialog = window.profile_dialog
    assert isinstance(dialog, ProfileDialog) and dialog.isVisible()
    assert dialog.windowTitle().endswith("mnt")
    summary = dialog.summary_label.text()
    assert "Longueur : " in summary and "Dénivelé : +" in summary
    # Survoler le graphique place un repère sur la carte.
    dialog.chart.resize(600, 300)
    rect = dialog.chart.plot_rect()
    position = QPointF(rect.center().x(), rect.center().y())
    event = QMouseEvent(QEvent.Type.MouseMove, position, Qt.MouseButton.NoButton,
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    dialog.chart.mouseMoveEvent(event)
    assert dialog.chart.hover_index > 0
    assert window.profile_marker is not None
    assert window.profile_marker.center().x() == pytest.approx(430_505, abs=30)
    dialog.close()
    assert window.profile_marker is None


def test_profile_without_dem(qgis_app):
    win = MainWindow(QgsProject())
    try:
        assert win.show_profile([WEST, EAST]) is None
    finally:
        win.close()
        sip.delete(win)


def test_profile_exports(qgis_app, tmp_path):
    dem = QgsRasterLayer(factory.make_dem(str(tmp_path)), "mnt")
    from qgis.core import QgsCoordinateReferenceSystem

    profile = elevation_profile(dem, [WEST, EAST], QgsCoordinateReferenceSystem("EPSG:32631"))
    dialog = ProfileDialog(profile)
    png = dialog.export_png(str(tmp_path / "profil"))
    assert png.endswith("profil.png") and os.path.getsize(png) > 5000
    csv = dialog.export_csv(str(tmp_path / "profil"))
    with open(csv, encoding="utf-8-sig") as handle:
        lines = handle.read().splitlines()
    assert lines[0] == "distance_m;altitude_m" and len(lines) == len(profile.distances) + 1
    assert dialog.chart.hover_text(0).startswith("0 m : 10")
    # Le dessin fonctionne aussi avec des trous (ligne qui sort du MNT).
    outside = elevation_profile(dem, [QgsPointXY(429_000, 709_495), EAST],
                                QgsCoordinateReferenceSystem("EPSG:32631"))
    pixmap = ProfileDialog(outside).chart.render_pixmap(800, 400)
    assert not pixmap.isNull()
