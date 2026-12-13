"""Langues de l'interface : français (langue d'origine), anglais, fon, yoruba.

Les traductions sont des fichiers Qt Linguist (``resources/i18n/cafoui_<code>.ts``),
lus directement au démarrage : pas d'étape de compilation (``lrelease``), et un
traducteur peut ouvrir le fichier avec Qt Linguist (logiciel libre) ou un simple
éditeur de texte.

Fonctionnement : Qt demande chaque texte à afficher au « traducteur » installé
(``TsTranslator``). S'il connaît une traduction, il la renvoie ; sinon le texte
français d'origine s'affiche. Une traduction partielle est donc utilisable.

Mise à jour des fichiers après une modification de l'interface :
``python tools/update_translations.py``.
"""

import os
import xml.etree.ElementTree as ElementTree

from qgis.core import QgsSettings
from qgis.PyQt.QtCore import QTranslator

from cafoui.resources import resource_path

I18N_DIR = resource_path("i18n")
SOURCE_LANGUAGE = "fr"
# Code → nom de la langue, écrit dans cette langue.
LANGUAGES = {
    "fr": "Français",
    "en": "English",
    "fon": "Fɔ̀ngbè",
    "yo": "Yorùbá",
}
LANGUAGE_KEY = "cafoui/language"
ENVIRONMENT_VARIABLE = "CAFOUI_LANGUAGE"


def ts_path(language: str) -> str:
    return os.path.join(I18N_DIR, f"cafoui_{language}.ts")


def read_ts(path: str) -> dict:
    """Traductions terminées d'un fichier .ts : ``{(contexte, texte): traduction}``.

    Les messages non traduits, inachevés ou disparus sont ignorés.
    """
    if not os.path.exists(path):
        return {}
    translations = {}
    root = ElementTree.parse(path).getroot()
    for context in root.iter("context"):
        name = context.findtext("name", "")
        for message in context.iter("message"):
            source = message.findtext("source")
            translation = message.find("translation")
            if source is None or translation is None or not (translation.text or "").strip():
                continue
            if translation.get("type") in ("unfinished", "vanished", "obsolete"):
                continue
            translations[(name, source)] = translation.text
    return translations


def completion(language: str) -> tuple:
    """(textes traduits, textes à traduire) pour ``language``."""
    path = ts_path(language)
    if not os.path.exists(path):
        return 0, 0
    total = 0
    root = ElementTree.parse(path).getroot()
    for translation in root.iter("translation"):
        if translation.get("type") not in ("vanished", "obsolete"):
            total += 1
    return len(read_ts(path)), total


class TsTranslator(QTranslator):
    """Traducteur Qt qui lit un fichier .ts (au lieu d'un .qm compilé)."""

    def __init__(self, translations: dict, parent=None):
        super().__init__(parent)
        self.translations = translations
        # Repli par texte seul : utile quand une sous-classe hérite d'un
        # self.tr() écrit dans sa classe mère (le contexte diffère alors).
        self.by_source = {}
        for (_context, source), text in translations.items():
            self.by_source.setdefault(source, text)

    def isEmpty(self) -> bool:
        return not self.translations

    def translate(self, context, source_text, disambiguation=None, n=-1):
        text = self.translations.get((context, source_text))
        if text is None:
            text = self.by_source.get(source_text)
        return text  # None : Qt garde le texte d'origine


def current_language() -> str:
    """Langue choisie : variable ``CAFOUI_LANGUAGE``, sinon réglage, sinon français."""
    language = os.environ.get(ENVIRONMENT_VARIABLE) or \
        QgsSettings().value(LANGUAGE_KEY, SOURCE_LANGUAGE)
    return language if language in LANGUAGES else SOURCE_LANGUAGE


def set_language(language: str) -> None:
    """Enregistre la langue de l'interface (prise en compte au prochain démarrage)."""
    if language not in LANGUAGES:
        raise ValueError(language)
    QgsSettings().setValue(LANGUAGE_KEY, language)


def install(app, language: str = None):
    """Installe la traduction de ``language`` (ou de la langue choisie).

    Retourne le traducteur installé, ou ``None`` pour le français.
    """
    language = language or current_language()
    if language == SOURCE_LANGUAGE:
        return None
    translator = TsTranslator(read_ts(ts_path(language)), app)
    app.installTranslator(translator)
    return translator
