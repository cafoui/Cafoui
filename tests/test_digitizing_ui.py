"""Tests de l'interface du module 12 : nouvelle couche et édition des géométries."""

import pytest
from qgis.core import Qgis, QgsProject, QgsRectangle
from qgis.gui import QgsMapMouseEvent
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEvent, QPoint, Qt

from cafoui.core.new_layer import FieldSpec
from cafoui.ui.main_window import MainWindow
from cafoui.ui.new_layer_dialog import NewLayerDialog


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    win.resize(1000, 700)
    win.show()
    qgis_app.processEvents()
    yield win
    win.ask_save_changes = lambda layers: "discard"
    win.controller.ask_save_changes = lambda layers: "discard"
    for layer in win.editing_layers():
        layer.rollBack()
    win.close()
    sip.delete(win)
    qgis_app.processEvents()


def messages(window) -> list:
    return [item.text() for item in window.message_bar.items()]


# ----------------------------------------------------------------------
# 12a : nouvelle couche
# ----------------------------------------------------------------------
def test_new_layer_dialog_defaults_and_checks(qgis_app, tmp_path):
    dialog = NewLayerDialog(str(tmp_path))
    assert dialog.geometry_combo.currentData() == "polygon"
    assert dialog.crs_combo.authid() == "EPSG:32631"
    assert dialog.values()["fields"] == [FieldSpec("nom", "text")]
    dialog.name_edit.setText("routes")
    assert dialog.values()["path"] == str(tmp_path / "routes.gpkg")   # le fichier suit le nom
    dialog.path_edit.setText(str(tmp_path / "terrain.gpkg"))
    dialog.path_edit.textEdited.emit("x")
    dialog.name_edit.setText("pistes")
    assert dialog.values()["path"] == str(tmp_path / "terrain.gpkg")  # choix gardé
    assert dialog.error() == ""
    dialog.add_field_row("nom", "integer")
    assert "deux fois" in dialog.error()
    dialog.remove_button.click()          # aucune ligne choisie : rien ne change
    dialog.fields_table.selectRow(1)
    dialog.remove_selected_row()
    dialog.add_field_row("")              # ligne vide : ignorée
    assert dialog.error() == "" and len(dialog.fields()) == 1
    dialog.name_edit.setText("")
    assert "nom à la couche" in dialog.error()
    dialog.accept()
    assert dialog.result() == 0 and "nom à la couche" in dialog.error_label.text()


def test_new_layer_from_ribbon(window, tmp_path, monkeypatch):
    path = str(tmp_path / "bornes.gpkg")
    monkeypatch.setattr(window, "ask_new_layer", lambda: {
        "name": "bornes", "geometry": "point", "crs_authid": "EPSG:32631", "path": path,
        "fields": [FieldSpec("borne"), FieldSpec("ordre", "integer")]})
    window.action_new_layer.trigger()
    layer = window.current_vector_layer()
    assert layer is not None and layer.name() == "bornes"
    assert layer.geometryType() == Qgis.GeometryType.Point and layer.isEditable()
    assert layer.fields().names() == ["fid", "borne", "ordre"]
    assert window.action_toggle_editing.isChecked()
    assert any("prête à être dessinée" in text for text in messages(window))


def test_new_layer_error_is_shown(window, tmp_path, monkeypatch):
    monkeypatch.setattr(window, "ask_new_layer", lambda: {
        "name": "x", "geometry": "point", "crs_authid": "EPSG:32631",
        "path": str(tmp_path / "absent" / "x.gpkg"), "fields": []})
    assert window.new_layer() is None
    assert window.project.count() == 0
    assert any("dossier n'existe pas" in text for text in messages(window))
    monkeypatch.setattr(window, "ask_new_layer", lambda: None)
    assert window.new_layer() is None


# ----------------------------------------------------------------------
# 12b : dessiner
# ----------------------------------------------------------------------
def click(window, x, y, button=Qt.MouseButton.LeftButton):
    """Clic sur la carte au point (x, y) en coordonnées de la carte."""
    pixel = window.canvas.getCoordinateTransform().transform(x, y)
    point = QPoint(round(pixel.x()), round(pixel.y()))
    tool = window.canvas.mapTool()
    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        event = QgsMapMouseEvent(window.canvas, kind, point, button, button,
                                 Qt.KeyboardModifier.NoModifier)
        if kind == QEvent.Type.MouseButtonPress:
            tool.canvasPressEvent(event)
        else:
            tool.canvasReleaseEvent(event)


def new_layer(window, tmp_path, monkeypatch, geometry, fields=("nom",)):
    monkeypatch.setattr(window, "ask_new_layer", lambda: {
        "name": geometry, "geometry": geometry, "crs_authid": "EPSG:32631",
        "path": str(tmp_path / f"{geometry}.gpkg"),
        "fields": [FieldSpec(name) for name in fields]})
    layer = window.new_layer()
    window.canvas.setExtent(QgsRectangle(431000, 705000, 431200, 705140))
    window.canvas.refresh()
    return layer


def test_draw_polygon_with_attributes(window, tmp_path, monkeypatch):
    layer = new_layer(window, tmp_path, monkeypatch, "polygon")
    asked = []
    monkeypatch.setattr(window, "ask_feature_attributes",
                        lambda lay: asked.append(lay.name()) or {"nom": "Lot A"})
    window.action_draw.trigger()
    assert window.canvas.mapTool() is window.tool_draw and window.action_draw.isChecked()
    for x, y in ((431020, 705020), (431100, 705020), (431100, 705100), (431020, 705100)):
        click(window, x, y)
    click(window, 431020, 705100, Qt.MouseButton.RightButton)   # clic droit : terminer
    assert asked == ["polygon"] and layer.featureCount() == 1
    feature = next(layer.getFeatures())
    assert feature["nom"] == "Lot A"
    assert feature.geometry().area() == pytest.approx(6400, rel=0.05)
    assert any("Entité ajoutée" in text for text in messages(window))
    layer.undoStack().undo()
    assert layer.featureCount() == 0


def test_draw_line_and_point(window, tmp_path, monkeypatch):
    monkeypatch.setattr(window, "ask_feature_attributes", lambda lay: {"nom": "x"})
    road = new_layer(window, tmp_path, monkeypatch, "line")
    window.action_draw.trigger()
    click(window, 431020, 705020)
    click(window, 431150, 705090)
    click(window, 431150, 705090, Qt.MouseButton.RightButton)
    assert road.featureCount() == 1
    assert next(road.getFeatures()).geometry().length() == pytest.approx(147.6, rel=0.05)

    marker = new_layer(window, tmp_path, monkeypatch, "point")
    # L'outil suit la nouvelle couche courante : un clic suffit pour un point.
    assert window.canvas.mapTool() is window.tool_draw
    click(window, 431050, 705050)
    assert marker.featureCount() == 1 and road.featureCount() == 1


def test_cancelled_form_adds_nothing(window, tmp_path, monkeypatch):
    marker = new_layer(window, tmp_path, monkeypatch, "point")
    monkeypatch.setattr(window, "ask_feature_attributes", lambda lay: None)
    window.action_draw.trigger()
    click(window, 431050, 705050)
    assert marker.featureCount() == 0
    assert any("non ajoutée" in text for text in messages(window))


def test_draw_needs_a_drawable_layer(window):
    window.action_draw.trigger()
    assert window.canvas.mapTool() is window.tool_pan
    assert any("Choisissez d'abord une couche" in text for text in messages(window))


def test_attribute_form(qgis_app, tmp_path):
    from qgis.core import QgsVectorLayer

    from cafoui.core.new_layer import create_layer
    from cafoui.ui.digitizing import AttributeFormDialog

    source = create_layer(str(tmp_path / "f.gpkg"), "point",
                          [FieldSpec("nom"), FieldSpec("niveaux", "integer")])
    dialog = AttributeFormDialog(QgsVectorLayer(source, "f", "ogr"))
    assert list(dialog.editors) == ["nom", "niveaux"]
    dialog.editors["nom"].setText("École")
    dialog.editors["niveaux"].setText("deux")
    dialog.accept()
    assert dialog.result() == 0 and "pas un nombre" in dialog.error_label.text()
    dialog.editors["niveaux"].setText("2")
    assert dialog.values() == {"nom": "École", "niveaux": 2}


# ----------------------------------------------------------------------
# 12c : modifier ; 12d : accrochage
# ----------------------------------------------------------------------
def mouse(window, kind, x, y, button=Qt.MouseButton.LeftButton):
    pixel = window.canvas.getCoordinateTransform().transform(x, y)
    point = QPoint(round(pixel.x()), round(pixel.y()))
    buttons = Qt.MouseButton.NoButton if kind == "release" else button
    qt_kind = {"press": QEvent.Type.MouseButtonPress, "move": QEvent.Type.MouseMove,
               "release": QEvent.Type.MouseButtonRelease}[kind]
    event = QgsMapMouseEvent(window.canvas, qt_kind, point, button, buttons,
                             Qt.KeyboardModifier.NoModifier)
    tool = window.canvas.mapTool()
    {"press": tool.canvasPressEvent, "move": tool.canvasMoveEvent,
     "release": tool.canvasReleaseEvent}[kind](event)


def drag(window, start, end):
    mouse(window, "press", *start)
    mouse(window, "move", (start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
    mouse(window, "move", *end)
    mouse(window, "release", *end)


def plots_layer(window, tmp_path, monkeypatch):
    """Couche de polygones avec deux carrés de 40 m : A à gauche, B à droite."""
    layer = new_layer(window, tmp_path, monkeypatch, "polygon")
    from qgis.core import QgsGeometry

    from cafoui.core.digitizing import add_drawn_feature
    for name, x in (("A", 431020), ("B", 431120)):
        add_drawn_feature(layer, QgsGeometry.fromWkt(
            f"POLYGON(({x} 705040, {x + 40} 705040, {x + 40} 705080, {x} 705080, {x} 705040))"),
            {"nom": name})
    return layer, {f["nom"]: f.id() for f in layer.getFeatures()}


def test_edit_actions_in_ribbon(window):
    tab = window.ribbon.tab("edit")
    names = [action.text() for group in tab.groups() for action in group.actions_list()]
    for text in ("Nouvelle couche", "Dessiner", "Sommets", "Déplacer l'entité", "Supprimer",
                 "Défaire", "Refaire"):
        assert text in names


def test_drag_vertex_then_undo(window, tmp_path, monkeypatch):
    layer, ids = plots_layer(window, tmp_path, monkeypatch)
    window.action_vertex.trigger()
    assert window.canvas.mapTool() is window.tool_vertex
    drag(window, (431060, 705080), (431080, 705100))      # coin haut droit de A
    geometry = layer.getFeature(ids["A"]).geometry()
    assert geometry.area() > 1600
    assert geometry.vertexAt(2).x() == pytest.approx(431080, abs=0.5)
    assert window.action_undo.isEnabled()
    window.action_undo.trigger()
    assert layer.getFeature(ids["A"]).geometry().area() == pytest.approx(1600)
    window.action_redo.trigger()
    assert layer.getFeature(ids["A"]).geometry().area() > 1600
    # Appui loin de tout sommet : un message, aucune modification.
    drag(window, (431100, 705000), (431110, 705010))
    assert any("Aucun sommet ici" in text for text in messages(window))


def test_drag_feature_and_escape(window, tmp_path, monkeypatch):
    layer, ids = plots_layer(window, tmp_path, monkeypatch)
    window.action_move_feature.trigger()
    drag(window, (431140, 705060), (431150, 705050))       # B : 10 m à droite, 10 m en bas
    box = layer.getFeature(ids["B"]).geometry().boundingBox()
    assert box.xMinimum() == pytest.approx(431130, abs=0.5)
    assert box.yMinimum() == pytest.approx(705030, abs=0.5)
    # Échap pendant le glissement : rien ne bouge.
    from qgis.PyQt.QtGui import QKeyEvent
    mouse(window, "press", 431040, 705060)
    mouse(window, "move", 431000, 705000)
    window.tool_move_feature.keyPressEvent(
        QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
    mouse(window, "release", 431000, 705000)
    assert layer.getFeature(ids["A"]).geometry().boundingBox().xMinimum() == 431020


def test_delete_selected_from_ribbon(window, tmp_path, monkeypatch):
    layer, ids = plots_layer(window, tmp_path, monkeypatch)
    window.action_delete_features.trigger()
    assert any("Aucune entité sélectionnée" in text for text in messages(window))
    layer.selectByIds([ids["A"]])
    window.action_delete_features.trigger()
    assert [f["nom"] for f in layer.getFeatures()] == ["B"]
    window.action_undo.trigger()
    assert layer.featureCount() == 2


def test_edit_tool_falls_back_and_follows_layers(window, tmp_path, monkeypatch):
    window.action_vertex.trigger()                         # aucune couche
    assert window.canvas.mapTool() is window.tool_pan
    layer, _ids = plots_layer(window, tmp_path, monkeypatch)
    window.action_move_feature.trigger()
    assert window.tool_move_feature.layer() is layer
    window.project.removeMapLayer(layer.id())              # la couche disparaît
    assert window.canvas.mapTool() is window.tool_pan


def test_snapping_button_and_snapped_drag(window, tmp_path, monkeypatch):
    layer, ids = plots_layer(window, tmp_path, monkeypatch)
    assert not window.snapping_button.isChecked()
    window.snapping_button.click()
    assert window.project.snappingConfig().enabled()
    window.canvas.snappingUtils().setCurrentLayer(layer)
    # Le coin haut droit de A est lâché à 1 m du coin haut gauche de B : il s'y colle.
    window.action_vertex.trigger()
    drag(window, (431060, 705080), (431119, 705081))
    corner = layer.getFeature(ids["A"]).geometry().vertexAt(2)
    assert (corner.x(), corner.y()) == (431120, 705080)
    window.snapping_button.click()
    assert not window.project.snappingConfig().enabled()
    # Le réglage du projet (ex. projet ouvert) met le bouton à jour.
    from cafoui.core.digitizing import set_snapping
    set_snapping(window.project, True)
    assert window.snapping_button.isChecked()
