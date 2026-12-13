"""Traduction des textes du cœur.

Les classes Qt de l'interface utilisent ``self.tr()``. Le cœur n'a pas de
classe Qt : il passe par cette fonction ``tr()``, qui joue le même rôle.
Les traductions sont dans ``cafoui/resources/i18n`` (voir ``cafoui/translations.py``).

Un texte rangé dans une constante (ex. un libellé de classe) se marque avec
``tr_noop("…")`` à sa définition, puis se traduit avec ``tr(constante)`` à
l'affichage : ``tools/update_translations.py`` le trouve ainsi.

Attention : écrire ``tr("Fichier introuvable : {0}").format(chemin)`` et
jamais ``tr(f"…{chemin}")``, sinon le texte à traduire change à chaque appel.
"""

from qgis.PyQt.QtCore import QCoreApplication

CONTEXT = "Cafoui"


def tr(text: str) -> str:
    """Retourne la traduction de ``text`` (ou ``text`` lui-même si aucune n'existe)."""
    return QCoreApplication.translate(CONTEXT, text)


def tr_noop(text: str) -> str:
    """Marque ``text`` comme « à traduire » sans le traduire tout de suite."""
    return text
