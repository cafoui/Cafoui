"""Risque d'inondation : zones inondables indicatives à partir d'un MNT et des cours d'eau.

Méthode (« hauteur au-dessus de l'eau la plus proche », proche de l'indicateur
HAND des hydrologues, sans modéliser l'écoulement) :

1. les cours d'eau et plans d'eau sont posés sur la grille du MNT ; on lit
   l'altitude du terrain sous l'eau ;
2. cette surface de l'eau est prolongée vers les terres par interpolation
   (``gdal.FillNodata``), jusqu'à une distance maximale ;
3. hauteur = altitude du terrain − altitude de l'eau voisine ;
4. classes : très élevé (≤ 1 m), élevé (≤ 3 m), modéré (≤ 5 m), faible (au-delà).

Variante « écoulement » (``FloodSettings.method = "flow"``, module hydrologie) :
l'eau de chaque cellule suit la plus forte pente (sens D8, cuvettes comblées)
jusqu'à un cours d'eau ; la hauteur est mesurée au-dessus de *ce* cours d'eau,
et la distance maximale est comptée le long du chemin de l'eau. C'est la
méthode HAND proprement dite : plus juste quand deux vallées sont proches.

Le calcul se fait en trois temps, pour ne pas figer l'interface :
``prepare`` (fil principal : lit les couches QGIS), ``compute`` (GDAL et numpy
seulement, peut tourner en arrière-plan), ``load_result`` (fil principal).

Résultat **indicatif** : il ne remplace ni un plan de prévention des risques,
ni une étude hydraulique.
"""

import math
import os
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from qgis.core import (
    Qgis,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeatureRequest,
    QgsField,
    QgsFillSymbol,
    QgsGeometry,
    QgsLineSymbol,
    QgsMarkerSymbol,
    QgsPalettedRasterRenderer,
    QgsPoint,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRendererCategory,
    QgsVectorLayer,
)
from qgis.PyQt.QtGui import QColor

from cafoui.core.attributes import qt_field_types
from cafoui.core.formatting import format_number
from cafoui.core.i18n import tr, tr_noop

# Types de champ sous la forme attendue par cette version de QGIS (QMetaType ou QVariant).
_T = qt_field_types()

if TYPE_CHECKING:  # pour les annotations seulement : numpy reste chargé à la demande
    import numpy

WORK_CRS = "EPSG:32631"
DEFAULT_THRESHOLDS = (1.0, 3.0, 5.0)
DEFAULT_MAX_DISTANCE = 5000.0
MAX_CELLS = 40_000_000       # au-delà, trop lourd pour un PC modeste
WATER = 9                    # valeur des cellules d'eau dans le résultat
NODATA = 0
FLOOD_PROPERTY = "cafoui/flood_zones"
METHODS = ("distance", "flow")
WARNING_TEXT = tr_noop("Carte indicative calculée par CGIS (hauteur au-dessus de l'eau la "
                       "plus proche) : elle ne remplace ni un plan de prévention des risques, "
                       "ni une étude hydraulique.")

# Valeur → (libellé, couleur)
CLASSES = {
    1: (tr_noop("Très élevé"), "#b2182b"),
    2: (tr_noop("Élevé"), "#ef8a62"),
    3: (tr_noop("Modéré"), "#fddbc7"),
    4: (tr_noop("Faible"), "#e0e0e0"),
    WATER: (tr_noop("Cours d'eau / plan d'eau"), "#4393c3"),
}


def class_label(value: int) -> str:
    return tr(CLASSES[value][0]) if value in CLASSES else tr("Hors zone d'étude")


class FloodError(Exception):
    """Erreur du calcul des zones inondables (message en français)."""


@dataclass
class FloodSettings:
    thresholds: tuple = DEFAULT_THRESHOLDS   # m : très élevé, élevé, modéré
    max_distance: float = DEFAULT_MAX_DISTANCE  # m depuis l'eau
    # « distance » : eau la plus proche à vol d'oiseau (méthode d'origine) ;
    # « flow » : eau où arrive réellement l'écoulement (sens D8, module hydrologie).
    method: str = "distance"

    def check(self) -> None:
        if self.method not in METHODS:
            raise FloodError(tr("Méthode inconnue : {0}").format(self.method))
        low, mid, high = self.thresholds
        if not 0 < low < mid < high:
            raise FloodError(tr("Les seuils doivent être croissants et positifs "
                                "(ex. 1 m, 3 m, 5 m)."))
        if self.max_distance <= 0:
            raise FloodError(tr("La distance maximale doit être positive."))


@dataclass
class FloodInput:
    dem_path: str
    dem_band: int
    water_wkts: list
    output_path: str
    settings: FloodSettings
    name: str = ""


@dataclass
class FloodResult:
    path: str
    areas: dict                        # classe → surface en ha
    cell_size: float
    notes: list = field(default_factory=list)

    def table(self) -> tuple:
        """(en-têtes, lignes) : surface par classe, en ha et en % des terres étudiées."""
        land = sum(area for value, area in self.areas.items() if value != WATER)
        rows = []
        for value in (1, 2, 3, 4, WATER):
            area = self.areas.get(value, 0.0)
            share = (area / land * 100) if (land and value != WATER) else None
            rows.append([class_label(value), round(area, 2),
                         round(share, 1) if share is not None else ""])
        return [tr("Classe de risque"), tr("Surface (ha)"), tr("Part des terres (%)")], rows


# ----------------------------------------------------------------------
# 1. Préparation (fil principal)
# ----------------------------------------------------------------------
def _is_meters(crs: QgsCoordinateReferenceSystem) -> bool:
    return crs.isValid() and not crs.isGeographic() and crs.mapUnits() == Qgis.DistanceUnit.Meters


def prepare(dem: QgsRasterLayer, water: QgsVectorLayer, output_path: str,
            settings: FloodSettings = None, project: QgsProject = None) -> FloodInput:
    """Vérifie les entrées et rassemble ce dont ``compute`` a besoin."""
    settings = settings or FloodSettings()
    settings.check()
    if not isinstance(dem, QgsRasterLayer) or not dem.isValid():
        raise FloodError(tr("Choisissez un modèle numérique de terrain (raster) valide."))
    if dem.providerType() != "gdal":
        raise FloodError(tr("« {0} » n'est pas un fichier raster (ex. GeoTIFF).")
                         .format(dem.name()))
    if not isinstance(water, QgsVectorLayer) or not water.isValid():
        raise FloodError(tr("Choisissez une couche de cours d'eau ou de plans d'eau."))
    if water.geometryType() not in (Qgis.GeometryType.Line, Qgis.GeometryType.Polygon):
        raise FloodError(tr("« {0} » doit contenir des lignes (cours d'eau) ou des polygones "
                            "(plans d'eau).").format(water.name()))
    if not output_path:
        raise FloodError(tr("Choisissez le fichier du résultat."))
    if not output_path.lower().endswith((".tif", ".tiff")):
        output_path += ".tif"

    target = dem.crs() if _is_meters(dem.crs()) else QgsCoordinateReferenceSystem(WORK_CRS)
    transform = QgsCoordinateTransform(water.crs(), target,
                                       (project or QgsProject.instance()).transformContext())
    wkts = []
    for feature in water.getFeatures():
        if not feature.hasGeometry():
            continue
        geometry = feature.geometry()
        geometry.transform(transform)
        wkts.append(geometry.asWkt())
    if not wkts:
        raise FloodError(tr("« {0} » ne contient aucune entité.").format(water.name()))
    path = dem.source().split("|")[0]
    return FloodInput(path, 1, wkts, output_path, settings, dem.name())


# ----------------------------------------------------------------------
# 2. Calcul (GDAL et numpy seulement)
# ----------------------------------------------------------------------
def _open_dem(inp: FloodInput, notes: list):
    from osgeo import gdal, osr

    dataset = gdal.Open(inp.dem_path)
    if dataset is None:
        raise FloodError(tr("Impossible de lire le MNT : {0}").format(inp.dem_path))
    srs = osr.SpatialReference(wkt=dataset.GetProjection())
    if not srs.IsProjected() or abs(srs.GetLinearUnits() - 1.0) > 1e-9:
        # MNT en degrés (ex. SRTM) : on le reprojette en UTM 31N.
        dataset = gdal.Warp("", dataset, format="MEM", dstSRS=WORK_CRS,
                            resampleAlg="bilinear")
        if dataset is None:
            raise FloodError(tr("La reprojection du MNT en UTM 31N a échoué."))
        notes.append(tr("Le MNT n'était pas en mètres : il a été reprojeté en UTM 31N "
                        "(EPSG:32631) pour le calcul."))
    return dataset


def _water_mask(dataset, wkts: list) -> "numpy.ndarray":
    """Cellules couvertes par l'eau (lignes : toute cellule touchée)."""
    from osgeo import gdal, ogr, osr

    mask = gdal.GetDriverByName("MEM").Create("", dataset.RasterXSize, dataset.RasterYSize,
                                              1, gdal.GDT_Byte)
    mask.SetGeoTransform(dataset.GetGeoTransform())
    mask.SetProjection(dataset.GetProjection())
    srs = osr.SpatialReference(wkt=dataset.GetProjection())
    source = ogr.GetDriverByName("Memory").CreateDataSource("eau")
    layer = source.CreateLayer("eau", srs)
    for wkt in wkts:
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetGeometry(ogr.CreateGeometryFromWkt(wkt))
        layer.CreateFeature(feature)
    gdal.RasterizeLayer(mask, [1], layer, burn_values=[1], options=["ALL_TOUCHED=TRUE"])
    return mask.GetRasterBand(1).ReadAsArray().astype(bool)


def compute(inp: FloodInput, progress=None) -> FloodResult:
    """Calcule et écrit le raster des classes de risque (GeoTIFF)."""
    # Chargés ici seulement : numpy et GDAL ralentiraient le démarrage de Cafoui.
    import numpy

    def step(value):
        if progress is not None:
            progress(value)

    notes = []
    dataset = _open_dem(inp, notes)
    columns, rows = dataset.RasterXSize, dataset.RasterYSize
    if columns * rows > MAX_CELLS:
        raise FloodError(tr("Le MNT est trop grand ({0} cellules) : découpez-le sur la zone "
                            "d'étude (outil Découpe) ou prenez une résolution moins fine.")
                         .format(format_number(columns * rows)))
    geo = dataset.GetGeoTransform()
    cell = abs(geo[1])
    band = dataset.GetRasterBand(inp.dem_band)
    dem = band.ReadAsArray().astype(numpy.float32)
    nodata = band.GetNoDataValue()
    valid = numpy.isfinite(dem)
    if nodata is not None:
        valid &= dem != numpy.float32(nodata)
    step(15)

    water = _water_mask(dataset, inp.water_wkts) & valid
    if not water.any():
        raise FloodError(tr("Aucun cours d'eau ni plan d'eau ne recouvre le MNT : vérifiez que "
                            "les deux couches se superposent."))
    step(30)

    if inp.settings.method == "flow":
        height, reached = _flow_height(dem, valid, water, cell, inp.settings, step)
    else:
        height, reached = _distance_height(dataset, dem, water, geo, cell, inp.settings)
    step(75)
    return _finish(inp, dataset, geo, valid, water, height, reached, notes, cell, step)


def _flow_height(dem, valid, water, cell, settings, step):
    """Hauteur au-dessus de l'eau où arrive l'écoulement (méthode HAND, sens D8)."""
    import numpy

    from cafoui.core.hydrology import MAX_CELLS as FLOW_MAX_CELLS
    from cafoui.core.hydrology import HydrologyError, flow_grid, height_above_drainage

    if dem.size > FLOW_MAX_CELLS:
        raise FloodError(tr("Le MNT est trop grand pour la méthode « écoulement » ({0} "
                            "cellules, maximum {1}) : découpez-le ou choisissez la méthode "
                            "« eau la plus proche ».").format(format_number(dem.size),
                                                              format_number(FLOW_MAX_CELLS)))
    try:
        grid = flow_grid(dem, valid, cell, lambda share: step(30 + share * 40))
    except HydrologyError as error:
        raise FloodError(str(error)) from None
    height, distance = height_above_drainage(grid, dem, water)
    with numpy.errstate(invalid="ignore"):
        reached = numpy.isfinite(height) & (distance <= settings.max_distance)
    return numpy.where(reached, height, 0.0).astype(numpy.float32), reached


def _distance_height(dataset, dem, water, geo, cell, settings):
    """Hauteur au-dessus de l'eau la plus proche (méthode d'origine)."""
    import numpy
    from osgeo import gdal

    columns, rows = dataset.RasterXSize, dataset.RasterYSize
    # Surface de l'eau : altitude du terrain sous l'eau, prolongée vers les terres.
    fill_nodata = numpy.float32(-99999)
    surface = numpy.where(water, dem, fill_nodata).astype(numpy.float32)
    work = gdal.GetDriverByName("MEM").Create("", columns, rows, 1, gdal.GDT_Float32)
    work.SetGeoTransform(geo)
    work.SetProjection(dataset.GetProjection())
    work_band = work.GetRasterBand(1)
    work_band.SetNoDataValue(float(fill_nodata))
    work_band.WriteArray(surface)
    max_cells = max(1, int(math.ceil(settings.max_distance / cell)))
    gdal.FillNodata(work_band, None, max_cells, 0)
    surface = work_band.ReadAsArray()
    reached = surface != fill_nodata
    return dem - surface, reached


def _finish(inp, dataset, geo, valid, water, height, reached, notes, cell, step):
    """Classes de risque, écriture du GeoTIFF et surfaces."""
    import numpy
    from osgeo import gdal

    columns, rows = dataset.RasterXSize, dataset.RasterYSize
    low, mid, high = inp.settings.thresholds
    classes = numpy.full((rows, columns), NODATA, dtype=numpy.uint8)
    study = valid & reached
    classes[study & (height > high)] = 4
    classes[study & (height <= high)] = 3
    classes[study & (height <= mid)] = 2
    classes[study & (height <= low)] = 1
    classes[water] = WATER
    step(90)

    if os.path.exists(inp.output_path):
        try:
            os.remove(inp.output_path)
        except OSError:
            raise FloodError(tr("Impossible de remplacer « {0} » : est-il ouvert dans un "
                                "autre logiciel ?").format(inp.output_path)) from None
    out = gdal.GetDriverByName("GTiff").Create(inp.output_path, columns, rows, 1, gdal.GDT_Byte,
                                               options=["COMPRESS=LZW"])
    if out is None:
        raise FloodError(tr("Impossible d'écrire « {0} ».").format(inp.output_path))
    out.SetGeoTransform(geo)
    out.SetProjection(dataset.GetProjection())
    out_band = out.GetRasterBand(1)
    out_band.SetNoDataValue(NODATA)
    out_band.WriteArray(classes)
    out.SetMetadataItem("DESCRIPTION", WARNING_TEXT)
    out.FlushCache()
    out = None

    cell_area_ha = abs(geo[1] * geo[5]) / 10_000
    values, counts = numpy.unique(classes, return_counts=True)
    areas = {int(v): float(c) * cell_area_ha for v, c in zip(values, counts) if v != NODATA}
    step(100)
    return FloodResult(inp.output_path, areas, cell, notes)


def flood_zones(dem, water, output_path, settings=None, project=None) -> FloodResult:
    """Raccourci synchrone : ``prepare`` puis ``compute`` (tests, Kpanlingan)."""
    return compute(prepare(dem, water, output_path, settings, project))


# ----------------------------------------------------------------------
# 3. Couche résultat (fil principal)
# ----------------------------------------------------------------------
def load_result(result: FloodResult, name: str = "") -> QgsRasterLayer:
    """Ouvre le raster des classes avec sa légende colorée."""
    layer = QgsRasterLayer(result.path, name or tr("Zones inondables"), "gdal")
    if not layer.isValid():
        raise FloodError(tr("Le résultat n'a pas pu être ouvert : {0}").format(result.path))
    style_flood_layer(layer)
    return layer


def style_flood_layer(layer: QgsRasterLayer) -> None:
    classes = [QgsPalettedRasterRenderer.Class(value, QColor(color), tr(label))
               for value, (label, color) in CLASSES.items()]
    renderer = QgsPalettedRasterRenderer(layer.dataProvider(), 1, classes)
    layer.setRenderer(renderer)
    layer.setOpacity(0.75)
    layer.setCustomProperty(FLOOD_PROPERTY, True)
    metadata = layer.metadata()
    metadata.setAbstract(tr(WARNING_TEXT))
    layer.setMetadata(metadata)


def is_flood_layer(layer) -> bool:
    return isinstance(layer, QgsRasterLayer) and bool(layer.customProperty(FLOOD_PROPERTY, False))


# ----------------------------------------------------------------------
# Éléments exposés
# ----------------------------------------------------------------------
def _worst(values) -> int:
    """Classe la plus grave parmi des valeurs (1 = très élevé), eau et hors zone exclues."""
    land = [int(v) for v in values if v is not None and not math.isnan(v)
            and int(v) in (1, 2, 3, 4)]
    return min(land) if land else NODATA


def exposure(layer: QgsVectorLayer, flood: QgsRasterLayer, project: QgsProject = None) -> tuple:
    """Copie de ``layer`` avec un champ ``risque`` ; et le tableau des effectifs par classe.

    Points : classe sous le point. Lignes : classe la plus grave le long de la
    ligne. Polygones : classe la plus grave dans le polygone.
    """
    if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
        raise FloodError(tr("Choisissez une couche d'éléments (points, lignes ou polygones)."))
    if not isinstance(flood, QgsRasterLayer) or not flood.isValid():
        raise FloodError(tr("Choisissez la couche des zones inondables."))
    context = (project or QgsProject.instance()).transformContext()
    transform = QgsCoordinateTransform(layer.crs(), flood.crs(), context)
    provider = flood.dataProvider()
    cell_x = flood.rasterUnitsPerPixelX()
    cell_y = flood.rasterUnitsPerPixelY()

    result = layer.materialize(QgsFeatureRequest())
    result.setName(tr("{0} — exposition aux inondations").format(layer.name()))
    result.startEditing()
    result.addAttribute(QgsField("risque", _T["text"]))
    result.commitChanges()
    index = result.fields().indexOf("risque")
    geometry_type = layer.geometryType()
    counts = {value: 0 for value in (1, 2, 3, 4, NODATA)}
    changes = {}
    for feature in result.getFeatures():
        if not feature.hasGeometry():
            value = NODATA
        else:
            geometry = feature.geometry()
            geometry.transform(transform)
            if geometry_type == Qgis.GeometryType.Point:
                values = []
                for part in geometry.constParts():
                    sample, ok = provider.sample(part.boundingBox().center(), 1)
                    values.append(sample if ok else None)
                value = _worst(values)
            elif geometry_type == Qgis.GeometryType.Line:
                dense = geometry.densifyByDistance(min(cell_x, cell_y) / 2)
                values = []
                for vertex in dense.vertices():
                    sample, ok = provider.sample(QgsPointXY(vertex.x(), vertex.y()), 1)
                    values.append(sample if ok else None)
                value = _worst(values)
            else:
                value = _polygon_worst(provider, geometry)
        counts[value] = counts.get(value, 0) + 1
        changes[feature.id()] = {index: class_label(value)}
    result.dataProvider().changeAttributeValues(changes)
    _style_exposure(result)
    total = sum(counts.values()) or 1
    rows = [[class_label(v), counts[v], round(counts[v] / total * 100, 1)]
            for v in (1, 2, 3, 4, NODATA)]
    return result, ([tr("Classe de risque"), tr("Nombre"), tr("Part (%)")], rows)


def _polygon_worst(provider, geometry) -> int:
    """Classe la plus grave dans un polygone (lecture du bloc de cellules concerné)."""
    extent = geometry.boundingBox().intersect(provider.extent())
    if extent.isEmpty():
        return NODATA
    full = provider.extent()
    cell_x = full.width() / provider.xSize()
    cell_y = full.height() / provider.ySize()
    columns = max(1, int(round(extent.width() / cell_x)))
    rows = max(1, int(round(extent.height() / cell_y)))
    block = provider.block(1, extent, columns, rows)
    worst = NODATA
    engine = QgsGeometry.createGeometryEngine(geometry.constGet())
    engine.prepareGeometry()
    for row in range(rows):
        y = extent.yMaximum() - (row + 0.5) * extent.height() / rows
        for column in range(columns):
            value = block.value(row, column)
            if block.isNoData(row, column) or int(value) not in (1, 2, 3, 4):
                continue
            if worst and int(value) >= worst:
                continue
            x = extent.xMinimum() + (column + 0.5) * extent.width() / columns
            # Un QgsPoint (et non QgsGeometry(...).constGet()) : le pointeur d'une géométrie
            # temporaire peut être libéré avant l'appel et faire planter Cafoui.
            if engine.contains(QgsPoint(x, y)):
                worst = int(value)
    if worst == NODATA:
        # Polygone plus petit qu'une cellule : classe sous son centre.
        sample, ok = provider.sample(geometry.pointOnSurface().asPoint(), 1)
        worst = _worst([sample if ok else None])
    return worst


def _style_exposure(layer: QgsVectorLayer) -> None:
    categories = []
    for value in (1, 2, 3, 4, NODATA):
        color = CLASSES[value][1] if value in CLASSES else "#9e9e9e"
        geometry_type = layer.geometryType()
        if geometry_type == Qgis.GeometryType.Point:
            symbol = QgsMarkerSymbol.createSimple({"name": "circle", "color": color,
                                                   "size": "3", "outline_color": "#202020",
                                                   "outline_width": "0.4"})
        elif geometry_type == Qgis.GeometryType.Line:
            symbol = QgsLineSymbol.createSimple({"color": color, "width": "1.2"})
        else:
            symbol = QgsFillSymbol.createSimple({"color": color, "outline_color": "#303030",
                                                 "outline_width": "0.2"})
        label = class_label(value)
        categories.append(QgsRendererCategory(label, symbol, label))
    layer.setRenderer(QgsCategorizedSymbolRenderer("risque", categories))
