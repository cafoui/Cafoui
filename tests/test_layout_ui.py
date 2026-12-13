"""Tests de l'interface du module 5 : fenêtre de mise en page, ruban, export."""

import os

import pytest
from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsRectangle
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEventLoop, QTimer

from cafoui.core.layers import LoadedLayer
from cafoui.layout import composer
from cafoui.ui.layout_dialog import EXTENT_ALL, EXTENT_CANVAS, EXTENT_LAYER_PREFIX, EXTENT_SAVED
from cafoui.ui.main_window import MainWindow
from tests import data_factory as factory


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    win.show()
    layer = factory.memory_parcels()
    win.add_loaded_layers([LoadedLayer(layer)])
    qgis_app.processEvents()
    yield win
    win.close_layout_dialog()
    sip.delete(win)
    qgis_app.processEvents()


def wait(ms: int = 400) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def messages(window) -> list:
    return [item.text() for item in window.message_bar.items()]


def test_layout_ribbon_is_enabled(window):
    labels = [(a.text(), a.isEnabled()) for g in window.ribbon.tab("layout").groups()
              for a in g.actions_list()]
    assert labels == [("Nouvelle mise en page", True), ("Mises en page du projet", True),
                      ("PDF", True), ("PNG", True), ("Paquet du projet", True)]


def test_new_layout_opens_dialog_with_preview(window):
    window.action_new_layout.trigger()
    dialog = window.layout_dialog
    assert dialog.isVisible()
    assert dialog.name_edit.text() == "Mise en page 1"
    assert dialog.view.currentLayout() is dialog.layout
    assert composer.layout_map(dialog.layout) is not None
    assert dialog.legend_check.isChecked() and dialog.info_check.isChecked()
    assert dialog.size_label.text() == "Image PNG : 3 507 × 2 480 pixels"
    assert dialog.warning_label.isHidden()

    # Une seule fenêtre de mise en page à la fois.
    window.new_layout()
    assert window.layout_dialog is not dialog


def test_form_changes_update_preview_after_delay(window):
    dialog = window.new_layout()
    dialog.title_edit.setText("Parcelles d'Abomey")
    assert dialog._timer.isActive()
    wait()
    assert dialog.layout.itemById("titre").text() == "Parcelles d'Abomey"

    dialog.legend_check.setChecked(False)
    dialog.orientation_combo.setCurrentIndex(dialog.orientation_combo.findData("portrait"))
    dialog.refresh_preview()
    assert dialog.layout.itemById("legende") is None
    page = dialog.layout.pageCollection().page(0).pageSize()
    assert (page.width(), page.height()) == (210, 297)


def test_info_fields_follow_checkbox(window):
    dialog = window.new_layout()
    dialog.info_check.setChecked(False)
    assert not dialog.info_box.isEnabled()
    dialog.info_check.setChecked(True)
    dialog.author_edit.setText("Service foncier")
    dialog.refresh_preview()
    assert "Auteur : Service foncier" in dialog.layout.itemById("cartouche").text()


def test_extent_follows_canvas(window):
    dialog = window.new_layout()
    assert dialog.extent_combo.currentData() == EXTENT_CANVAS
    window.canvas.setExtent(QgsRectangle(434_000, 703_000, 437_000, 706_000))
    wait()
    center = composer.layout_map(dialog.layout).extent().center()
    assert center.x() == pytest.approx(435_500, abs=1)
    assert center.y() == pytest.approx(704_500, abs=1)


def test_extent_choices_and_fixed_scale(window):
    dialog = window.new_layout()
    choices = [dialog.extent_combo.itemData(i) for i in range(dialog.extent_combo.count())]
    parcels = window.project.mapLayersByName("parcelles")[0]
    assert choices == [EXTENT_CANVAS, EXTENT_ALL, EXTENT_LAYER_PREFIX + parcels.id()]

    dialog.extent_combo.setCurrentIndex(2)
    dialog.fixed_scale_check.setChecked(True)
    assert dialog.scale_widget.isEnabled()
    dialog.scale_widget.setScale(50_000)
    dialog.refresh_preview()
    map_item = composer.layout_map(dialog.layout)
    assert map_item.scale() == pytest.approx(50_000)
    assert map_item.extent().contains(parcels.extent().center())


def test_warnings_and_image_size(window):
    window.set_crs(QgsCoordinateReferenceSystem("EPSG:4326"))
    dialog = window.new_layout()
    assert not dialog.warning_label.isHidden()
    assert "degrés" in dialog.warning_label.text()
    dialog.paper_combo.setCurrentIndex(dialog.paper_combo.findData("A3"))
    dialog.dpi_combo.setCurrentIndex(dialog.dpi_combo.findData(600))
    assert dialog.size_label.text() == "Image PNG : 9 921 × 7 015 pixels"
    assert "très grande" in dialog.warning_label.text()


def test_export_pdf_and_png(window, tmp_path, monkeypatch):
    dialog = window.new_layout()
    dialog.title_edit.setText("Carte / test")
    assert dialog.default_file_name() == "Carte _ test"
    monkeypatch.setattr(dialog, "ask_save_path", lambda kind: str(tmp_path / f"carte.{kind}"))
    pdf = dialog.export_pdf_interactive()
    assert pdf == str(tmp_path / "carte.pdf") and os.path.getsize(pdf) > 1000
    # Le titre modifié juste avant l'export est bien pris en compte.
    assert dialog.layout.itemById("titre").text() == "Carte / test"

    dialog.dpi_combo.setCurrentIndex(dialog.dpi_combo.findData(150))
    png = dialog.export_png_interactive()
    assert os.path.exists(png)
    assert any("Carte exportée" in text for text in messages(window))


def test_export_cancel_and_error(window, tmp_path, monkeypatch):
    dialog = window.new_layout()
    monkeypatch.setattr(dialog, "ask_save_path", lambda kind: "")
    assert dialog.export_pdf_interactive() == ""

    blocker = tmp_path / "fichier.txt"
    blocker.write_text("x")
    errors = []
    monkeypatch.setattr(dialog, "ask_save_path", lambda kind: str(blocker / "carte.pdf"))
    monkeypatch.setattr(dialog, "show_error", errors.append)
    assert dialog.export_pdf_interactive() == ""
    assert "Impossible d'écrire" in errors[0]


def test_ribbon_export_opens_layout_when_needed(window, tmp_path, monkeypatch):
    monkeypatch.setattr("cafoui.ui.layout_dialog.LayoutDialog.ask_save_path",
                        lambda self, kind: str(tmp_path / f"rapide.{kind}"))
    assert window.layout_dialog is None
    window.action_export_pdf.trigger()
    assert window.layout_dialog is not None
    assert os.path.exists(tmp_path / "rapide.pdf")


def test_save_and_reopen_layout(window, monkeypatch):
    window.open_layout()
    assert any("Aucune mise en page" in text for text in messages(window))

    dialog = window.new_layout()
    dialog.title_edit.setText("Parcelles")
    dialog.fixed_scale_check.setChecked(True)
    dialog.scale_widget.setScale(10_000)
    assert dialog.save_to_project()
    assert composer.saved_layout_names(window.project) == ["Mise en page 1"]
    assert window.project.isDirty()
    # Enregistrer à nouveau la même mise en page ne demande pas de confirmation.
    assert dialog.save_to_project()

    # Une autre mise en page du même nom : confirmation demandée.
    other = window.new_layout()
    other.name_edit.setText("Mise en page 1")
    monkeypatch.setattr(other, "ask_overwrite", lambda name: False)
    assert not other.save_to_project()

    monkeypatch.setattr(window, "ask_layout_name", lambda names: names[0])
    reopened = window.open_layout()
    assert reopened.title_edit.text() == "Parcelles"
    assert reopened.fixed_scale_check.isChecked()
    assert reopened.extent_combo.currentData() == EXTENT_SAVED
    assert composer.layout_map(reopened.layout).scale() == pytest.approx(10_000)


def test_new_project_closes_layout(window):
    window.new_layout()
    assert window.new_project()
    assert window.layout_dialog is None


def test_atlas_in_dialog(window, tmp_path, monkeypatch):
    from cafoui.core.benin import load_boundaries

    communes = load_boundaries("communes")
    window.project.addMapLayer(communes)
    communes.selectByExpression("\"nom\" IN ('Parakou', 'Cotonou')")
    dialog = window.new_layout()
    assert not dialog.atlas_box.isChecked()
    dialog.atlas_box.setChecked(True)
    dialog.atlas_layer_combo.setCurrentIndex(dialog.atlas_layer_combo.findData(communes.id()))
    assert dialog.atlas_field_combo.currentText() == "nom"
    dialog.atlas_selected_check.setChecked(True)
    dialog.refresh_preview()
    assert composer.is_atlas(dialog.layout)
    assert dialog.atlas_label.text() == "2 page(s)"
    assert not dialog.extent_combo.isEnabled()
    assert dialog.layout.itemById("sous_titre").currentText() == "Cotonou"

    monkeypatch.setattr(dialog, "ask_save_path", lambda kind: str(tmp_path / "atlas.pdf"))
    assert dialog.export_pdf_interactive() == str(tmp_path / "atlas.pdf")
    assert any("2 pages" in text for text in messages(window))

    # Les réglages de l'atlas reviennent avec une mise en page enregistrée.
    settings = dialog.settings()
    dialog.set_settings(settings)
    assert dialog.atlas_box.isChecked() and dialog.atlas_selected_check.isChecked()
