"""Message de bienvenue au démarrage, selon l'heure.

« Bonjour » de 5 h à 12 h, « Bon après-midi » de 12 h à 18 h, « Bonsoir » après
18 h (et la nuit, avant 5 h).
"""

from datetime import datetime

from cafoui import DISPLAY_NAME
from cafoui.core.i18n import tr


def salutation(hour: int) -> str:
    if 5 <= hour < 12:
        return tr("Bonjour")
    if 12 <= hour < 18:
        return tr("Bon après-midi")
    return tr("Bonsoir")


def greeting_message(hour: int = None, first_name: str = "") -> str:
    """Ex. « Bonsoir Noël, bonne arrivée sur CGIS. Que veux-tu cartographier aujourd'hui ? »"""
    if hour is None:
        hour = datetime.now().hour
    first_name = " ".join(str(first_name or "").split())
    hello = salutation(hour)
    if first_name:
        hello = tr("{0} {1}").format(hello, first_name)
    return tr("{0}, bonne arrivée sur {1}. Que veux-tu cartographier aujourd'hui ?").format(
        hello, DISPLAY_NAME)
