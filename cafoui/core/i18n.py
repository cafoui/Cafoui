"""Traduction des textes du cœur.

Les classes Qt de l'interface utilisent ``self.tr()``. Le cœur n'a pas de
classe Qt : il passe par cette fonction ``tr()``, qui joue le même rôle.
Les fichiers de traduction (fon, yoruba, anglais) seront ajoutés plus tard.

Attention : écrire ``tr("Fichier introuvable : {0}").format(chemin)`` et
jamais ``tr(f"…{chemin}")``, sinon le texte à traduire change à chaque appel.
"""

from qgis.PyQt.QtCore import QCoreApplication

CONTEXT = "Cafoui"


def tr(text: str) -> str:
    """Retourne la traduction de ``text`` (ou ``text`` lui-même si aucune n'existe)."""
    return QCoreApplication.translate(CONTEXT, text)
