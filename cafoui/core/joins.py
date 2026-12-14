"""Jointure attributaire : rattacher un tableau (CSV, Excel, ODS) à une couche.

Exemple : les chiffres d'un recensement par commune, dans un tableur, rattachés
à la couche des communes par leur nom.

- La correspondance des clés est **tolérante** : accents, majuscules, tirets,
  apostrophes et espaces sont ignorés (« SEME-PODJI » = « Sèmè-Podji »), et
  un code écrit « 12 » dans l'un, « 12,0 » dans l'autre, correspond aussi.
- Le résultat est une **nouvelle couche temporaire** (la couche d'origine
  n'est pas modifiée), à exporter pour la garder.
- Un **bilan** dit ce qui n'a pas trouvé sa paire, dans un sens comme dans
  l'autre, et signale les clés en double dans le tableau (seule la première
  ligne est retenue).
"""

import csv
import os
from dataclasses import dataclass, field

from qgis.core import (
    QgsFeature,
    QgsField,
    QgsFields,
    QgsVectorLayer,
    QgsWkbTypes,
)

from cafoui.core.attributes import qt_field_types
from cafoui.core.benin import normalize
from cafoui.core.csv_xy import _python_encoding, detect_encoding, guess_delimiter
from cafoui.core.geoprocessing import TEMPORARY_RESULT_PROPERTY
from cafoui.core.i18n import tr

_T = qt_field_types()
TABLE_EXTENSIONS = {".csv", ".txt", ".xlsx", ".xls", ".ods"}
SPREADSHEET_EXTENSIONS = {".xlsx", ".xls", ".ods"}
MAX_ROWS = 500_000
MAX_EXAMPLES = 20      # valeurs sans correspondance citées dans le bilan


class JoinError(Exception):
    """Erreur expliquée à l'utilisateur, en français."""


# ----------------------------------------------------------------------
# Lecture du tableau
# ----------------------------------------------------------------------
@dataclass
class Table:
    """Tableau lu en mémoire : noms des colonnes, types devinés, lignes."""

    name: str
    fields: list
    types: list                       # "integer", "decimal" ou "text" par colonne
    rows: list = field(default_factory=list)

    def column(self, name: str) -> int:
        if name not in self.fields:
            raise JoinError(tr("Colonne inconnue dans « {0} » : {1}").format(self.name, name))
        return self.fields.index(name)


def _number(text):
    """Nombre écrit à la française ou à l'anglaise, sinon ``None``."""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return text
    cleaned = str(text).strip().replace(" ", "").replace("\xa0", "").replace(" ", "")
    if not cleaned:
        return None
    if cleaned.count(",") == 1 and "." not in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return int(value) if value.is_integer() and "." not in cleaned and "e" not in cleaned.lower() \
        else value


def _is_code(value) -> bool:
    """« 01 », « 007 » : un code à garder en texte (le zéro de tête compte)."""
    text = str(value).strip()
    return len(text) > 1 and text[0] == "0" and text[1].isdigit()


def _guess_types(fields: list, rows: list) -> list:
    """Type de chaque colonne : entier, décimal ou texte (d'après toutes les valeurs)."""
    types = []
    for index in range(len(fields)):
        values = [row[index] for row in rows if index < len(row) and str(row[index]).strip()]
        numbers = [_number(v) for v in values]
        if not values or any(n is None for n in numbers) or any(_is_code(v) for v in values):
            types.append("text")
        elif all(isinstance(n, int) for n in numbers):
            types.append("integer")
        else:
            types.append("decimal")
    return types


def _convert(rows: list, types: list) -> list:
    converted = []
    for row in rows:
        values = []
        for index, kind in enumerate(types):
            raw = row[index] if index < len(row) else None
            if raw is None or str(raw).strip() == "":
                values.append(None)
            elif kind == "integer":
                values.append(int(_number(raw)))
            elif kind == "decimal":
                values.append(float(_number(raw)))
            else:
                values.append(str(raw).strip())
        converted.append(values)
    return converted


def _unique_names(names: list) -> list:
    result = []
    for index, name in enumerate(names):
        name = str(name or "").strip() or f"colonne_{index + 1}"
        base, number = name, 2
        while name in result:
            name, number = f"{base}_{number}", number + 1
        result.append(name)
    return result


def sheet_names(path: str) -> list:
    """Feuilles d'un classeur Excel ou ODS (liste vide pour un CSV)."""
    if os.path.splitext(path)[1].lower() not in SPREADSHEET_EXTENSIONS:
        return []
    from osgeo import ogr

    dataset = ogr.Open(path)
    if dataset is None:
        raise JoinError(tr("Le classeur « {0} » n'a pas pu être lu.").format(
            os.path.basename(path)))
    return [dataset.GetLayer(i).GetName() for i in range(dataset.GetLayerCount())]


def read_table(path: str, sheet: str = None) -> Table:
    """Lit un CSV (séparateur et encodage devinés) ou une feuille Excel / ODS."""
    if not os.path.isfile(path):
        raise JoinError(tr("Fichier introuvable : {0}").format(path))
    extension = os.path.splitext(path)[1].lower()
    if extension not in TABLE_EXTENSIONS:
        raise JoinError(tr("Format de tableau non pris en charge : {0} (CSV, XLSX, XLS ou ODS)")
                        .format(extension or os.path.basename(path)))
    if extension in SPREADSHEET_EXTENSIONS:
        fields, rows = _read_spreadsheet(path, sheet)
        name = sheet or os.path.splitext(os.path.basename(path))[0]
    else:
        fields, rows = _read_csv(path)
        name = os.path.splitext(os.path.basename(path))[0]
    if not fields:
        raise JoinError(tr("Le tableau « {0} » est vide.").format(name))
    if len(rows) > MAX_ROWS:
        raise JoinError(tr("Le tableau « {0} » a trop de lignes (plus de {1}).")
                        .format(name, MAX_ROWS))
    fields = _unique_names(fields)
    types = _guess_types(fields, rows)
    return Table(name, fields, types, _convert(rows, types))


def _read_csv(path: str):
    encoding = detect_encoding(path)
    with open(path, encoding=_python_encoding(encoding), newline="") as handle:
        text = handle.read()
    delimiter = guess_delimiter(text[:65536])
    rows = [row for row in csv.reader(text.splitlines(), delimiter=delimiter)
            if any(cell.strip() for cell in row)]
    if not rows:
        return [], []
    return [name.strip() for name in rows[0]], rows[1:]


def _read_spreadsheet(path: str, sheet: str = None):
    """Feuille de classeur, lue par GDAL (pilotes XLSX, XLS, ODS ; sans Internet).

    La première ligne donne les noms des colonnes ; les cellules sont relues
    en texte puis typées comme pour un CSV, pour garder « 01 » tel quel.
    """
    from osgeo import gdal, ogr

    gdal.SetConfigOption("OGR_XLSX_HEADERS", "FORCE")
    gdal.SetConfigOption("OGR_ODS_HEADERS", "FORCE")
    gdal.SetConfigOption("OGR_XLSX_FIELD_TYPES", "STRING")
    gdal.SetConfigOption("OGR_ODS_FIELD_TYPES", "STRING")
    try:
        dataset = ogr.Open(path)
        if dataset is None:
            raise JoinError(tr("Le classeur « {0} » n'a pas pu être lu.").format(
                os.path.basename(path)))
        layer = dataset.GetLayerByName(sheet) if sheet else dataset.GetLayer(0)
        if layer is None:
            raise JoinError(tr("Feuille introuvable : {0}").format(sheet))
        definition = layer.GetLayerDefn()
        fields = [definition.GetFieldDefn(i).GetName() for i in range(definition.GetFieldCount())]
        rows = []
        for feature in layer:
            rows.append([feature.GetField(i) if feature.IsFieldSetAndNotNull(i) else ""
                         for i in range(len(fields))])
        return fields, rows
    finally:
        for option in ("OGR_XLSX_HEADERS", "OGR_ODS_HEADERS", "OGR_XLSX_FIELD_TYPES",
                       "OGR_ODS_FIELD_TYPES"):
            gdal.SetConfigOption(option, None)


# ----------------------------------------------------------------------
# Jointure
# ----------------------------------------------------------------------
def join_key(value):
    """Forme de comparaison d'une clé : texte normalisé ; nombres entiers ramenés à
    leur écriture simple (12, « 12 », « 012 », 12.0 → « 12 »)."""
    if value is None or (hasattr(value, "isNull") and value.isNull()):
        return None
    number = _number(value)
    if number is not None and float(number).is_integer():
        return str(int(number))
    key = normalize(str(value))
    return key or None


@dataclass
class JoinReport:
    """Bilan de la jointure."""

    matched: int = 0                     # entités de la couche qui ont trouvé leur ligne
    total: int = 0                       # entités de la couche
    unmatched_features: list = field(default_factory=list)  # leurs clés (exemples)
    unused_rows: list = field(default_factory=list)          # clés du tableau non utilisées
    duplicates: list = field(default_factory=list)           # clés en double dans le tableau
    added_fields: list = field(default_factory=list)

    def lines(self) -> list:
        lines = [tr("{0} entité(s) sur {1} ont trouvé leur ligne dans le tableau.")
                 .format(self.matched, self.total)]
        if self.unmatched_features:
            lines.append(tr("Sans correspondance dans le tableau ({0}) : {1}").format(
                len(self.unmatched_features), _examples(self.unmatched_features)))
        if self.unused_rows:
            lines.append(tr("Lignes du tableau non utilisées ({0}) : {1}").format(
                len(self.unused_rows), _examples(self.unused_rows)))
        if self.duplicates:
            lines.append(tr("Clés en double dans le tableau, première ligne retenue ({0}) : {1}")
                         .format(len(self.duplicates), _examples(self.duplicates)))
        return lines


def _examples(values: list) -> str:
    shown = ", ".join(str(v) for v in values[:MAX_EXAMPLES])
    return shown + ("…" if len(values) > MAX_EXAMPLES else "")


def join_table(layer: QgsVectorLayer, layer_field: str, table: Table, table_field: str,
               fields: list = None, prefix: str = "") -> tuple:
    """Copie ``layer`` en ajoutant les colonnes ``fields`` du tableau ; retourne
    ``(nouvelle couche, JoinReport)``."""
    if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
        raise JoinError(tr("Choisissez une couche vecteur."))
    if layer.fields().indexOf(layer_field) < 0:
        raise JoinError(tr("Champ inconnu dans « {0} » : {1}").format(layer.name(), layer_field))
    key_column = table.column(table_field)
    if fields is None:
        fields = [name for name in table.fields if name != table_field]
    columns = [table.column(name) for name in fields]
    if not columns:
        raise JoinError(tr("Choisissez au moins une colonne à ajouter."))

    # Index du tableau par clé normalisée (première ligne retenue).
    index, original, duplicates = {}, {}, []
    for row in table.rows:
        key = join_key(row[key_column])
        if key is None:
            continue
        if key in index:
            if row[key_column] not in duplicates:
                duplicates.append(row[key_column])
            continue
        index[key] = row
        original[key] = row[key_column]

    # Champs de la nouvelle couche : ceux de la couche, puis ceux du tableau.
    out_fields = QgsFields(layer.fields())
    added = []
    for name, column in zip(fields, columns):
        new_name = prefix + name
        base, number = new_name, 2
        while out_fields.indexOf(new_name) >= 0:
            new_name, number = f"{base}_{number}", number + 1
        out_fields.append(QgsField(new_name, _T[table.types[column]]))
        added.append(new_name)

    if layer.isSpatial():
        uri = f"{QgsWkbTypes.displayString(layer.wkbType())}?crs={layer.crs().authid()}"
    else:
        uri = "None"
    result = QgsVectorLayer(uri, tr("{0} + {1}").format(layer.name(), table.name), "memory")
    provider = result.dataProvider()
    provider.addAttributes(out_fields.toList())
    result.updateFields()

    report = JoinReport(total=layer.featureCount(), duplicates=duplicates, added_fields=added)
    used = set()
    features = []
    for source in layer.getFeatures():
        feature = QgsFeature(result.fields())
        if source.hasGeometry():
            feature.setGeometry(source.geometry())
        attributes = list(source.attributes())
        key = join_key(source[layer_field])
        row = index.get(key) if key is not None else None
        if row is None:
            report.unmatched_features.append(source[layer_field])
            attributes += [None] * len(columns)
        else:
            report.matched += 1
            used.add(key)
            attributes += [row[column] for column in columns]
        feature.setAttributes(attributes)
        features.append(feature)
    provider.addFeatures(features)
    result.updateExtents()
    report.unused_rows = [original[key] for key in index if key not in used]
    result.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
    return result, report


def best_key_column(layer: QgsVectorLayer, layer_field: str, table: Table) -> str:
    """Colonne du tableau dont les valeurs correspondent le mieux à ``layer_field``.

    En cas d'égalité (ou sans aucune correspondance), la colonne de même nom,
    sinon la première.
    """
    if layer.fields().indexOf(layer_field) < 0 or not table.fields:
        return table.fields[0] if table.fields else ""
    keys = {join_key(value) for value in layer.uniqueValues(layer.fields().indexOf(layer_field))}
    keys.discard(None)
    same_name = next((name for name in table.fields
                      if normalize(name) == normalize(layer_field)), table.fields[0])
    best, best_count = same_name, 0
    for index, name in enumerate(table.fields):
        count = sum(1 for row in table.rows if join_key(row[index]) in keys)
        if count > best_count:
            best, best_count = name, count
    return best
