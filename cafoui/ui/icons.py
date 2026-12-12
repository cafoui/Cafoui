"""Accès centralisé aux icônes.

Provisoirement, on réutilise les icônes du thème de QGIS (GPL,
© contributeurs QGIS). Pour passer plus tard aux icônes originales de
Cafoui, il suffira de modifier cette seule fonction.
"""

from qgis.core import QgsApplication
from qgis.PyQt.QtGui import QIcon

# Icône de repli quand une icône précise n'existe pas dans le thème.
_FALLBACK = "processingAlgorithm.svg"


def icon(name: str) -> QIcon:
    """Retourne l'icône ``name`` (ex. ``"mActionPan.svg"``), ou une icône de repli."""
    result = QgsApplication.getThemeIcon(name)
    if result.isNull():
        result = QgsApplication.getThemeIcon(_FALLBACK)
    return result
