"""Mise en forme des nombres et des coordonnées à la française.

Seule dépendance : la fonction de traduction ``tr`` (aucun affichage requis).
Conventions : virgule décimale et espace fine insécable comme séparateur
des milliers (ex. « 432 512,3 »).
"""

from cafoui.core.i18n import tr

# Espace fine insécable (U+202F) : séparateur des milliers en français.
THOUSANDS_SEPARATOR = " "


def format_number(value: float, decimals: int = 0) -> str:
    """Formate un nombre à la française : ``1234567.891`` → ``1 234 567,89``."""
    text = f"{value:,.{decimals}f}"  # format anglais : 1,234,567.89
    return text.replace(",", THOUSANDS_SEPARATOR).replace(".", ",")


def format_coordinates(x: float, y: float, geographic: bool) -> str:
    """Formate une position pour la barre d'état.

    - SCR projeté (en mètres) : ``X : 432 512,3 m   Y : 1 012 345,8 m``
    - SCR géographique (en degrés) : ``Lon : 2,40120°   Lat : 6,36540°``
      (5 décimales ≈ 1 m au sol).
    """
    if geographic:
        return tr("Lon : {0}°   Lat : {1}°").format(format_number(x, 5), format_number(y, 5))
    return tr("X : {0} m   Y : {1} m").format(format_number(x, 1), format_number(y, 1))


def format_value(value) -> str:
    """Formate une valeur attributaire pour l'affichage (identification, table).

    - valeur vide (``None`` ou NULL de QGIS) → chaîne vide ;
    - booléen → « Oui » / « Non » ;
    - nombre décimal → virgule décimale, au plus 6 décimales, sans zéros inutiles ;
    - entier → tel quel (pas de séparateur : ce sont souvent des identifiants).
    """
    if value is None or (hasattr(value, "isNull") and value.isNull()):
        return ""
    if isinstance(value, bool):
        return tr("Oui") if value else tr("Non")
    if isinstance(value, float):
        text = f"{value:.6f}".rstrip("0").rstrip(".")
        return text.replace(".", ",")
    return str(value)
