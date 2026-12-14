"""Tests de l'interface du module 3 : table attributaire, sélection, modification, calculatrice."""


import pytest
from qgis.core import QgsProject, QgsVectorLayer
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QModelIndex, QPoint, Qt
from qgis.PyQt.QtWidgets import QLineEdit, QStyleOptionViewItem

from cafoui.core.attributes import start_editing
from cafoui.core.csv_xy import guess_params
from cafoui.ui import editing
from cafoui.ui.field_dialogs import (
    CalculationRequest,
    DeleteFieldsDialog,
    FieldCalculatorDialog,
)
from cafoui.ui.main_window import MainWindow
from tests import data_factory as factory


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    win.show()
    qgis_app.processEvents()
    yield win
    # Fermer les sessions ouvertes sans rien demander, puis détruire la fenêtre.
    for layer in win.editing_layers():
        layer.rollBack()
    sip.delete(win)
    qgis_app.processEvents()


@pytest.fixture
def parcels(window, tmp_path, qgis_app):
    """Couche de parcelles (GeoPackage temporaire) ajoutée et choisie dans Contenu."""
    source = factory.make_parcels(str(tmp_path))
    path = source.source().split("|")[0]
    layer = window.add_files([path])[0]
    window.layers_panel.view.setCurrentLayer(layer)
    qgis_app.processEvents()
    return layer


def reopen(layer) -> QgsVectorLayer:
    """Relit le fichier sur le disque (pour vérifier ce qui a vraiment été écrit)."""
    return QgsVectorLayer(layer.source(), "copie", "ogr")


def messages(window) -> list:
    return [item.text() for item in window.message_bar.items()]


def edit_cell(table, row: int, field_name: str, text: str) -> None:
    """Modifie une cellule comme le ferait l'utilisateur (via le délégué de la vue)."""
    model = table.filter_model
    column = table.layer.fields().indexOf(field_name)
    index = model.index(row, column)
    view = table.view
    # Qt 6 : itemDelegateForIndex() ; Qt 5 : itemDelegate(index).
    delegate = (view.itemDelegateForIndex(index) if hasattr(view, "itemDelegateForIndex")
                else view.itemDelegate(index))
    editor = delegate.createEditor(table.view.viewport(), QStyleOptionViewItem(), index)
    delegate.setEditorData(editor, index)
    line_edit = editor if isinstance(editor, QLineEdit) else editor.findChild(QLineEdit)
    line_edit.setText(text)
    delegate.setModelData(editor, model, index)


# ----------------------------------------------------------------------
# Ouverture et état des commandes
# ----------------------------------------------------------------------
def test_actions_follow_current_layer(window, parcels, tmp_path, qgis_app):
    assert window.action_open_table.isEnabled()
    window.add_files([factory.make_geotiff(str(tmp_path))])
    raster = window.project.mapLayersByName("altitude")[0]
    window.layers_panel.view.setCurrentLayer(raster)
    qgis_app.processEvents()
    # Un raster n'a pas de table attributaire.
    assert not window.action_open_table.isEnabled()
    assert not window.action_save_edits.isEnabled()


def test_open_table_once_per_layer(window, parcels):
    window.action_open_table.trigger()
    window.action_open_table.trigger()
    assert window.table_panel.isVisible()
    assert window.table_panel.tabs.count() == 1
    table = window.table_panel.tables()[0]
    assert table.displayed_count() == 4
    assert table.counter_label.text() == "0 sélectionnée(s) sur 4 — 4 affichée(s)"
    assert table.field_combo.currentText() == "nom"  # pas l'identifiant « fid »


def test_table_closes_when_layer_is_removed(window, parcels):
    window.open_attribute_table(parcels)
    window.project.removeMapLayer(parcels.id())
    assert window.table_panel.tabs.count() == 0


# ----------------------------------------------------------------------
# Tri, filtre, sélection
# ----------------------------------------------------------------------
def test_sort_by_column(window, parcels):
    table = window.open_attribute_table(parcels)
    column = parcels.fields().indexOf("code")
    table.view.sortByColumn(column, Qt.SortOrder.DescendingOrder)
    model = table.filter_model
    codes = [model.data(model.index(row, column), Qt.ItemDataRole.DisplayRole)
             for row in range(model.rowCount())]
    assert [int(code) for code in codes] == [4, 3, 2, 1]


def test_simple_and_expression_filters(window, parcels):
    table = window.open_attribute_table(parcels)
    table.field_combo.setCurrentText("valeur")
    table.operator_combo.setCurrentIndex(table.operator_combo.findData(">="))
    table.value_edit.setText("3,0")
    assert table.apply_simple_filter()
    assert table.displayed_count() == 3
    assert table.expression_edit.text() == '"valeur" >= 3'

    table.expression_edit.setText("\"nom\" ILIKE '%akp%'")
    assert table.apply_expression_filter()
    assert table.displayed_count() == 1

    # Une expression fausse ne change rien et affiche un message.
    table.expression_edit.setText('"absent" = 1')
    assert not table.apply_expression_filter()
    assert table.displayed_count() == 1
    assert any("inconnu" in text for text in messages(window))

    table.clear_filter()
    assert table.displayed_count() == 4


def test_selection_is_shared_with_map(window, parcels):
    table = window.open_attribute_table(parcels)
    table.view.selectRow(0)
    assert parcels.selectedFeatureCount() == 1
    parcels.selectByExpression('"code" >= 2')
    assert table.counter_label.text().startswith("3 sélectionnée(s)")
    table.display_combo.setCurrentIndex(table.display_combo.findData("selected"))
    assert table.displayed_count() == 3


def test_select_tool_rectangle_and_modifiers(window, parcels, qgis_app):
    window.action_select.trigger()
    assert window.canvas.mapTool() is window.tool_select
    canvas = window.canvas
    canvas.setExtent(parcels.extent())
    qgis_app.processEvents()
    to_pixel = canvas.getCoordinateTransform().transform
    # Rectangle autour de toute l'étendue : les 4 parcelles.
    start = to_pixel(parcels.extent().xMinimum() - 50, parcels.extent().yMaximum() + 50)
    end = to_pixel(parcels.extent().xMaximum() + 50, parcels.extent().yMinimum() - 50)
    assert window.tool_select.select_between(QPoint(int(start.x()), int(start.y())),
                                             QPoint(int(end.x()), int(end.y()))) == 4
    # Clic + Ctrl au centre de L'Akpakpa : retirée de la sélection.
    center = to_pixel(435_500, 704_500)
    point = QPoint(int(center.x()), int(center.y()))
    assert window.tool_select.select_between(point, point, "remove") == 3
    assert window.tool_select.mode_from_modifiers(Qt.KeyboardModifier.ShiftModifier) == "add"


def test_select_tool_without_layer(window, qgis_app):
    window.tool_select.select_between(QPoint(1, 1), QPoint(50, 50))
    assert any("couche vecteur" in text for text in messages(window))


# ----------------------------------------------------------------------
# Session de modification
# ----------------------------------------------------------------------
def test_edit_cell_save_and_reopen(window, parcels):
    table = window.open_attribute_table(parcels)
    window.action_toggle_editing.trigger()
    assert parcels.isEditable()
    assert table.action_edit.isChecked() and window.action_save_edits.isEnabled()
    row_of_code_1 = next(r for r in range(4)
                         if table.filter_model.data(table.filter_model.index(r, 2),
                                                    Qt.ItemDataRole.DisplayRole) == "1")
    edit_cell(table, row_of_code_1, "nom", "Akpakpa Dodomè")
    assert table.action_undo.isEnabled()
    # Rien n'est encore écrit dans le fichier.
    assert "Akpakpa Dodomè" not in [f["nom"] for f in reopen(parcels).getFeatures()]
    window.action_save_edits.trigger()
    assert "Akpakpa Dodomè" in [f["nom"] for f in reopen(parcels).getFeatures()]
    assert any("enregistrées" in text for text in messages(window))


def test_undo_and_discard(window, parcels, monkeypatch):
    table = window.open_attribute_table(parcels)
    window.controller.run_calculation(parcels, CalculationRequest('"code" * 10', False, "code"))
    assert sorted(f["code"] for f in parcels.getFeatures()) == [10, 20, 30, 40]
    table.action_undo.trigger()
    assert sorted(f["code"] for f in parcels.getFeatures()) == [1, 2, 3, 4]
    table.action_redo.trigger()
    assert sorted(f["code"] for f in parcels.getFeatures()) == [10, 20, 30, 40]

    monkeypatch.setattr(window.controller, "ask_confirm_discard", lambda layer: True)
    window.action_discard_edits.trigger()
    assert sorted(f["code"] for f in parcels.getFeatures()) == [1, 2, 3, 4]
    assert sorted(f["code"] for f in reopen(parcels).getFeatures()) == [1, 2, 3, 4]
    # La table affiche bien les valeurs d'origine (pas celles gardées en cache).
    model, column = table.filter_model, parcels.fields().indexOf("code")
    shown = sorted(int(model.data(model.index(row, column), Qt.ItemDataRole.DisplayRole)) for row in range(model.rowCount()))
    assert shown == [1, 2, 3, 4]

    # Entité supprimée puis modifications abandonnées : la ligne revient dans la table.
    start_editing(parcels)
    assert parcels.deleteFeature(next(parcels.getFeatures()).id())
    assert model.rowCount() == 3
    window.action_discard_edits.trigger()
    assert model.rowCount() == 4 and parcels.featureCount() == 4


def test_read_only_layer_message(window, tmp_path, monkeypatch):
    path = factory.make_csv(str(tmp_path), "p.csv", "nom;x;y\nA;2,4;6,4\n")
    monkeypatch.setattr(window, "ask_csv_params", guess_params)
    layer = window.add_files([path])[0]
    window.controller.toggle_editing(layer)
    assert not layer.isEditable()
    assert any("ne peut pas être modifiée" in text for text in messages(window))


@pytest.mark.parametrize("answer", [editing.CANCEL, editing.DISCARD, editing.SAVE])
def test_new_project_with_pending_changes(window, parcels, monkeypatch, answer):
    window.controller.run_calculation(parcels, CalculationRequest("'x'", False, "nom"))
    asked = []
    monkeypatch.setattr(window.controller, "ask_save_changes",
                        lambda layers: asked.append([l.name() for l in layers]) or answer)
    source = parcels.source()  # la couche est détruite par « Nouveau projet »
    saved_names = lambda: {f["nom"] for f in QgsVectorLayer(source, "copie", "ogr").getFeatures()}

    result = window.new_project()
    assert asked == [["parcelles"]]
    if answer == editing.CANCEL:
        assert result is False and window.project.count() == 1 and parcels.isEditable()
    elif answer == editing.DISCARD:
        assert result is True and window.project.count() == 0
        assert saved_names() == {"L'Akpakpa", "Fidjrossè", "100%_bio", "Ganhi"}
    else:
        assert result is True and window.project.count() == 0
        assert saved_names() == {"x"}


def test_close_window_and_tab_ask_when_pending(window, parcels, monkeypatch):
    window.open_attribute_table(parcels)
    window.controller.run_calculation(parcels, CalculationRequest("'x'", False, "nom"))
    monkeypatch.setattr(window.controller, "ask_save_changes", lambda layers: editing.CANCEL)
    assert not window.close()           # la fenêtre reste ouverte
    assert not window.table_panel.close_tab(0)
    assert window.table_panel.tabs.count() == 1
    window.layers_panel.view.setCurrentLayer(parcels)
    window.layers_panel.remove_selected_layers()
    assert window.project.count() == 1  # couche conservée


# ----------------------------------------------------------------------
# Champs et calculatrice
# ----------------------------------------------------------------------
def test_add_field_then_calculate_area(window, parcels, monkeypatch):
    table = window.open_attribute_table(parcels)
    request = CalculationRequest(
        expression="$area / 10000", only_selected=False,
        new_field={"name": "surf_ha", "type_key": "decimal", "length": 20, "precision": 2},
    )
    result = window.controller.run_calculation(parcels, request)
    assert result.updated == 4
    # La nouvelle colonne apparaît dans la table et dans la liste du filtre.
    assert "surf_ha" in [table.filter_model.headerData(i, Qt.Orientation.Horizontal,
                                                       Qt.ItemDataRole.DisplayRole)
                         for i in range(table.filter_model.columnCount(QModelIndex()))]
    assert table.field_combo.findText("surf_ha") >= 0
    window.action_save_edits.trigger()
    values = {f["nom"]: f["surf_ha"] for f in reopen(parcels).getFeatures()}
    assert values["L'Akpakpa"] == pytest.approx(100, rel=0.005)


def test_add_and_delete_fields_through_dialogs(window, parcels, monkeypatch):
    monkeypatch.setattr(window.controller, "ask_add_field", lambda layer: {
        "name": "statut", "type_key": "text", "length": 50, "precision": 0})
    window.action_add_field.trigger()
    assert "statut" in parcels.fields().names()

    monkeypatch.setattr(window.controller, "ask_delete_fields", lambda layer: ["valeur", "statut"])
    window.action_delete_fields.trigger()
    window.action_save_edits.trigger()
    assert reopen(parcels).fields().names() == ["fid", "nom", "code"]


def test_delete_dialog_protects_identifier(window, parcels):
    dialog = DeleteFieldsDialog(parcels)
    fid_item = dialog.list_widget.item(0)
    assert fid_item.text() == "fid"
    assert not (fid_item.flags() & Qt.ItemFlag.ItemIsEnabled)


def test_calculator_dialog(window, parcels):
    parcels.selectByExpression('"code" = 1')
    dialog = FieldCalculatorDialog(parcels)
    ok = dialog.buttons.button(dialog.buttons.StandardButton.Ok)
    assert not ok.isEnabled()                      # expression vide
    assert dialog.only_selected_check.isChecked()  # une sélection existe

    shortcuts = [dialog.shortcuts_combo.itemText(i) for i in range(dialog.shortcuts_combo.count())]
    assert "Superficie (ha)" in shortcuts
    dialog._on_shortcut(shortcuts.index("Superficie (ha)"))
    assert dialog.expression_widget.expression() == "$area / 10000"
    assert ok.isEnabled()
    assert "aperçu" in dialog.expression_widget.status_label.text()

    # Même si le nom est saisi d'abord, un raccourci géométrique donne un champ décimal.
    dialog.definition.type_combo.setCurrentIndex(dialog.definition.type_combo.findData("text"))
    dialog.definition.name_edit.setText("surface")
    dialog._on_shortcut(shortcuts.index("Superficie (ha)"))
    request = dialog.request()
    assert request.new_field["name"] == "surface" and request.new_field["type_key"] == "decimal"
    assert request.only_selected

    dialog.definition.name_edit.setText("nom")  # déjà pris
    dialog.accept()
    assert "existe déjà" in dialog.definition.error_label.text()

    dialog.update_radio.setChecked(True)
    dialog.existing_combo.setCurrentText("valeur")
    assert dialog.request().target_field == "valeur" and dialog.request().new_field is None


def test_select_by_expression_through_ribbon(window, parcels, monkeypatch):
    monkeypatch.setattr(window.controller, "ask_select_expression",
                        lambda layer: ('"code" > 2', "new"))
    window.action_select_expression.trigger()
    assert parcels.selectedFeatureCount() == 2
    window.action_clear_selection.trigger()
    assert parcels.selectedFeatureCount() == 0
