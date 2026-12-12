"""Mise en forme des nombres et des coordonnées à la française.

Python pur : aucune dépendance à Qt ni à QGIS, donc facile à tester.
Conventions : virgule décimale et espace fine insécable comme séparateur
des milliers (ex. « 432 512,3 »).
"""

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
        return f"Lon : {format_number(x, 5)}°   Lat : {format_number(y, 5)}°"
    return f"X : {format_number(x, 1)} m   Y : {format_number(y, 1)} m"
