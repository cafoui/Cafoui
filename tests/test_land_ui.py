"""Tests de l'interface du module 7b : onglet Foncier, saisie de parcelle, fiche, contrôle."""

import os

import pytest
from qgis.core import QgsProject
from qgis.PyQt import sip
from qgis.PyQt.QtWidgets import QApplication

from cafoui.core.geoprocessing import is_temporary_result
from cafoui.ui.main_window import MainWindow
from cafoui.ui.parcel_dialog import ParcelDialog

TEXT = "B1\t431250,5\t705120,3\nB2\t431280,5\t705120,3\nB3\t431280,5\t705160,3\nB4\t431250,5\t705160,3"
SHIFTED = "B1 431270.5 705140.3\nB2 431300.5 705140.3\nB3 431300.5 705180.3\nB4 431270.5 705180.3"


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    win.show()
    qgis_app.processEvents()
    yield win
    win.ask_lose_temporary = lambda layers: True
    sip.delete(win)
    qgis_app.processEvents()


def filled_dialog(window, text, number):
    dialog = ParcelDialog(window._parcel_numbers(), number, window)
    assert dialog.set_text(text)
    return dialog


def test_land_tab(window):
    tab = window.ribbon.tab("land")
    labels = [a.text() for g in tab.groups() for a in g.actions_list()]
    assert labels == ["Nouvelle parcelle", "Fiche parcellaire", "Registre", "Toutes les fiches",
                      "Chevauchements"]


def test_parcel_dialog_preview(window):
    dialog = ParcelDialog(["P-001"], "P-002", window)
    assert not dialog.ok_button.isEnabled()
    assert "au moins 3 bornes" in dialog.summary_label.text()
    QApplication.clipboard().setText(TEXT)
    assert dialog.paste()
    assert dialog.table.rowCount() == 4
    assert dialog.table.item(0, 1).text() == "431 250,500"
    assert "Surface : 12 a 00 ca (1 200,00 m²)" in dialog.summary_label.text()
    assert "Commune : Cotonou (Littoral)" in dialog.summary_label.text()
    assert dialog.ok_button.isEnabled()
    dialog.number_edit.setText("P-001")
    assert "existe déjà" in dialog.summary_label.text() and not dialog.ok_button.isEnabled()
    dialog.number_edit.setText("P-002")
    dialog.table.item(2, 2).setText("abc")
    assert "Borne B3 : coordonnées manquantes" in dialog.summary_label.text()
    dialog.table.item(2, 2).setText("705160,3")
    dialog.table.selectRow(3)
    dialog.remove_rows()
    assert dialog.table.rowCount() == 3 and "6 a 00 ca" in dialog.summary_label.text()
    dialog.add_row()
    assert dialog.table.item(3, 0).text() == "B4"
    dialog.deleteLater()


def test_import_markers_file(window, tmp_path, monkeypatch):
    path = tmp_path / "bornes.csv"
    path.write_text("Borne;X;Y\n" + TEXT.replace("\t", ";"), encoding="latin-1")
    dialog = ParcelDialog([], "P-001", window)
    monkeypatch.setattr(dialog, "ask_import_path", lambda: str(path))
    assert dialog.import_file()
    assert dialog.table.rowCount() == 4 and dialog.ok_button.isEnabled()
    dialog.deleteLater()


def test_new_parcel_sheet_and_overlaps(window, tmp_path, monkeypatch):
    assert window.new_parcel(filled_dialog(window, TEXT, "P-001"))
    parcels, markers = window.land_layers()
    assert parcels.name() == "Parcelles" and markers.featureCount() == 4
    assert is_temporary_result(parcels) and is_temporary_result(markers)
    assert window.canvas.extent().contains(parcels.extent())
    assert window._parcel_numbers() == ["P-001"]
    # Pas de chevauchement avec une seule parcelle.
    assert window.check_overlaps(parcels) == []
    assert window.new_parcel(filled_dialog(window, SHIFTED, "P-002"))
    assert len(window.project.mapLayers()) == 2          # mêmes couches réutilisées
    window.layers_panel.view.setCurrentLayer(parcels)
    overlaps = window.check_overlaps()
    assert len(overlaps) == 1 and overlaps[0].area == pytest.approx(200)
    conflict = window.project.mapLayersByName("Chevauchements — Parcelles")
    assert len(conflict) == 1 and is_temporary_result(conflict[0])

    monkeypatch.setattr(window, "ask_parcel_number", lambda numbers: numbers[-1])
    monkeypatch.setattr(window, "ask_sheet_path", lambda suggested: str(tmp_path / suggested))
    path = window.export_parcel_sheet()
    assert path.endswith("fiche_parcelle_P-002.pdf") and os.path.exists(path)
    assert window.project.layoutManager().layoutByName("Fiche parcelle P-002") is not None


def test_register_and_all_sheets(window, tmp_path):
    import re

    assert window.new_parcel(filled_dialog(window, TEXT, "P-10"))
    assert window.new_parcel(filled_dialog(window, SHIFTED, "P-2"))
    register = window.export_parcel_register(str(tmp_path / "registre.csv"))
    with open(register, encoding="utf-8-sig") as handle:
        lines = handle.read().splitlines()
    assert lines[0].startswith("N°;Propriétaire;Commune")
    assert [line.split(";")[0] for line in lines[1:]] == ["P-2", "P-10"]
    assert lines[1].split(";")[4] == "1200,0"
    assert window.export_parcel_register(str(tmp_path / "registre.xlsx")).endswith(".xlsx")

    # Toutes les fiches, puis seulement la sélection.
    pdf = window.export_all_parcel_sheets(str(tmp_path / "fiches.pdf"))
    with open(pdf, "rb") as handle:
        assert len(re.findall(rb"/Type\s*/Page[^s]", handle.read())) == 2
    parcels, _markers = window.land_layers()
    parcels.selectByExpression("\"numero\" = 'P-10'")
    assert window._parcel_numbers_to_print(parcels) == ["P-10"]
    texts = [item.text() for item in window.message_bar.items()]
    assert any("2 fiche(s)" in t for t in texts)


def test_land_actions_without_parcels(window):
    assert window.export_parcel_register() == ""
    assert window.export_all_parcel_sheets() == ""
    assert window.export_parcel_sheet() == ""
    assert window.check_overlaps() == []
    texts = [item.text() for item in window.message_bar.items()]
    assert any("Aucune parcelle" in t for t in texts)
    assert any("Choisissez une couche" in t for t in texts)
