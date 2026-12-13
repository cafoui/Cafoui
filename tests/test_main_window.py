"""Tests de la fenêtre principale (exécutés sans écran, en mode offscreen)."""

import pytest
from qgis.core import QgsPointXY, QgsProject
from qgis.PyQt import sip
from qgis.PyQt.QtWidgets import QToolButton

from cafoui.core.project import benin_extent, geographic_crs
from cafoui.ui.main_window import MainWindow


@pytest.fixture
def window(qgis_app):
    # Un projet neuf pour chaque test : les tests restent indépendants.
    project = QgsProject()
    win = MainWindow(project)
    win.show()
    qgis_app.processEvents()
    yield win
    win.close()
    # On détruit la fenêtre avant le projet : sinon, en mourant, le projet
    # émettrait des signaux vers une fenêtre qui l'utilise encore.
    sip.delete(win)
    qgis_app.processEvents()


def test_ribbon_has_expected_tabs(window):
    assert window.ribbon.tab_titles() == [
        "Carte", "Insérer", "Analyse", "Imagerie", "Édition", "Mise en page", "Foncier", "Kpanlingan", "Aide",
    ]


def test_every_ribbon_tab_has_groups_and_actions(window):
    for index in range(window.ribbon.count()):
        tab = window.ribbon.tab_at(index)
        assert tab.groups(), window.ribbon.tabText(index)
        for group in tab.groups():
            assert group.actions_list(), group.title()


def test_assistant_action_opens_panel(window):
    group = window.ribbon.tab("assistant").groups()[0]
    assistant_action = group.actions_list()[0]
    assert assistant_action.text() == "Demander à Kpanlingan"
    assert assistant_action.isEnabled()
    assistant_action.trigger()
    assert window.assistant_panel.isVisibleTo(window)


def test_window_layout(window):
    assert window.canvas.parent() is window.centralWidget()
    assert window.menuWidget() is window.ribbon
    assert window.layers_panel.windowTitle() == "Contenu"
    assert window.layers_panel.isVisible()
    assert window.windowTitle() == "Sans titre — CGIS"


def test_canvas_starts_on_benin_in_default_crs(window):
    assert window.canvas.mapSettings().destinationCrs().authid() == "EPSG:32631"
    assert window.crs_button.text() == "SCR : EPSG:32631"
    # Cotonou (UTM 31N) doit être visible au démarrage.
    assert window.canvas.extent().contains(QgsPointXY(435_000, 704_000))


def test_pan_is_default_tool_and_tools_are_exclusive(window):
    assert window.canvas.mapTool() is window.tool_pan
    assert window.action_pan.isChecked()
    window.action_zoom_in.trigger()
    assert window.canvas.mapTool() is window.tool_zoom_in
    assert window.action_zoom_in.isChecked()
    assert not window.action_pan.isChecked()


def test_cursor_coordinates_in_status_bar(window):
    window.canvas.xyCoordinates.emit(QgsPointXY(432512.34, 1012345.81))
    assert window.coordinates_label.text() == "X : 432 512,3 m   Y : 1 012 345,8 m"


def test_scale_combo_follows_canvas_and_vice_versa(window, qgis_app):
    # Qt 6 : la taille définitive du canevas arrive un peu plus tard ; QGIS garde
    # alors l'étendue et l'échelle bouge légèrement. On laisse la fenêtre se poser.
    qgis_app.processEvents()
    window.canvas.zoomScale(50_000)
    qgis_app.processEvents()
    assert window.scale_combo.scale() == pytest.approx(window.canvas.scale(), abs=1)
    assert window.scale_combo.scale() == pytest.approx(50_000, rel=1e-2)

    window.scale_combo.setScale(25_000)
    qgis_app.processEvents()
    assert window.canvas.scale() == pytest.approx(25_000, rel=1e-3)


def test_change_crs_to_wgs84(window):
    window.set_crs(geographic_crs())
    assert window.canvas.mapSettings().destinationCrs().authid() == "EPSG:4326"
    assert window.crs_button.text() == "SCR : EPSG:4326"
    # L'étendue affichée a été reprojetée : on voit toujours le Bénin.
    assert window.canvas.extent().contains(QgsPointXY(2.42, 6.37))
    window.canvas.xyCoordinates.emit(QgsPointXY(2.4012, 6.3654))
    assert window.coordinates_label.text() == "Lon : 2,40120°   Lat : 6,36540°"


def test_zoom_history(window, qgis_app):
    assert not window.action_zoom_previous.isEnabled()
    window.canvas.zoomScale(10_000)
    qgis_app.processEvents()
    assert window.action_zoom_previous.isEnabled()
    window.action_zoom_previous.trigger()
    qgis_app.processEvents()
    assert window.action_zoom_next.isEnabled()


def test_new_project_resets_crs_and_extent(window):
    window.set_crs(geographic_crs())
    window.canvas.zoomScale(5_000)
    window.action_new_project.trigger()
    assert window.project.crs().authid() == "EPSG:32631"
    assert window.canvas.extent().contains(benin_extent().center())


def test_contents_panel_can_be_hidden(window):
    window.action_show_contents.trigger()
    assert not window.layers_panel.isVisible()
    window.action_show_contents.trigger()
    assert window.layers_panel.isVisible()


def test_ribbon_labels_are_never_cut(window, qgis_app):
    """Fenêtre étroite : les boutons gardent leur largeur et l'onglet défile."""
    window.resize(700, 500)
    window.ribbon.show_tab("map")
    qgis_app.processEvents()
    tab = window.ribbon.tab("map")
    for group in tab.groups():
        for button in group.findChildren(QToolButton):
            assert button.width() >= button.sizeHint().width(), button.text()
    scroll = window.ribbon.currentWidget()
    assert scroll.horizontalScrollBar().maximum() > 0
    assert window.ribbon.height() < 200
    window.resize(tab.minimumSizeHint().width() + 40, 500)
    qgis_app.processEvents()
    assert scroll.horizontalScrollBar().maximum() == 0


def test_every_tab_fits_a_laptop_screen(qgis_app):
    """Avec la police de Windows (9 points), chaque onglet tient sur 1366 pixels."""
    from cafoui import translations

    font = qgis_app.font()
    small = qgis_app.font()
    small.setPointSize(9)
    qgis_app.setFont(small)
    try:
        for language in ("fr", "en"):
            translator = translations.install(qgis_app, language)
            try:
                win = MainWindow(QgsProject())
                win.resize(1366, 700)
                win.show()
                qgis_app.processEvents()
                for index in range(win.ribbon.count()):
                    width = win.ribbon.tab_at(index).minimumSizeHint().width()
                    assert width <= 1360, (language, win.ribbon.tabText(index), width)
                win.close()
                sip.delete(win)
                qgis_app.processEvents()
            finally:
                if translator is not None:
                    qgis_app.removeTranslator(translator)
    finally:
        qgis_app.setFont(font)
