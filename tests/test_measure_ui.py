"""Tests des outils de mesure sur la carte (module 15c)."""

import pytest
from qgis.core import QgsPointXY, QgsProject
from qgis.gui import QgsMapMouseEvent
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEvent, QPoint, Qt
from qgis.PyQt.QtGui import QKeyEvent

from cafoui.ui.main_window import MainWindow


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    win.resize(1000, 700)
    win.show()
    win.canvas.zoomScale(1000)   # environ 0,25 m par pixel
    win.canvas.setCenter(QgsPointXY(431300, 705170))
    qgis_app.processEvents()
    yield win
    win.close()
    sip.delete(win)
    qgis_app.processEvents()


def mouse(window, kind, x, y, button=Qt.MouseButton.LeftButton):
    """Événement souris au point (x, y) en coordonnées de la carte."""
    pixel = window.canvas.getCoordinateTransform().transform(x, y)
    point = QPoint(round(pixel.x()), round(pixel.y()))
    qt_kind = {"move": QEvent.Type.MouseMove,
               "release": QEvent.Type.MouseButtonRelease}[kind]
    event = QgsMapMouseEvent(window.canvas, qt_kind, point, button, Qt.MouseButton.NoButton,
                             Qt.KeyboardModifier.NoModifier)
    tool = window.canvas.mapTool()
    (tool.canvasMoveEvent if kind == "move" else tool.canvasReleaseEvent)(event)


def click(window, x, y, button=Qt.MouseButton.LeftButton):
    mouse(window, "release", x, y, button)


def key(window, qt_key):
    window.canvas.mapTool().keyPressEvent(
        QKeyEvent(QEvent.Type.KeyPress, qt_key, Qt.KeyboardModifier.NoModifier))


def overlay_text(window):
    return window.measure_overlay.text() if window.measure_overlay.isVisible() else ""


def test_measure_distance(window):
    window.action_measure_distance.trigger()
    assert window.canvas.mapTool() is window.tool_measure_distance
    click(window, 431250, 705120)
    mouse(window, "move", 431350, 705120)       # la mesure suit le curseur
    assert overlay_text(window).startswith("<b>Distance : ")
    assert window.tool_measure_distance.points[0].x() == pytest.approx(431250, abs=0.5)
    click(window, 431350, 705120)
    click(window, 431350, 705220)
    click(window, 431350, 705220, Qt.MouseButton.RightButton)   # terminer
    tool = window.tool_measure_distance
    assert tool.finished and len(tool.points) == 3
    result = tool.measure(tool.points)
    assert result.plan_length == pytest.approx(200, abs=1)
    text = overlay_text(window)
    assert "Sur le plan UTM 31N : 200," in text or "Sur le plan UTM 31N : 199," in text
    # Après la fin, bouger la souris ne change plus rien…
    mouse(window, "move", 431500, 705500)
    assert overlay_text(window) == text
    # … et un nouveau clic recommence une mesure.
    click(window, 431250, 705120)
    assert len(tool.points) == 1 and not tool.finished


def test_backspace_and_escape(window):
    window.action_measure_distance.trigger()
    tool = window.tool_measure_distance
    for x in (431250, 431300, 431350):
        click(window, x, 705120)
    key(window, Qt.Key.Key_Backspace)
    assert len(tool.points) == 2
    key(window, Qt.Key.Key_Escape)
    assert tool.points == [] and not window.measure_overlay.isVisible()


def test_measure_area(window):
    window.action_measure_area.trigger()
    for x, y in ((431250, 705120), (431350, 705120), (431350, 705220), (431250, 705220)):
        click(window, x, y)
    click(window, 431250, 705220, Qt.MouseButton.RightButton)
    tool = window.tool_measure_area
    result = tool.measure(tool.points)
    assert result.plan_area == pytest.approx(10_000, rel=0.01)
    text = overlay_text(window)
    assert "Surface : " in text and "soit " in text and "Périmètre : " in text
    # Changer d'outil efface la mesure ; aucune couche n'a été créée.
    window.action_pan.trigger()
    assert not window.measure_overlay.isVisible()
    assert window.tool_measure_area.points == []
    assert window.project.count() == 0


def test_measure_on_a_map_in_degrees(window):
    from qgis.core import QgsCoordinateReferenceSystem

    window.canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    window.canvas.zoomScale(1000)
    window.canvas.setCenter(QgsPointXY(2.4183, 6.3654))
    window.action_measure_distance.trigger()
    click(window, 2.4180, 6.3654)
    click(window, 2.4190, 6.3654)
    tool = window.tool_measure_distance
    # 0,001° de longitude à 6,37° de latitude ≈ 110,6 m
    assert tool.measure(tool.points).length == pytest.approx(110.6, abs=0.5)
