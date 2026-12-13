"""Tests de l'interface : ouvrir et enregistrer un projet."""

import os
import shutil

import pytest
from qgis.core import QgsProject, QgsRectangle
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEventLoop, QMimeData, QPointF, Qt, QTimer, QUrl
from qgis.PyQt.QtGui import QDropEvent

from cafoui.core.geoprocessing import TEMPORARY_RESULT_PROPERTY
from cafoui.core.layers import LoadedLayer, load_file
from cafoui.ui.main_window import MainWindow
from tests import data_factory as factory


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    win.show()
    qgis_app.processEvents()
    yield win
    win.ask_lose_temporary = lambda layers: True
    sip.delete(win)
    qgis_app.processEvents()


@pytest.fixture
def data_folder(tmp_path):
    folder = tmp_path / "donnees"
    folder.mkdir()
    return folder


def add_shapefile(window, folder):
    loaded = load_file(factory.make_shapefile(str(folder)))
    window.add_loaded_layers(loaded)
    return loaded[0].layer


def never_called(*args):
    raise AssertionError("cette question n'aurait pas dû être posée")


def messages(window) -> list:
    return [item.text() for item in window.message_bar.items()]


def test_project_group_in_ribbon(window):
    group = window.ribbon.tab("map").groups()[0]
    assert [a.text() for a in group.actions_list()] == [
        "Ouvrir", "Nouveau", "Enregistrer", "Enregistrer sous"]
    assert window.action_save_project.shortcut().toString() == "Ctrl+S"
    assert window.action_open_project.shortcut().toString() == "Ctrl+O"


def test_first_save_asks_path_then_saves_in_place(window, data_folder, tmp_path, monkeypatch):
    add_shapefile(window, data_folder)
    assert window.project.isDirty()
    monkeypatch.setattr(window, "ask_project_save_path", lambda: str(tmp_path / "zou"))
    assert window.save_project()
    assert os.path.exists(tmp_path / "zou.qgz")
    assert window.windowTitle() == "zou — Cafoui"
    assert any("Projet enregistré" in text for text in messages(window))

    # Ensuite, « Enregistrer » écrit au même endroit sans rien demander.
    monkeypatch.setattr(window, "ask_project_save_path", never_called)
    window.project.setDirty(True)
    assert window.save_project()
    assert not window.project.isDirty()


def test_save_as_cancel_and_qgs_becomes_qgz(window, data_folder, tmp_path, monkeypatch):
    add_shapefile(window, data_folder)
    monkeypatch.setattr(window, "ask_project_save_path", lambda: "")
    assert not window.save_project_as()
    monkeypatch.setattr(window, "ask_project_save_path", lambda: str(tmp_path / "ancien.qgs"))
    assert window.save_project_as()
    assert os.path.exists(tmp_path / "ancien.qgs.qgz")


def test_open_restores_layers_and_view(window, data_folder, tmp_path, monkeypatch):
    add_shapefile(window, data_folder)
    window.canvas.setExtent(QgsRectangle(430_000, 700_000, 440_000, 710_000))
    monkeypatch.setattr(window, "ask_project_save_path", lambda: str(tmp_path / "projet.qgz"))
    assert window.save_project()
    assert window.new_project()
    assert window.project.mapLayers() == {}

    monkeypatch.setattr(window, "ask_project_open_path", lambda: str(tmp_path / "projet.qgz"))
    assert window.open_project()
    assert [layer.name() for layer in window.project.mapLayers().values()] == ["villes"]
    assert window.canvas.extent().center().x() == pytest.approx(435_000, abs=1)
    assert window.canvas.extent().center().y() == pytest.approx(705_000, abs=1)
    assert window.windowTitle() == "projet — Cafoui"
    assert not window.project.isDirty()
    assert any("Projet ouvert" in text for text in messages(window))


@pytest.mark.parametrize("answer, expected", [("cancel", False), ("discard", True),
                                              ("save", True)])
def test_new_project_asks_to_save_changes(window, data_folder, tmp_path, monkeypatch,
                                          answer, expected):
    add_shapefile(window, data_folder)
    asked = []
    monkeypatch.setattr(window, "ask_save_project_changes", lambda: asked.append(1) or answer)
    monkeypatch.setattr(window, "ask_project_save_path", lambda: str(tmp_path / "auto.qgz"))
    assert window.new_project() is expected
    assert asked == [1]
    assert bool(window.project.mapLayers()) is not expected
    assert os.path.exists(tmp_path / "auto.qgz") is (answer == "save")


def test_no_question_for_unchanged_or_empty_project(window, monkeypatch):
    monkeypatch.setattr(window, "ask_save_project_changes", never_called)
    assert window.new_project()
    # Projet vide jamais enregistré : rien à perdre, même s'il est marqué modifié.
    window.project.setDirty(True)
    assert window.new_project()


def test_close_can_be_cancelled(window, data_folder, monkeypatch):
    add_shapefile(window, data_folder)
    monkeypatch.setattr(window, "ask_save_project_changes", lambda: "cancel")
    assert not window.close()
    assert window.isVisible()


def test_temporary_results_warning_on_save(window, tmp_path, monkeypatch):
    temporary = factory.memory_parcels(name="tampon")
    temporary.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
    window.add_loaded_layers([LoadedLayer(temporary)])
    monkeypatch.setattr(window, "ask_project_save_path", lambda: str(tmp_path / "p.qgz"))

    asked = []
    monkeypatch.setattr(window, "ask_save_with_temporary",
                        lambda layers: asked.append([l.name() for l in layers]) or False)
    assert not window.save_project()
    assert asked == [["tampon"]] and not os.path.exists(tmp_path / "p.qgz")

    # En quittant : la perte est déjà confirmée, on ne repose pas la question.
    monkeypatch.setattr(window, "ask_lose_temporary", lambda layers: True)
    monkeypatch.setattr(window, "ask_save_project_changes", lambda: "save")
    monkeypatch.setattr(window, "ask_save_with_temporary", never_called)
    assert window.new_project()
    assert os.path.exists(tmp_path / "p.qgz")


def test_open_reports_missing_data(window, data_folder, tmp_path, monkeypatch):
    add_shapefile(window, data_folder)
    monkeypatch.setattr(window, "ask_project_save_path", lambda: str(tmp_path / "p.qgz"))
    window.save_project()
    window.new_project()
    shutil.rmtree(data_folder)
    assert window.open_project(str(tmp_path / "p.qgz"))
    assert any("Données introuvables" in text and "villes" in text
               for text in messages(window))


def test_open_broken_file(window, tmp_path):
    broken = tmp_path / "abime.qgz"
    broken.write_bytes(b"pas un projet")
    assert not window.open_project(str(broken))
    assert any("Impossible d'ouvrir" in text for text in messages(window))
    assert window.project.crs().authid() == "EPSG:32631"
    assert window.windowTitle() == "Sans titre — Cafoui"


def test_drop_project_file(window, data_folder, tmp_path, monkeypatch):
    add_shapefile(window, data_folder)
    monkeypatch.setattr(window, "ask_project_save_path", lambda: str(tmp_path / "glisse.qgz"))
    window.save_project()
    window.new_project()

    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(tmp_path / "glisse.qgz"))])
    assert window.dropped_project(mime) == str(tmp_path / "glisse.qgz")
    event = QDropEvent(QPointF(10, 10), Qt.DropAction.CopyAction, mime,
                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    window.dropEvent(event)
    loop = QEventLoop()
    QTimer.singleShot(50, loop.quit)
    loop.exec()
    assert window.project.mapLayersByName("villes")


def test_ctrl_s_is_never_ambiguous(window):
    """Un seul Ctrl+S dans la fenêtre : celui du projet (la table a le sien, local)."""
    from cafoui.ui.main_window import QAction  # QtGui (Qt 6) ou QtWidgets (Qt 5)

    owners = [action.text() for action in window.findChildren(QAction)
              if action.shortcut().toString() == "Ctrl+S"
              and action.shortcutContext() != Qt.ShortcutContext.WidgetWithChildrenShortcut]
    assert owners == ["Enregistrer"]
    assert window.action_save_edits.shortcut().isEmpty()


def test_save_project_warns_about_unsaved_edits(window, data_folder, tmp_path, monkeypatch):
    layer = add_shapefile(window, data_folder)
    layer.startEditing()
    layer.changeAttributeValue(next(layer.getFeatures()).id(), 1, "modifié")
    monkeypatch.setattr(window, "ask_project_save_path", lambda: str(tmp_path / "zou"))
    assert window.save_project()
    assert any("pas encore écrites dans les données" in text and layer.name() in text
               for text in messages(window))
    layer.rollBack()
