"""Rasters et imagerie : statistiques zonales, calculatrice, NDVI, reclassification, découpe.

Tout passe par GDAL et numpy, chargés seulement à l'usage (démarrage rapide).
Les grands rasters sont lus **par blocs de lignes** : la mémoire reste faible
même sur un PC modeste.

- **Statistiques zonales** : pour chaque polygone, moyenne, minimum, maximum,
  somme, écart-type, nombre de cellules et valeur majoritaire d'une bande. Le
  résultat est une **copie** de la couche de zones : l'original n'est pas modifié.
  Une cellule compte si son centre est dans le polygone (un polygone plus petit
  qu'une cellule prend la cellule qu'il touche).
- **Calculatrice** : expression sur des bandes, ex. ``("image@4" - "image@3") /
  ("image@4" + "image@3")``. Les rasters sont ramenés sur la grille du premier.
- **NDVI** : (PIR − Rouge) / (PIR + Rouge), de −1 à 1.
- **Reclassification** : tranches [min ; max[ → nouvelle valeur.
- **Découpe** : selon des polygones (ou une commune du Bénin), avec ``gdal.Warp``.
"""

import ast
import math
import os
import re
import tempfile
from dataclasses import dataclass, field

from qgis.core import (
    Qgis,
    QgsCoordinateTransform,
    QgsFeature,
    QgsGeometry,
    QgsPalettedRasterRenderer,
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtGui import QColor

from cafoui.core.attributes import make_field
from cafoui.core.formatting import format_number
from cafoui.core.i18n import tr, tr_noop

MAX_CELLS = 40_000_000          # au-delà : découper d'abord (PC modestes)
BLOCK_ROWS = 512                # lignes lues à la fois
NODATA = -9999.0                # valeur « sans donnée » des résultats
RASTER_PROPERTY = "cafoui/raster_result"


class RasterError(Exception):
    """Erreur expliquée à l'utilisateur, en français."""


# ----------------------------------------------------------------------
# Vérifications communes
# ----------------------------------------------------------------------
def raster_path(layer, max_cells: int = MAX_CELLS) -> str:
    """Chemin du fichier raster ; refuse ce que GDAL ne peut pas lire."""
    if not isinstance(layer, QgsRasterLayer) or not layer.isValid():
        raise RasterError(tr("Choisissez une couche raster valide."))
    if layer.providerType() != "gdal":
        raise RasterError(tr("« {0} » n'est pas un fichier raster (ex. GeoTIFF).")
                          .format(layer.name()))
    if max_cells and layer.width() * layer.height() > max_cells:
        raise RasterError(tr("« {0} » est trop grand pour ce calcul ({1} cellules) : "
                             "découpez-le d'abord sur votre zone.")
                          .format(layer.name(), format_number(layer.width() * layer.height())))
    return layer.source().split("|")[0]


def _check_band(layer: QgsRasterLayer, band: int) -> int:
    band = int(band)
    if not 1 <= band <= layer.bandCount():
        raise RasterError(tr("La bande {0} n'existe pas dans « {1} » ({2} bande(s)).")
                          .format(band, layer.name(), layer.bandCount()))
    return band


def band_label(layer: QgsRasterLayer, band: int) -> str:
    """« Bande 3 » ou « Bande 3 : Red » si le fichier nomme ses bandes."""
    name = ""
    try:
        name = layer.dataProvider().generateBandName(band)
        description = layer.dataProvider().bandDescription(band)
    except AttributeError:
        description = ""
    text = tr("Bande {0}").format(band)
    if description and description not in (name, text):
        text = tr("{0} : {1}").format(text, description)
    return text


def output_path(path: str, extension: str = ".tif") -> str:
    if not path:
        raise RasterError(tr("Choisissez le fichier du résultat."))
    if not path.lower().endswith((".tif", ".tiff")):
        path += extension
    folder = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(folder):
        raise RasterError(tr("Le dossier « {0} » n'existe pas.").format(folder))
    return path


def _open(path: str):
    from osgeo import gdal

    dataset = gdal.Open(path)
    if dataset is None:
        raise RasterError(tr("GDAL ne peut pas lire « {0} ».").format(path))
    return dataset


def _create_like(reference, path: str, data_type=None, bands: int = 1):
    """GeoTIFF compressé, même grille et même projection que ``reference``."""
    from osgeo import gdal

    driver = gdal.GetDriverByName("GTiff")
    options = ["COMPRESS=LZW", "TILED=YES", "BIGTIFF=IF_SAFER"]
    target = driver.Create(path, reference.RasterXSize, reference.RasterYSize, bands,
                           data_type if data_type is not None else gdal.GDT_Float32,
                           options=options)
    if target is None:
        raise RasterError(tr("Impossible d'écrire « {0} ».").format(path))
    target.SetGeoTransform(reference.GetGeoTransform())
    target.SetProjection(reference.GetProjection())
    return target


def _load(path: str, name: str) -> QgsRasterLayer:
    layer = QgsRasterLayer(path, name, "gdal")
    if not layer.isValid():
        raise RasterError(tr("Le fichier « {0} » n'a pas pu être ouvert.").format(path))
    return layer


def _valid_mask(values, nodata):
    import numpy

    mask = numpy.isfinite(values)
    if nodata is not None:
        mask &= values != nodata
    return mask


# ----------------------------------------------------------------------
# 20a — Statistiques zonales
# ----------------------------------------------------------------------
ZONAL_STATS = ("mean", "min", "max", "sum", "std", "count", "majority")
ZONAL_FIELDS = {"mean": "moyenne", "min": "minimum", "max": "maximum", "sum": "somme",
                "std": "ecart_type", "count": "nb_cellules", "majority": "majorite"}
ZONAL_LABELS = {
    "mean": tr_noop("Moyenne"), "min": tr_noop("Minimum"), "max": tr_noop("Maximum"),
    "sum": tr_noop("Somme"), "std": tr_noop("Écart-type"), "count": tr_noop("Nombre de cellules"),
    "majority": tr_noop("Valeur majoritaire"),
}


@dataclass
class ZonalReport:
    zones: int = 0
    empty: int = 0             # zones hors du raster ou sans valeur
    stats: tuple = ()
    fields: list = field(default_factory=list)

    def message(self) -> str:
        text = tr("Statistiques calculées pour {0} zone(s).").format(self.zones)
        if self.empty:
            text += " " + tr("{0} zone(s) sans valeur (hors du raster ou sans donnée).") \
                .format(self.empty)
        return text


def compute_stats(values, stats=ZONAL_STATS) -> dict:
    """Statistiques d'un tableau de valeurs valides (numpy) ; ``None`` si vide."""
    import numpy

    result = {}
    count = int(values.size)
    for stat in stats:
        if count == 0:
            result[stat] = 0 if stat == "count" else None
        elif stat == "count":
            result[stat] = count
        elif stat == "mean":
            result[stat] = float(values.mean())
        elif stat == "min":
            result[stat] = float(values.min())
        elif stat == "max":
            result[stat] = float(values.max())
        elif stat == "sum":
            result[stat] = float(values.sum())
        elif stat == "std":
            result[stat] = float(values.std())
        elif stat == "majority":
            uniques, counts = numpy.unique(values, return_counts=True)
            result[stat] = float(uniques[int(numpy.argmax(counts))])  # la plus petite si égalité
    return result


def _field_names(stats, prefix: str, existing) -> list:
    names = []
    taken = {name.lower() for name in existing}
    for stat in stats:
        base = f"{prefix}{ZONAL_FIELDS[stat]}"
        name, number = base, 2
        while name.lower() in taken:
            name = f"{base}_{number}"
            number += 1
        taken.add(name.lower())
        names.append(name)
    return names


def _zone_mask(geometry: QgsGeometry, geotransform, window, all_touched: bool):
    """Masque (numpy, booléen) des cellules de ``window`` couvertes par ``geometry``."""
    from osgeo import gdal, ogr

    x_off, y_off, width, height = window
    driver = gdal.GetDriverByName("MEM")
    target = driver.Create("", width, height, 1, gdal.GDT_Byte)
    origin_x, size_x, _, origin_y, _, size_y = geotransform
    target.SetGeoTransform((origin_x + x_off * size_x, size_x, 0,
                            origin_y + y_off * size_y, 0, size_y))
    source = ogr.GetDriverByName("Memory").CreateDataSource("")
    layer = source.CreateLayer("zone", geom_type=ogr.wkbMultiPolygon)
    feature = ogr.Feature(layer.GetLayerDefn())
    feature.SetGeometry(ogr.CreateGeometryFromWkb(bytes(geometry.asWkb())))
    layer.CreateFeature(feature)
    options = ["ALL_TOUCHED=TRUE"] if all_touched else []
    gdal.RasterizeLayer(target, [1], layer, burn_values=[1], options=options)
    return target.GetRasterBand(1).ReadAsArray().astype(bool)


def _window(rect, geotransform, width: int, height: int):
    """Fenêtre de cellules (x, y, largeur, hauteur) couvrant ``rect``, ou ``None``."""
    origin_x, size_x, _, origin_y, _, size_y = geotransform
    x0 = math.floor((rect.xMinimum() - origin_x) / size_x)
    x1 = math.ceil((rect.xMaximum() - origin_x) / size_x)
    y0 = math.floor((rect.yMaximum() - origin_y) / size_y)   # size_y < 0
    y1 = math.ceil((rect.yMinimum() - origin_y) / size_y)
    x0, x1 = max(0, x0), min(width, max(x1, x0 + 1))
    y0, y1 = max(0, y0), min(height, max(y1, y0 + 1))
    if x0 >= x1 or y0 >= y1:
        return None
    return x0, y0, x1 - x0, y1 - y0


def zonal_values(raster: QgsRasterLayer, band: int, geometry: QgsGeometry, dataset=None):
    """Valeurs valides de la bande sous ``geometry`` (déjà dans le SCR du raster)."""
    import numpy

    dataset = dataset or _open(raster_path(raster, max_cells=0))
    geotransform = dataset.GetGeoTransform()
    if geotransform[2] or geotransform[4]:
        raise RasterError(tr("Les rasters tournés ne sont pas pris en charge."))
    window = _window(geometry.boundingBox(), geotransform, dataset.RasterXSize,
                     dataset.RasterYSize)
    if window is None:
        return numpy.empty(0)
    data_band = dataset.GetRasterBand(band)
    values = data_band.ReadAsArray(*window).astype(numpy.float64)
    valid = _valid_mask(values, data_band.GetNoDataValue())
    mask = _zone_mask(geometry, geotransform, window, all_touched=False)
    if not mask.any():                       # zone plus petite qu'une cellule
        mask = _zone_mask(geometry, geotransform, window, all_touched=True)
    return values[mask & valid]


def zonal_statistics(zones: QgsVectorLayer, raster: QgsRasterLayer, band: int = 1,
                     stats=ZONAL_STATS, prefix: str = "", only_selected: bool = False,
                     project: QgsProject = None) -> tuple:
    """Copie en mémoire de ``zones`` avec un champ par statistique ; retourne (couche, bilan)."""
    from cafoui.core.geoprocessing import TEMPORARY_RESULT_PROPERTY

    if not isinstance(zones, QgsVectorLayer) or not zones.isValid() \
            or zones.geometryType() != Qgis.GeometryType.Polygon:
        raise RasterError(tr("Choisissez une couche de polygones pour les zones."))
    path = raster_path(raster, max_cells=0)
    band = _check_band(raster, band)
    stats = tuple(stat for stat in ZONAL_STATS if stat in stats)
    if not stats:
        raise RasterError(tr("Choisissez au moins une statistique."))
    if only_selected and not zones.selectedFeatureCount():
        raise RasterError(tr("Aucune entité n'est sélectionnée dans « {0} ».")
                          .format(zones.name()))
    project = project or QgsProject.instance()
    transform = QgsCoordinateTransform(zones.crs(), raster.crs(), project.transformContext())
    dataset = _open(path)

    kind = QgsWkbTypes.displayString(zones.wkbType())
    result = QgsVectorLayer(f"{kind}?crs={zones.crs().authid()}",
                            tr("{0} — statistiques de {1}").format(zones.name(), raster.name()),
                            "memory")
    names = _field_names(stats, prefix, zones.fields().names())
    fields = zones.fields().toList()
    for stat, name in zip(stats, names):
        fields.append(make_field(name, "integer" if stat == "count" else "decimal"))
    result.dataProvider().addAttributes(fields)
    result.updateFields()

    report = ZonalReport(stats=stats, fields=names)
    features = zones.getSelectedFeatures() if only_selected else zones.getFeatures()
    copies = []
    for feature in features:
        report.zones += 1
        values_by_stat = dict.fromkeys(stats)
        if feature.hasGeometry() and not feature.geometry().isEmpty():
            geometry = QgsGeometry(feature.geometry())
            try:
                geometry.transform(transform)
            except Exception:  # noqa: BLE001 - transformation impossible : zone vide
                geometry = QgsGeometry()
            if not geometry.isEmpty():
                values_by_stat = compute_stats(zonal_values(raster, band, geometry, dataset),
                                               stats)
        if not values_by_stat.get("count", 1) or all(
                values_by_stat[s] is None for s in stats if s != "count"):
            report.empty += 1
        copy = QgsFeature(result.fields())
        copy.setGeometry(feature.geometry())
        copy.setAttributes(list(feature.attributes()) + [values_by_stat[s] for s in stats])
        copies.append(copy)
    result.dataProvider().addFeatures(copies)
    result.updateExtents()
    result.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
    return result, report


# ----------------------------------------------------------------------
# 20b — Calculatrice raster
# ----------------------------------------------------------------------
_REFERENCE = re.compile(r'"([^"]+)@(\d+)"')
_FUNCTIONS = ("abs", "sqrt", "ln", "log10", "exp", "sin", "cos", "tan", "min", "max",
              "round", "floor", "ceil")


@dataclass(frozen=True)
class Reference:
    layer_name: str
    band: int

    @property
    def text(self) -> str:
        return f'"{self.layer_name}@{self.band}"'


def references(expression: str) -> list:
    """Bandes citées dans l'expression, dans l'ordre (sans doublon)."""
    seen = []
    for name, band in _REFERENCE.findall(expression or ""):
        reference = Reference(name, int(band))
        if reference not in seen:
            seen.append(reference)
    return seen


def _to_python(expression: str, refs: list) -> str:
    """Expression de la calculatrice → expression Python (analysée ensuite, jamais exécutée)."""
    text = expression
    for index, reference in enumerate(refs):
        text = text.replace(reference.text, f" r{index} ")
    text = re.sub(r"(?<![<>!=])=(?!=)", "==", text)
    text = text.replace("^", "**").replace("<>", "!=")
    text = re.sub(r"\bAND\b|\bET\b", " and ", text, flags=re.IGNORECASE)
    text = re.sub(r"\bOR\b|\bOU\b", " or ", text, flags=re.IGNORECASE)
    text = re.sub(r"\bNOT\b|\bNON\b", " not ", text, flags=re.IGNORECASE)
    return re.sub(r"(\d),(\d)", r"\1.\2", text)


_ALLOWED_NODES = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Compare, ast.BoolOp, ast.Name,
                  ast.Constant, ast.Call, ast.Load, ast.Add, ast.Sub, ast.Mult, ast.Div,
                  ast.Pow, ast.Mod, ast.USub, ast.UAdd, ast.Not, ast.And, ast.Or, ast.Lt,
                  ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq)


def parse_expression(expression: str):
    """Vérifie l'expression ; retourne (arbre, références). Message clair si elle est fausse."""
    if not (expression or "").strip():
        raise RasterError(tr("L'expression est vide."))
    refs = references(expression)
    if not refs:
        raise RasterError(tr('Citez au moins une bande, sous la forme "nom de la couche@1".'))
    try:
        tree = ast.parse(_to_python(expression, refs).strip(), mode="eval")
    except SyntaxError:
        raise RasterError(tr("Expression incorrecte : vérifiez les parenthèses et les "
                             "opérateurs.")) from None
    names = {f"r{i}" for i in range(len(refs))}
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise RasterError(tr("Expression incorrecte : élément non permis."))
        if isinstance(node, ast.Name) and node.id not in names and node.id not in _FUNCTIONS:
            raise RasterError(tr("Nom inconnu dans l'expression : {0}. Les bandes s'écrivent "
                                 '"nom@1", entre guillemets.').format(node.id))
        if isinstance(node, ast.Call) and (not isinstance(node.func, ast.Name)
                                           or node.func.id not in _FUNCTIONS):
            raise RasterError(tr("Fonction inconnue. Fonctions permises : {0}.")
                              .format(", ".join(_FUNCTIONS)))
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
            raise RasterError(tr("Expression incorrecte : seuls les nombres sont permis."))
    return tree, refs


def _evaluate(node, arrays: dict):
    """Évalue l'arbre avec numpy (opérations cellule par cellule)."""
    import numpy

    if isinstance(node, ast.Expression):
        return _evaluate(node.body, arrays)
    if isinstance(node, ast.Constant):
        return float(node.value)
    if isinstance(node, ast.Name):
        return arrays[node.id]
    if isinstance(node, ast.UnaryOp):
        value = _evaluate(node.operand, arrays)
        if isinstance(node.op, ast.USub):
            return -value
        if isinstance(node.op, ast.Not):
            return numpy.logical_not(value).astype(numpy.float64)
        return value
    if isinstance(node, ast.BinOp):
        left, right = _evaluate(node.left, arrays), _evaluate(node.right, arrays)
        operations = {ast.Add: numpy.add, ast.Sub: numpy.subtract, ast.Mult: numpy.multiply,
                      ast.Div: numpy.true_divide, ast.Pow: numpy.power, ast.Mod: numpy.mod}
        return operations[type(node.op)](left, right)
    if isinstance(node, ast.Compare):
        comparisons = {ast.Lt: numpy.less, ast.LtE: numpy.less_equal, ast.Gt: numpy.greater,
                       ast.GtE: numpy.greater_equal, ast.Eq: numpy.equal,
                       ast.NotEq: numpy.not_equal}
        result, left = True, _evaluate(node.left, arrays)
        for operator, comparator in zip(node.ops, node.comparators):
            right = _evaluate(comparator, arrays)
            result = numpy.logical_and(result, comparisons[type(operator)](left, right))
            left = right
        return numpy.asarray(result, dtype=numpy.float64)
    if isinstance(node, ast.BoolOp):
        combine = numpy.logical_and if isinstance(node.op, ast.And) else numpy.logical_or
        values = [_evaluate(value, arrays) for value in node.values]
        result = values[0]
        for value in values[1:]:
            result = combine(result, value)
        return numpy.asarray(result, dtype=numpy.float64)
    if isinstance(node, ast.Call):
        args = [_evaluate(argument, arrays) for argument in node.args]
        functions = {"abs": numpy.abs, "sqrt": numpy.sqrt, "ln": numpy.log,
                     "log10": numpy.log10, "exp": numpy.exp, "sin": numpy.sin,
                     "cos": numpy.cos, "tan": numpy.tan, "min": numpy.minimum,
                     "max": numpy.maximum, "round": numpy.round, "floor": numpy.floor,
                     "ceil": numpy.ceil}
        expected = 2 if node.func.id in ("min", "max") else 1
        if len(args) != expected:
            raise RasterError(tr("{0}() attend {1} argument(s).").format(node.func.id, expected))
        return functions[node.func.id](*args)
    raise RasterError(tr("Expression incorrecte."))  # pragma: no cover


def _on_grid(layer: QgsRasterLayer, reference_dataset):
    """``layer`` ramené (si besoin) sur la grille de ``reference_dataset`` (VRT, sans copie)."""
    from osgeo import gdal

    path = raster_path(layer, max_cells=0)
    dataset = _open(path)
    same = (dataset.RasterXSize == reference_dataset.RasterXSize
            and dataset.RasterYSize == reference_dataset.RasterYSize
            and all(abs(a - b) < 1e-9 for a, b in zip(dataset.GetGeoTransform(),
                                                      reference_dataset.GetGeoTransform()))
            and dataset.GetProjection() == reference_dataset.GetProjection())
    if same:
        return dataset
    x0, size_x, _, y0, _, size_y = reference_dataset.GetGeoTransform()
    bounds = (x0, y0 + size_y * reference_dataset.RasterYSize,
              x0 + size_x * reference_dataset.RasterXSize, y0)
    warped = gdal.Warp("", dataset, format="VRT", outputBounds=bounds,
                       width=reference_dataset.RasterXSize, height=reference_dataset.RasterYSize,
                       dstSRS=reference_dataset.GetProjection(), resampleAlg="bilinear")
    if warped is None:
        raise RasterError(tr("« {0} » ne peut pas être ramené sur la grille du calcul.")
                          .format(layer.name()))
    return warped


def resolve_references(refs: list, layers) -> list:
    """Couches raster des références (``layers`` : projet ou dict nom → couche)."""
    found = []
    for reference in refs:
        if isinstance(layers, dict):
            candidates = [layers[reference.layer_name]] if reference.layer_name in layers else []
        else:
            candidates = [layer for layer in layers.mapLayersByName(reference.layer_name)
                          if isinstance(layer, QgsRasterLayer)]
        if not candidates:
            raise RasterError(tr("Raster inconnu dans l'expression : « {0} ».")
                              .format(reference.layer_name))
        if len(candidates) > 1:
            raise RasterError(tr("Plusieurs rasters s'appellent « {0} ».")
                              .format(reference.layer_name))
        _check_band(candidates[0], reference.band)
        found.append(candidates[0])
    return found


def raster_calculator(expression: str, layers, path: str, name: str = None,
                      feedback=None) -> QgsRasterLayer:
    """Calcule ``expression`` cellule par cellule ; GeoTIFF sur la grille du premier raster.

    Une cellule sans donnée dans une bande citée, ou un calcul impossible
    (division par zéro…), donne « sans donnée » (−9999).
    """
    import numpy

    tree, refs = parse_expression(expression)
    sources = resolve_references(refs, layers)
    raster_path(sources[0])                      # taille raisonnable
    path = output_path(path)
    reference_dataset = _open(raster_path(sources[0]))
    datasets = [_on_grid(layer, reference_dataset) for layer in sources]
    width, height = reference_dataset.RasterXSize, reference_dataset.RasterYSize
    target = _create_like(reference_dataset, path)
    out_band = target.GetRasterBand(1)
    out_band.SetNoDataValue(NODATA)
    with numpy.errstate(all="ignore"):
        for row in range(0, height, BLOCK_ROWS):
            rows = min(BLOCK_ROWS, height - row)
            arrays, valid = {}, numpy.ones((rows, width), dtype=bool)
            for index, (dataset, reference) in enumerate(zip(datasets, refs)):
                band = dataset.GetRasterBand(reference.band)
                values = band.ReadAsArray(0, row, width, rows).astype(numpy.float64)
                valid &= _valid_mask(values, band.GetNoDataValue())
                arrays[f"r{index}"] = values
            result = numpy.broadcast_to(_evaluate(tree, arrays), (rows, width)).astype(
                numpy.float64)
            valid &= numpy.isfinite(result)
            out_band.WriteArray(numpy.where(valid, result, NODATA).astype(numpy.float32), 0, row)
            if feedback is not None:
                feedback(int(100 * (row + rows) / height))
    out_band.FlushCache()
    target = None
    layer = _load(path, name or tr("Calcul raster"))
    layer.setCustomProperty(RASTER_PROPERTY, "calculator")
    return layer


def ndvi_expression(red: QgsRasterLayer, red_band: int, nir: QgsRasterLayer,
                    nir_band: int) -> str:
    r, n = Reference(red.name(), red_band).text, Reference(nir.name(), nir_band).text
    return f"({n} - {r}) / ({n} + {r})"


def ndvi(red: QgsRasterLayer, red_band: int, nir: QgsRasterLayer, nir_band: int,
         path: str, feedback=None) -> QgsRasterLayer:
    """NDVI = (PIR − Rouge) / (PIR + Rouge) : végétation dense vers 1, sol nu vers 0,
    eau en dessous de 0. Style rouge → jaune → vert, de −1 à 1."""
    from cafoui.core.symbology import apply_raster_ramp

    _check_band(red, red_band)
    _check_band(nir, nir_band)
    if red.id() == nir.id() and red_band == nir_band:
        raise RasterError(tr("Les bandes rouge et proche infrarouge doivent être différentes."))
    layers = {red.name(): red, nir.name(): nir}
    if red.name() == nir.name() and red.id() != nir.id():
        raise RasterError(tr("Les deux rasters portent le même nom : renommez l'un d'eux."))
    layer = raster_calculator(ndvi_expression(red, red_band, nir, nir_band), layers, path,
                              name=tr("NDVI"), feedback=feedback)
    apply_raster_ramp(layer, "ndvi", minimum=-1.0, maximum=1.0)
    layer.setCustomProperty(RASTER_PROPERTY, "ndvi")
    return layer


# Bandes usuelles (rouge, proche infrarouge) des images courantes, pour pré-remplir.
SENSOR_BANDS = {
    "sentinel2": (tr_noop("Sentinel-2 (B4, B8)"), 4, 8),
    "landsat89": (tr_noop("Landsat 8–9 (B4, B5)"), 4, 5),
    "rgbnir": (tr_noop("Image R, V, B, PIR (bandes 1 et 4)"), 1, 4),
}


# ----------------------------------------------------------------------
# Reclassification
# ----------------------------------------------------------------------
@dataclass
class Rule:
    minimum: float = None      # None : pas de borne basse
    maximum: float = None      # None : pas de borne haute (sinon exclue)
    value: float = 0.0
    label: str = ""


def check_rules(rules: list) -> list:
    if not rules:
        raise RasterError(tr("Ajoutez au moins une classe."))
    for number, rule in enumerate(rules, start=1):
        if rule.minimum is not None and rule.maximum is not None \
                and not rule.minimum < rule.maximum:
            raise RasterError(tr("Classe {0} : le minimum doit être inférieur au maximum.")
                              .format(number))
        if rule.value is None or not math.isfinite(float(rule.value)):
            raise RasterError(tr("Classe {0} : nouvelle valeur manquante.").format(number))
    return rules


def equal_interval_rules(minimum: float, maximum: float, classes: int) -> list:
    """``classes`` tranches égales de ``minimum`` à ``maximum`` → 1, 2, 3…"""
    if classes < 1 or not minimum < maximum:
        raise RasterError(tr("Intervalle ou nombre de classes incorrect."))
    step = (maximum - minimum) / classes
    rules = []
    for index in range(classes):
        low = minimum + index * step
        high = None if index == classes - 1 else minimum + (index + 1) * step
        rules.append(Rule(None if index == 0 else low, high, index + 1))
    return rules


def reclassify(raster: QgsRasterLayer, band: int, rules: list, path: str,
               keep_others: bool = False, feedback=None) -> QgsRasterLayer:
    """Chaque tranche [min ; max[ prend la nouvelle valeur ; la première règle qui convient
    l'emporte. Les autres cellules deviennent « sans donnée » (ou gardent leur valeur
    si ``keep_others``)."""
    import numpy
    from osgeo import gdal

    source = raster_path(raster)
    band = _check_band(raster, band)
    check_rules(rules)
    path = output_path(path)
    dataset = _open(source)
    width, height = dataset.RasterXSize, dataset.RasterYSize
    in_band = dataset.GetRasterBand(band)
    nodata = in_band.GetNoDataValue()
    integers = all(float(rule.value).is_integer() for rule in rules) and not keep_others
    target = _create_like(dataset, path, gdal.GDT_Int32 if integers else gdal.GDT_Float32)
    out_band = target.GetRasterBand(1)
    out_band.SetNoDataValue(NODATA)
    for row in range(0, height, BLOCK_ROWS):
        rows = min(BLOCK_ROWS, height - row)
        values = in_band.ReadAsArray(0, row, width, rows).astype(numpy.float64)
        valid = _valid_mask(values, nodata)
        result = numpy.where(valid, values, NODATA) if keep_others else \
            numpy.full(values.shape, NODATA)
        done = ~valid
        for rule in rules:
            match = valid & ~done
            if rule.minimum is not None:
                match &= values >= rule.minimum
            if rule.maximum is not None:
                match &= values < rule.maximum
            result[match] = rule.value
            done |= match
        out_band.WriteArray(result.astype(numpy.int32 if integers else numpy.float32), 0, row)
        if feedback is not None:
            feedback(int(100 * (row + rows) / height))
    out_band.FlushCache()
    target = None
    layer = _load(path, tr("{0} (reclassé)").format(raster.name()))
    style_classes(layer, rules)
    layer.setCustomProperty(RASTER_PROPERTY, "reclassify")
    return layer


def short_number(value: float) -> str:
    """« 2,5 », « 10 », « 0,125 » : sans zéros inutiles."""
    text = format_number(float(value), 6)
    return text.rstrip("0").rstrip(",") if "," in text else text


def rule_label(rule: Rule) -> str:
    if rule.label:
        return rule.label
    low = None if rule.minimum is None else short_number(rule.minimum)
    high = None if rule.maximum is None else short_number(rule.maximum)
    if low is None and high is None:
        return tr("Toutes les valeurs")
    if low is None:
        return tr("moins de {0}").format(high)
    if high is None:
        return tr("{0} et plus").format(low)
    return tr("{0} à {1}").format(low, high)


def style_classes(layer: QgsRasterLayer, rules: list) -> None:
    """Une couleur par nouvelle valeur (vert → jaune → rouge), légende lisible."""
    from cafoui.core.symbology import make_ramp

    values = []
    for rule in rules:
        if rule.value not in [v for v, _ in values]:
            values.append((rule.value, rule_label(rule)))
    ramp = make_ramp("vert_rouge")
    classes = []
    for index, (value, label) in enumerate(values):
        color = ramp.color(index / max(1, len(values) - 1)) if len(values) > 1 else \
            QColor("#2e8b57")
        classes.append(QgsPalettedRasterRenderer.Class(
            float(value), color, tr("{0} — {1}").format(short_number(value), label)))
    renderer = QgsPalettedRasterRenderer(layer.dataProvider(), 1, classes)
    layer.setRenderer(renderer)
    layer.triggerRepaint()


# ----------------------------------------------------------------------
# 20c — Découpe d'un raster
# ----------------------------------------------------------------------
def mask_geometry(mask: QgsVectorLayer, only_selected: bool = False) -> QgsGeometry:
    """Union des polygones de ``mask`` (sélection seulement si demandé), dans son SCR."""
    if not isinstance(mask, QgsVectorLayer) or not mask.isValid() \
            or mask.geometryType() != Qgis.GeometryType.Polygon:
        raise RasterError(tr("La découpe demande une couche de polygones."))
    if only_selected and not mask.selectedFeatureCount():
        raise RasterError(tr("Aucune entité n'est sélectionnée dans « {0} ».")
                          .format(mask.name()))
    features = mask.getSelectedFeatures() if only_selected else mask.getFeatures()
    geometries = [f.geometry() for f in features if f.hasGeometry() and not f.geometry().isEmpty()]
    if not geometries:
        raise RasterError(tr("« {0} » ne contient aucun polygone.").format(mask.name()))
    geometry = QgsGeometry.unaryUnion(geometries)
    if geometry.isNull() or geometry.isEmpty():
        raise RasterError(tr("Les polygones de « {0} » sont inutilisables (géométries "
                             "invalides ?).").format(mask.name()))
    return geometry


def clip_raster(raster: QgsRasterLayer, path: str, mask: QgsVectorLayer = None,
                only_selected: bool = False, geometry: QgsGeometry = None, mask_crs=None,
                name: str = None, project: QgsProject = None) -> QgsRasterLayer:
    """Découpe ``raster`` selon des polygones (``mask``) ou une géométrie (``geometry``
    dans ``mask_crs``). Hors des polygones : « sans donnée ». Le style est conservé."""
    from osgeo import gdal, ogr, osr

    source = raster_path(raster, max_cells=0)
    path = output_path(path)
    if geometry is None:
        geometry = mask_geometry(mask, only_selected)
        mask_crs = mask.crs()
    project = project or QgsProject.instance()
    geometry = QgsGeometry(geometry)
    if mask_crs is not None and mask_crs != raster.crs():
        geometry.transform(QgsCoordinateTransform(mask_crs, raster.crs(),
                                                  project.transformContext()))
    if not geometry.boundingBox().intersects(raster.extent()):
        raise RasterError(tr("La zone de découpe ne recouvre pas « {0} ».").format(raster.name()))

    folder = tempfile.mkdtemp(prefix="cgis-decoupe-")
    cutline = os.path.join(folder, "zone.gpkg")
    try:
        data_source = ogr.GetDriverByName("GPKG").CreateDataSource(cutline)
        srs = osr.SpatialReference()
        srs.ImportFromWkt(raster.crs().toWkt())
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        cut_layer = data_source.CreateLayer("zone", srs, ogr.wkbMultiPolygon)
        feature = ogr.Feature(cut_layer.GetLayerDefn())
        feature.SetGeometry(ogr.CreateGeometryFromWkb(bytes(geometry.asWkb())))
        cut_layer.CreateFeature(feature)
        feature = cut_layer = data_source = None

        dataset = _open(source)
        nodata = dataset.GetRasterBand(1).GetNoDataValue()
        if nodata is None:
            data_type = dataset.GetRasterBand(1).DataType
            nodata = 0 if data_type == gdal.GDT_Byte else NODATA
        result = gdal.Warp(path, dataset, cutlineDSName=cutline, cropToCutline=True,
                           dstNodata=nodata, creationOptions=["COMPRESS=LZW", "TILED=YES"])
        if result is None:
            raise RasterError(tr("GDAL n'a pas pu découper « {0} ».").format(raster.name()))
        result = dataset = None
    finally:
        for file_name in os.listdir(folder):
            try:
                os.remove(os.path.join(folder, file_name))
            except OSError:
                pass
        try:
            os.rmdir(folder)
        except OSError:
            pass
    layer = _load(path, name or tr("{0} (découpé)").format(raster.name()))
    _copy_style(raster, layer)
    return layer


def clip_raster_to_commune(raster: QgsRasterLayer, commune: str, path: str,
                           project: QgsProject = None) -> QgsRasterLayer:
    """Découpe ``raster`` sur une commune du Bénin (limites intégrées à CGIS)."""
    from cafoui.core.benin import BoundariesError, commune_geometry, resolve_commune

    try:
        official = resolve_commune(commune).name
        geometry = commune_geometry(official, raster.crs(), project)
    except BoundariesError as error:
        raise RasterError(str(error)) from None
    return clip_raster(raster, path, geometry=geometry, mask_crs=raster.crs(),
                       name=tr("{0} — {1}").format(raster.name(), official), project=project)


def _copy_style(source: QgsRasterLayer, target: QgsRasterLayer) -> None:
    """Reprend le rendu du raster d'origine (couleurs, étirement) si possible."""
    try:
        renderer = source.renderer().clone() if source.renderer() else None
        if renderer is not None and target.bandCount() == source.bandCount():
            target.setRenderer(renderer)
    except Exception:  # noqa: BLE001,S110 - rendu par défaut de QGIS en dernier recours
        pass
