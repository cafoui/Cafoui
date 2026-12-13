"""Saisie et conversion de coordonnées (sans affichage).

On lit ce que l'utilisateur tape, sous les formes courantes au Bénin :

- mètres UTM 31N : ``431 250,5`` ou ``431250.5`` ;
- degrés décimaux : ``6,3654`` ou ``-2.5`` ;
- degrés, minutes, secondes : ``6°21'55,4" N``, ``6 21 55.4 N``, ``2°25.08' E``.

Les lettres d'hémisphère sont N, S, E et O (ouest ; W est aussi accepté).
Une latitude sud ou une longitude ouest devient négative.

On convertit ensuite entre UTM 31N (EPSG:32631) et WGS 84 (EPSG:4326)
avec ``QgsCoordinateTransform`` (PROJ fait le calcul).
"""

import math
import re
from dataclasses import dataclass

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsCoordinateTransformContext,
    QgsPointXY,
)

from cafoui.core.formatting import format_number
from cafoui.core.i18n import tr
from cafoui.core.project import BENIN_EXTENT_WGS84, DEFAULT_CRS_AUTHID, GEOGRAPHIC_CRS_AUTHID


class CoordinateError(ValueError):
    """Coordonnée illisible ou hors des limites admises (message en français)."""


# Lettres d'hémisphère : signe et axe concerné.
_HEMISPHERES = {"N": (1, "lat"), "S": (-1, "lat"), "E": (1, "lon"),
                "O": (-1, "lon"), "W": (-1, "lon")}
_LIMITS = {"lat": 90.0, "lon": 180.0}
# Tout ce qui sépare degrés, minutes et secondes.
_SEPARATORS = r"[°º˚'’′\"”″\s]+"


def parse_number(text: str) -> float:
    """Lit un nombre écrit à la française ou à l'anglaise (« 431 250,5 »)."""
    cleaned = re.sub(r"[\s \xa0]", "", text or "")
    if not cleaned:
        raise CoordinateError(tr("La valeur est vide."))
    try:
        return float(cleaned.replace(",", "."))
    except ValueError:
        raise CoordinateError(tr("« {0} » n'est pas un nombre.").format(text.strip())) from None


def axis_name(axis: str) -> str:
    return tr("La latitude") if axis == "lat" else tr("La longitude")


def parse_angle(text: str, axis: str) -> float:
    """Lit un angle en degrés (décimal ou degrés, minutes, secondes).

    ``axis`` vaut ``"lat"`` ou ``"lon"`` : il fixe les lettres d'hémisphère
    admises et la limite (90° ou 180°). Retourne des degrés décimaux.
    """
    raw = (text or "").strip()
    if not raw:
        raise CoordinateError(tr("{0} est vide.").format(axis_name(axis)))
    value = raw.upper()

    # Lettre d'hémisphère, au début ou à la fin.
    sign = 1
    match = re.match(r"^([NSEOW])\s*(.*)$", value) or re.match(r"^(.*?)\s*([NSEOW])$", value)
    if match:
        letter, value = ((match.group(1), match.group(2)) if match.group(1) in _HEMISPHERES
                         else (match.group(2), match.group(1)))
        sign, letter_axis = _HEMISPHERES[letter]
        if letter_axis != axis:
            raise CoordinateError(
                tr("{0} ne peut pas porter la lettre {1}.").format(axis_name(axis), letter))
    if value.startswith("-"):
        sign, value = -sign, value[1:]
    elif value.startswith("+"):
        value = value[1:]

    # Découpage en degrés, minutes, secondes (symboles ou espaces) ;
    # la virgule décimale est admise (« 21,5' »).
    parts = [p for p in re.split(_SEPARATORS, value) if p]
    if not 1 <= len(parts) <= 3:
        raise CoordinateError(tr("« {0} » n'est pas un angle lisible.").format(raw))
    try:
        numbers = [float(p.replace(",", ".")) for p in parts]
    except ValueError:
        raise CoordinateError(tr("« {0} » n'est pas un angle lisible.").format(raw)) from None
    if any(n < 0 for n in numbers):
        raise CoordinateError(tr("« {0} » n'est pas un angle lisible.").format(raw))
    # Seule la dernière partie peut avoir des décimales (6°21,5' mais pas 6,5°21').
    if any(n != int(n) for n in numbers[:-1]):
        raise CoordinateError(
            tr("« {0} » : seule la dernière partie peut avoir des décimales.").format(raw))
    for n in numbers[1:]:
        if n >= 60:
            raise CoordinateError(
                tr("« {0} » : les minutes et les secondes vont de 0 à 59.").format(raw))

    degrees = numbers[0] + sum(n / 60 ** i for i, n in enumerate(numbers[1:], start=1))
    degrees *= sign
    limit = _LIMITS[axis]
    if abs(degrees) > limit:
        raise CoordinateError(
            tr("{0} doit être comprise entre -{1}° et {1}°.").format(axis_name(axis), int(limit)))
    return degrees


def format_dms(value: float, axis: str, decimals: int = 1) -> str:
    """Écrit un angle en degrés, minutes, secondes : ``6°21'55,4" N``.

    Une longitude négative est notée O (ouest), à la française (W en anglais).
    """
    # « O » pour ouest en français ; la traduction anglaise donne « W ».
    west = tr("O")
    letter = ("N" if value >= 0 else "S") if axis == "lat" else ("E" if value >= 0 else west)
    # On compte en dixièmes (ou centièmes…) de seconde entiers : l'arrondi
    # ne peut pas donner « 60 secondes ».
    unit = 10 ** decimals
    total = round(abs(value) * 3600 * unit)
    degrees, rest = divmod(total, 3600 * unit)
    minutes, seconds = divmod(rest, 60 * unit)
    seconds_text = format_number(seconds / unit, decimals)
    if seconds < 10 * unit:
        seconds_text = "0" + seconds_text
    return f"{degrees}°{minutes:02d}'{seconds_text}\" {letter}"


def format_degrees(value: float, decimals: int = 6) -> str:
    """Degrés décimaux à la française : ``6,365400°`` (6 décimales ≈ 0,1 m)."""
    return format_number(value, decimals) + "°"


def utm_crs() -> QgsCoordinateReferenceSystem:
    return QgsCoordinateReferenceSystem(DEFAULT_CRS_AUTHID)


def wgs84_crs() -> QgsCoordinateReferenceSystem:
    return QgsCoordinateReferenceSystem(GEOGRAPHIC_CRS_AUTHID)


def parse_point(x_text: str, y_text: str, crs: QgsCoordinateReferenceSystem) -> QgsPointXY:
    """Lit un point saisi dans ``crs``.

    En degrés, X est la longitude et Y la latitude ; en mètres, deux nombres.
    """
    if crs.isGeographic():
        return QgsPointXY(parse_angle(x_text, "lon"), parse_angle(y_text, "lat"))
    try:
        x = parse_number(x_text)
    except CoordinateError as error:
        raise CoordinateError(tr("X : {0}").format(error)) from None
    try:
        y = parse_number(y_text)
    except CoordinateError as error:
        raise CoordinateError(tr("Y : {0}").format(error)) from None
    if not (math.isfinite(x) and math.isfinite(y)):
        raise CoordinateError(tr("Coordonnées invalides."))
    return QgsPointXY(x, y)


def transform_point(point: QgsPointXY, source: QgsCoordinateReferenceSystem,
                    target: QgsCoordinateReferenceSystem) -> QgsPointXY:
    """Convertit un point d'un SCR à un autre (identique si même SCR)."""
    if source == target:
        return QgsPointXY(point)
    transform = QgsCoordinateTransform(source, target, QgsCoordinateTransformContext())
    try:
        return transform.transform(point)
    except Exception:  # QgsCsException : point impossible à convertir
        raise CoordinateError(tr("Ce point ne peut pas être converti.")) from None


def in_benin(point: QgsPointXY, crs: QgsCoordinateReferenceSystem) -> bool:
    """Le point tombe-t-il dans l'emprise du Bénin ? (pour signaler X et Y inversés)"""
    try:
        lonlat = transform_point(point, crs, wgs84_crs())
    except CoordinateError:
        return False
    west, south, east, north = BENIN_EXTENT_WGS84
    return west <= lonlat.x() <= east and south <= lonlat.y() <= north


@dataclass
class PointReport:
    """Un même point écrit dans les trois notations courantes."""

    easting: float      # UTM 31N, en mètres
    northing: float
    longitude: float    # WGS 84, en degrés décimaux
    latitude: float
    inside_benin: bool

    def lines(self) -> list:
        """Lignes (libellé, texte) à afficher ou à copier."""
        return [
            (tr("UTM 31N"), tr("X : {0} m   Y : {1} m").format(
                format_number(self.easting, 2), format_number(self.northing, 2))),
            (tr("Degrés décimaux"), tr("Lon : {0}   Lat : {1}").format(
                format_degrees(self.longitude), format_degrees(self.latitude))),
            (tr("Degrés, minutes, secondes"), tr("Lon : {0}   Lat : {1}").format(
                format_dms(self.longitude, "lon"), format_dms(self.latitude, "lat"))),
        ]

    def text(self) -> str:
        return "\n".join(f"{label} : {value}" for label, value in self.lines())


def point_report(point: QgsPointXY, crs: QgsCoordinateReferenceSystem) -> PointReport:
    """Écrit le point en UTM 31N, en degrés décimaux et en DMS."""
    utm = transform_point(point, crs, utm_crs())
    lonlat = transform_point(point, crs, wgs84_crs())
    return PointReport(utm.x(), utm.y(), lonlat.x(), lonlat.y(), in_benin(point, crs))
