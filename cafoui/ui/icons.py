"""Accès centralisé aux icônes originales de Cafoui.

Les icônes sont des fichiers SVG de ``cafoui/resources/icons`` (dessins
originaux, GPL v3), générés par ``tools/build_icons.py``. On les désigne par
un nom court : ``icon("pan")``, ``icon("flood")``…

Le SVG est vectoriel : Qt le dessine net à toutes les tailles (16 px dans un
menu, 32 px dans le ruban) à partir d'un seul fichier.
"""

import os
from functools import lru_cache

from qgis.PyQt.QtGui import QIcon

ICONS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         "resources", "icons")

# Icône de repli quand une icône précise n'existe pas.
_FALLBACK = "toolbox"


def icon_path(name: str) -> str:
    """Chemin du fichier SVG de l'icône ``name`` (sans vérifier qu'il existe)."""
    return os.path.join(ICONS_DIR, f"{name}.svg")


@lru_cache(maxsize=None)
def icon(name: str) -> QIcon:
    """Retourne l'icône ``name`` (ex. ``"pan"``), ou l'icône de repli si elle manque."""
    path = icon_path(name)
    if not os.path.exists(path):
        path = icon_path(_FALLBACK)
    return QIcon(path)


def app_icon() -> QIcon:
    """Logo de Cafoui (fenêtres, barre des tâches)."""
    return icon("cafoui")
