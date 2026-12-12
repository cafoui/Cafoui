"""Chargement de fichiers CSV contenant des coordonnées X/Y (points).

La lecture et les détections (séparateur, encodage, colonnes X/Y, SCR) se
font en Python pur, pour être faciles à tester. Seul ``load_csv_xy`` passe
par QGIS (fournisseur « delimitedtext »).

Cas fréquent au Bénin : un CSV exporté d'Excel en français utilise le
point-virgule comme séparateur, la virgule comme séparateur décimal et
l'encodage Windows-1252.
"""

import csv
import os
from dataclasses import dataclass

from qgis.core import QgsVectorLayer
from qgis.PyQt.QtCore import QUrl, QUrlQuery

from cafoui.core.i18n import tr
from cafoui.core.layers import LayerLoadError, LoadedLayer
from cafoui.core.project import DEFAULT_CRS_AUTHID, GEOGRAPHIC_CRS_AUTHID

# Séparateurs proposés, dans l'ordre de préférence en cas d'égalité.
DELIMITERS = [";", ",", "\t", "|"]

# Noms de colonnes reconnus (en minuscules), du plus au moins probable.
X_FIELD_NAMES = ["x", "lon", "long", "longitude", "lng", "est", "easting", "coord_x", "xcoord"]
Y_FIELD_NAMES = ["y", "lat", "latitude", "nord", "northing", "coord_y", "ycoord"]
GEOGRAPHIC_FIELD_NAMES = {"lon", "long", "longitude", "lng", "lat", "latitude"}


@dataclass
class CsvXyParams:
    """Paramètres de chargement d'un CSV de points."""

    path: str
    x_field: str
    y_field: str
    crs_authid: str = GEOGRAPHIC_CRS_AUTHID
    delimiter: str = ";"
    decimal_comma: bool = False
    encoding: str = "UTF-8"


def detect_encoding(path: str) -> str:
    """Retourne ``"UTF-8"`` si le fichier est en UTF-8, sinon ``"windows-1252"``."""
    with open(path, "rb") as handle:
        data = handle.read(65536)
    try:
        data.decode("utf-8")
        return "UTF-8"
    except UnicodeDecodeError as error:
        # Un caractère UTF-8 coupé à la fin de l'extrait n'est pas une vraie erreur.
        if error.start >= len(data) - 3:
            return "UTF-8"
        return "windows-1252"


def _python_encoding(encoding: str) -> str:
    return "utf-8-sig" if encoding.upper() == "UTF-8" else "cp1252"


def guess_delimiter(sample: str) -> str:
    """Devine le séparateur d'après les premières lignes du fichier.

    On retient le séparateur présent le même nombre de fois (et au moins
    une fois) sur chaque ligne ; en cas d'égalité, le plus fréquent.
    """
    lines = [line for line in sample.splitlines() if line.strip()][:10]
    best, best_count = DELIMITERS[0], 0
    for delimiter in DELIMITERS:
        counts = [line.count(delimiter) for line in lines]
        if counts and min(counts) > 0 and len(set(counts)) == 1 and counts[0] > best_count:
            best, best_count = delimiter, counts[0]
    return best


def read_preview(path: str, delimiter: str = None, max_rows: int = 10):
    """Lit l'en-tête et quelques lignes : retourne ``(champs, lignes, séparateur, encodage)``."""
    if not os.path.isfile(path):
        raise LayerLoadError(tr("Fichier introuvable : {0}").format(path))
    encoding = detect_encoding(path)
    with open(path, encoding=_python_encoding(encoding), newline="") as handle:
        sample = handle.read(65536)
    if delimiter is None:
        delimiter = guess_delimiter(sample)
    reader = csv.reader(sample.splitlines(), delimiter=delimiter)
    rows = [row for row in reader if any(cell.strip() for cell in row)]
    if not rows:
        raise LayerLoadError(tr("Le fichier est vide : {0}").format(os.path.basename(path)))
    fields = [name.strip() for name in rows[0]]
    return fields, rows[1:max_rows + 1], delimiter, encoding


def guess_xy_fields(fields: list):
    """Retourne les noms des colonnes X et Y reconnues, ou ``None`` pour chacune."""
    lowered = {name.lower(): name for name in fields}

    def find(candidates):
        for candidate in candidates:
            if candidate in lowered:
                return lowered[candidate]
        return None

    return find(X_FIELD_NAMES), find(Y_FIELD_NAMES)


def _to_float(text: str):
    try:
        return float(text.strip().replace(" ", "").replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def guess_decimal_comma(rows: list, column_indexes: list) -> bool:
    """Vrai si les valeurs des colonnes indiquées utilisent la virgule décimale."""
    for row in rows:
        for index in column_indexes:
            if index < len(row) and "," in row[index] and _to_float(row[index]) is not None:
                return True
    return False


def guess_crs_authid(x_field: str, y_field: str, x_values: list, y_values: list) -> str:
    """Propose un SCR : EPSG:4326 si les données ressemblent à des degrés, sinon EPSG:32631."""
    names = {(x_field or "").lower(), (y_field or "").lower()}
    if names & GEOGRAPHIC_FIELD_NAMES:
        return GEOGRAPHIC_CRS_AUTHID
    xs = [v for v in (_to_float(t) for t in x_values) if v is not None]
    ys = [v for v in (_to_float(t) for t in y_values) if v is not None]
    if xs and ys and all(abs(v) <= 180 for v in xs) and all(abs(v) <= 90 for v in ys):
        return GEOGRAPHIC_CRS_AUTHID
    return DEFAULT_CRS_AUTHID


def guess_params(path: str) -> CsvXyParams:
    """Propose des paramètres complets pour un CSV (l'utilisateur peut les corriger)."""
    fields, rows, delimiter, encoding = read_preview(path)
    x_field, y_field = guess_xy_fields(fields)
    x_field = x_field or (fields[0] if fields else "")
    y_field = y_field or (fields[1] if len(fields) > 1 else x_field)
    indexes = [fields.index(x_field), fields.index(y_field)] if fields else []
    x_values = [row[indexes[0]] for row in rows if len(row) > indexes[0]] if indexes else []
    y_values = [row[indexes[1]] for row in rows if len(row) > indexes[1]] if indexes else []
    return CsvXyParams(
        path=path,
        x_field=x_field,
        y_field=y_field,
        crs_authid=guess_crs_authid(x_field, y_field, x_values, y_values),
        delimiter=delimiter,
        decimal_comma=guess_decimal_comma(rows, indexes),
        encoding=encoding,
    )


def csv_xy_uri(params: CsvXyParams) -> str:
    """Construit l'adresse de source du fournisseur QGIS « delimitedtext »."""
    url = QUrl.fromLocalFile(params.path)
    query = QUrlQuery()
    query.addQueryItem("type", "csv")
    query.addQueryItem("delimiter", params.delimiter)
    query.addQueryItem("encoding", params.encoding)
    query.addQueryItem("xField", params.x_field)
    query.addQueryItem("yField", params.y_field)
    query.addQueryItem("crs", params.crs_authid)
    query.addQueryItem("detectTypes", "yes")
    query.addQueryItem("spatialIndex", "yes")
    query.addQueryItem("subsetIndex", "no")
    query.addQueryItem("watchFile", "no")
    if params.decimal_comma:
        query.addQueryItem("decimalPoint", ",")
    url.setQuery(query)
    return url.toString(QUrl.ComponentFormattingOption.FullyEncoded)


def load_csv_xy(params: CsvXyParams, name: str = None) -> LoadedLayer:
    """Charge un CSV de points et retourne la couche."""
    if not os.path.isfile(params.path):
        raise LayerLoadError(tr("Fichier introuvable : {0}").format(params.path))
    if not params.x_field or not params.y_field:
        raise LayerLoadError(tr("Choisissez les colonnes X et Y."))
    name = name or os.path.splitext(os.path.basename(params.path))[0]
    layer = QgsVectorLayer(csv_xy_uri(params), name, "delimitedtext")
    if not layer.isValid():
        raise LayerLoadError(
            tr("Impossible de lire « {0} » comme un CSV de points. "
               "Vérifiez le séparateur et les colonnes X/Y.").format(os.path.basename(params.path))
        )
    return LoadedLayer(layer)
