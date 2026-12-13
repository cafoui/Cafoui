"""Tests de l'onglet Aide : guide hors ligne, diagnostic, « À propos »."""

import re

import pytest
from qgis.core import QgsProject
from qgis.PyQt import sip
from qgis.PyQt.QtWidgets import QApplication

from cafoui.resources import resource_path
from cafoui.ui import help_dialogs
from cafoui.ui.help_dialogs import guide_path
from cafoui.ui.main_window import MainWindow


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    win.show()
    qgis_app.processEvents()
    yield win
    win.ask_lose_temporary = lambda layers: True
    sip.delete(win)
    qgis_app.processEvents()


def test_help_tab(window):
    labels = [a.text() for g in window.ribbon.tab("help").groups() for a in g.actions_list()]
    assert labels == ["Guide de démarrage", "Diagnostic", "Dossier du journal", "À propos"]
    assert window.action_help.shortcut().toString() == "F1"


def test_guide_opens_offline(window):
    dialog = window.show_help()
    text = dialog.browser.toPlainText()
    assert "Bienvenue dans CGIS" in text and "Raccourcis clavier" in text
    assert dialog.browser.source().isLocalFile()
    assert window.show_help() is dialog          # une seule fenêtre de guide


def test_guide_language(monkeypatch):
    assert guide_path("en").endswith("guide_en.html")
    assert guide_path("fon").endswith("guide_fr.html")   # pas encore traduit : français


@pytest.mark.parametrize("language", ["fr", "en"])
def test_guide_links_and_shortcuts(window, language):
    """Les liens internes mènent à une ancre, et les raccourcis cités existent vraiment."""
    html = open(resource_path("help", f"guide_{language}.html"), encoding="utf-8").read()
    anchors = set(re.findall(r'name="(\w+)"', html))
    assert set(re.findall(r'href="#(\w+)"', html)) <= anchors
    shortcuts = {action.shortcut().toString() for action in window.findChildren(
        type(window.action_help))}
    for shortcut in ("Ctrl+N", "Ctrl+O", "Ctrl+S", "Ctrl+G", "F6", "Ctrl+K", "F1", "F2"):
        assert shortcut in shortcuts and f"<b>{shortcut}</b>" in html


def test_diagnostic_dialog(window):
    dialog = window.show_diagnostic()
    text = dialog.text.toPlainText()
    assert "Diagnostic de CGIS" in text and "Projections" in text
    dialog.copy()
    assert QApplication.clipboard().text() == text
    dialog.close()


def test_log_folder(monkeypatch):
    opened = []
    monkeypatch.setattr(help_dialogs.QDesktopServices, "openUrl",
                        lambda url: opened.append(url.toLocalFile()) or True)
    assert help_dialogs.open_log_folder()
    assert opened and opened[0]


def test_about(window):
    dialog = window.show_about()
    text = dialog.browser.toPlainText()
    assert "GNU" in text and "geoBoundaries" in text and "QGIS" in text
    assert "SANS AUCUNE GARANTIE" in text
    dialog.close()
