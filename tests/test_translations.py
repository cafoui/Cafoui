"""Tests des traductions : extraction des textes, fichiers .ts, traducteur, choix de la langue."""

import importlib.util
import os

import pytest
from qgis.core import QgsProject, QgsSettings
from qgis.PyQt import sip

from cafoui import translations
from cafoui.core.i18n import tr
from cafoui.translations import TsTranslator, completion, read_ts

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_tool():
    spec = importlib.util.spec_from_file_location(
        "update_translations", os.path.join(ROOT, "tools", "update_translations.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def tool():
    return load_tool()


@pytest.fixture
def no_saved_language(monkeypatch):
    """Isole le réglage de langue de l'utilisateur."""
    settings = QgsSettings()
    previous = settings.value(translations.LANGUAGE_KEY)
    monkeypatch.delenv(translations.ENVIRONMENT_VARIABLE, raising=False)
    settings.remove(translations.LANGUAGE_KEY)
    yield
    if previous is None:
        settings.remove(translations.LANGUAGE_KEY)
    else:
        settings.setValue(translations.LANGUAGE_KEY, previous)


def test_extraction(tool):
    messages, problems = tool.extract()
    assert problems == []
    keys = {(context, source) for context, source, _ in messages}
    assert ("MainWindow", "Carte") in keys                 # self.tr dans une classe
    assert ("Cafoui", "Annuler") in keys                   # tr() du cœur
    assert ("Cafoui", "Très élevé") in keys                # tr_noop() sur une constante
    assert ("Cafoui", "Écart-type") in keys
    assert len(keys) == len(messages) > 800


def test_translation_files_are_up_to_date(tool):
    """Après une modification de l'interface : python tools/update_translations.py"""
    assert tool.update(check=True) == 0


def test_render_keeps_work(tool, tmp_path):
    path = tmp_path / "cafoui_en.ts"
    messages = [("MainWindow", "Carte", "cafoui/ui/main_window.py"),
                ("Cafoui", "Annuler", "cafoui/core/i18n.py"),
                ("Cafoui", "Texte & <spécial>", "cafoui/core/i18n.py")]
    path.write_text(tool.render("en", messages, {}), encoding="utf-8")
    assert read_ts(str(path)) == {}
    text = path.read_text(encoding="utf-8").replace(
        "<source>Carte</source>\n        <translation type=\"unfinished\"></translation>",
        "<source>Carte</source>\n        <translation>Map</translation>")
    path.write_text(text, encoding="utf-8")
    assert read_ts(str(path)) == {("MainWindow", "Carte"): "Map"}

    # « Carte » disparaît du code : la traduction reste, marquée « vanished ».
    content = tool.render("en", messages[1:], tool._existing(str(path)))
    assert 'type="vanished">Map</translation>' in content
    assert "Texte &amp; &lt;spécial&gt;" in content
    path.write_text(content, encoding="utf-8")
    assert read_ts(str(path)) == {}
    # Il revient : la traduction est reprise telle quelle.
    content = tool.render("en", messages, tool._existing(str(path)))
    assert "<translation>Map</translation>" in content


def test_translator(qgis_app):
    translator = TsTranslator({("Cafoui", "Annuler"): "Cancel",
                               ("AutreClasse", "Carte"): "Map"})
    qgis_app.installTranslator(translator)
    try:
        assert tr("Annuler") == "Cancel"
        assert tr("Carte") == "Map"                        # repli sur le texte seul
        assert tr("Valeurs vides") == "Valeurs vides"      # pas de traduction : français
    finally:
        qgis_app.removeTranslator(translator)
    assert tr("Annuler") == "Annuler"


def test_english_interface(qgis_app):
    translator = TsTranslator({("MainWindow", "Carte"): "Map",
                               ("MainWindow", "Analyse"): "Analysis"})
    qgis_app.installTranslator(translator)
    try:
        from cafoui.ui.main_window import MainWindow

        window = MainWindow(QgsProject())
        assert window.ribbon.tab_titles()[:3] == ["Map", "Insérer", "Analysis"]
        window.ask_lose_temporary = lambda layers: True
        sip.delete(window)
    finally:
        qgis_app.removeTranslator(translator)


def test_language_choice(qgis_app, no_saved_language, monkeypatch):
    assert translations.current_language() == "fr"
    translations.set_language("en")
    assert translations.current_language() == "en"
    monkeypatch.setenv(translations.ENVIRONMENT_VARIABLE, "yo")
    assert translations.current_language() == "yo"
    monkeypatch.setenv(translations.ENVIRONMENT_VARIABLE, "xx")
    assert translations.current_language() == "fr"
    with pytest.raises(ValueError):
        translations.set_language("xx")
    assert translations.install(qgis_app, "fr") is None


def test_language_menu(qgis_app, no_saved_language):
    from cafoui.ui.main_window import MainWindow

    window = MainWindow(QgsProject())
    assert window.language_button.text() == "FR"
    window._fill_language_menu()
    actions = window.language_menu.actions()
    assert [a.text().split(" — ")[0] for a in actions] == list(translations.LANGUAGES.values())
    assert actions[0].isChecked() and actions[0].isEnabled()
    for action, code in zip(actions[1:], ["en", "fon", "yo"]):
        assert action.isEnabled() == (completion(code)[0] > 0)
    window.choose_language("en")
    assert translations.current_language() == "en"
    assert any("prochain démarrage" in item.text() for item in window.message_bar.items())
    window.ask_lose_temporary = lambda layers: True
    sip.delete(window)


def test_completion_counts():
    done, total = completion("fon")
    assert total > 800 and 0 <= done <= total


@pytest.mark.parametrize("language", ["en", "fon", "yo"])
def test_translations_keep_placeholders(language):
    """Une traduction garde les {0}, {1}… et les sauts de ligne du texte d'origine."""
    import re

    pattern = re.compile(r"\{\{?\w*\}?\}")
    for (context, source), text in read_ts(translations.ts_path(language)).items():
        assert sorted(pattern.findall(source)) == sorted(pattern.findall(text)), (context, source)
        assert source.count("\n") == text.count("\n"), (context, source)


def test_english_is_complete():
    done, total = completion("en")
    assert done > 0.9 * total
