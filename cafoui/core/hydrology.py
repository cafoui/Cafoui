"""Hydrologie à partir d'un MNT : sens de l'écoulement, cours d'eau, bassins versants.

Méthode (classique en hydrologie de surface, écrite ici avec numpy seul) :

1. **Comblement des cuvettes** (« Priority-Flood + ε », R. Barnes et al., 2014) :
   chaque cuvette du MNT est remplie jusqu'à son point de débordement, avec une
   très légère pente (ε) pour que l'eau sache toujours où aller ;
2. **Sens de l'écoulement D8** : chaque cellule envoie son eau vers celle de ses
   8 voisines où la pente descend le plus (codes 1 à 8, 0 = sortie du MNT) ;
3. **Accumulation** : nombre de cellules (donc surface) dont l'eau passe par
   chaque cellule ;
4. **Cours d'eau** : cellules qui drainent plus qu'un seuil (en km²), tracés en
   lignes avec leur **ordre de Strahler** (1 = ruisseau de tête ; deux cours
   d'ordre n qui se rejoignent donnent un cours d'ordre n + 1) ;
5. **Bassins versants** : tout ce qui s'écoule vers un exutoire (point cliqué ou
   couche de points, accroché au cours d'eau le plus proche), ou tous les grands
   bassins qui sortent du MNT ;
6. **Hauteur au-dessus du drainage** (HAND) : altitude d'une cellule moins celle
   du cours d'eau où son eau arrive ; utilisée par le module inondation.

Comme le module inondation, le calcul se fait en trois temps : ``prepare`` (fil
principal, lit les couches QGIS), ``compute`` (GDAL et numpy seulement, peut
tourner en arrière-plan), ``load_result`` (fil principal).

Les boucles de comblement et d'accumulation sont en Python pur (scipy n'est pas
toujours installé avec QGIS) : d'où une limite de taille plus basse que pour les
autres calculs raster. Un MNT SRTM de 30 m couvrant une commune passe largement.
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
    QgsFillSymbol,
    QgsGraduatedSymbolRenderer,
    QgsLineSymbol,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRendererCategory,
    QgsRendererRange,
    QgsVectorLayer,
)
from qgis.PyQt.QtGui import QColor

from cafoui.core.formatting import format_number
from cafoui.core.i18n import tr

if TYPE_CHECKING:  # pour les annotations seulement : numpy reste chargé à la demande
    import numpy

WORK_CRS = "EPSG:32631"
MAX_CELLS = 6_000_000            # boucles Python : au-delà, trop long sur un PC modeste
DEFAULT_THRESHOLD_KM2 = 1.0      # surface drainée minimale d'un cours d'eau
DEFAULT_SNAP_DISTANCE = 150.0    # m : accrochage d'un exutoire au cours d'eau
HYDRO_PROPERTY = "cafoui/hydrology"   # « streams », « basins », « accumulation »…
NODATA_DIRECTION = 255
# Codes D8 (même ordre que TauDEM, logiciel libre) : 1 = est, puis sens inverse
# des aiguilles d'une montre. (ligne, colonne) de la voisine.
DIRECTIONS = ((0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1), (1, 0), (1, 1))
DIRECTION_LABELS = ("E", "NE", "N", "NO", "O", "SO", "S", "SE")
STRAHLER_WIDTHS = (0.3, 0.5, 0.8, 1.1, 1.5, 2.0, 2.6, 3.2)
BASIN_COLORS = ("#8dd3c7", "#ffffb3", "#bebada", "#fb8072", "#80b1d3", "#fdb462",
                "#b3de69", "#fccde5", "#d9d9d9", "#bc80bd", "#ccebc5", "#ffed6f")


class HydrologyError(Exception):
    """Erreur expliquée à l'utilisateur, en français."""


# ----------------------------------------------------------------------
# 1. Calculs sur la grille (numpy et Python, sans QGIS)
# ----------------------------------------------------------------------
@dataclass
class FlowGrid:
    """Résultat du comblement et du sens de l'écoulement, pour une grille."""
    rows: int
    columns: int
    valid: "numpy.ndarray"           # bool (rows, columns)
    filled: "numpy.ndarray"          # float64, cuvettes comblées (+ ε)
    down: "numpy.ndarray"            # int64 à plat : indice de la cellule aval, -1 = sortie
    direction: "numpy.ndarray"       # uint8 : codes 1–8, 0 = sortie, 255 = sans donnée
    order: "numpy.ndarray"           # indices à plat, de l'amont (haut) vers l'aval
    accumulation: "numpy.ndarray" = None   # nombre de cellules drainées (à plat)
    cell_size: float = 1.0

    @property
    def cell_area(self) -> float:
        return self.cell_size * self.cell_size

    def index(self, row: int, column: int) -> int:
        return row * self.columns + column

    def row_column(self, index: int) -> tuple:
        return divmod(int(index), self.columns)


def _compact(values, code: str):
    """Copie d'un tableau numpy en ``array.array`` (``"d"`` : réels, ``"q"`` : entiers).

    Les boucles Python lisent et écrivent cellule par cellule : une liste Python
    prendrait 4 à 5 fois plus de mémoire (un objet par nombre) que ce tableau
    compact, pour une vitesse comparable."""
    from array import array

    import numpy

    dtype = numpy.float64 if code == "d" else numpy.int64
    out = array(code)
    out.frombytes(numpy.ascontiguousarray(values, dtype=dtype).tobytes())
    return out


def _to_numpy(values, code: str):
    import numpy

    return numpy.frombuffer(values, dtype=numpy.float64 if code == "d" else numpy.int64).copy()


def _padded(array, value):
    import numpy

    out = numpy.full((array.shape[0] + 2, array.shape[1] + 2), value, dtype=array.dtype)
    out[1:-1, 1:-1] = array
    return out


def fill_depressions(dem: "numpy.ndarray", valid: "numpy.ndarray", progress=None):
    """Comble les cuvettes (Priority-Flood + ε) ; retourne un tableau float64.

    Après comblement, toute cellule valide a un chemin strictement descendant
    jusqu'au bord du MNT (ou jusqu'à une cellule sans donnée)."""
    import heapq
    from collections import deque

    import numpy

    rows, columns = dem.shape
    width = columns + 2
    padded_valid = _padded(valid, False)
    z = numpy.where(padded_valid, _padded(dem.astype(numpy.float64), 0.0), 0.0)
    # Graines : cellules valides au bord, ou voisines d'une cellule sans donnée.
    edge = numpy.zeros_like(padded_valid)
    for dr, dc in DIRECTIONS:
        shifted = numpy.roll(numpy.roll(padded_valid, -dr, axis=0), -dc, axis=1)
        edge |= ~shifted
    edge &= padded_valid
    flat_z = _compact(z.ravel(), "d")
    del z
    closed = bytearray((~padded_valid).ravel().astype(numpy.uint8).tobytes())
    seeds = numpy.flatnonzero(edge.ravel()).tolist()
    offsets = [dr * width + dc for dr, dc in DIRECTIONS]
    heap = [(flat_z[i], i) for i in seeds]
    heapq.heapify(heap)
    for i in seeds:
        closed[i] = 1
    pit = deque()
    nextafter = math.nextafter
    inf = math.inf
    heappush, heappop = heapq.heappush, heapq.heappop
    total = int(valid.sum()) or 1
    done = 0
    while heap or pit:
        if pit:
            cell = pit.popleft()
            level = flat_z[cell]
        else:
            level, cell = heappop(heap)
        done += 1
        if progress is not None and not done & 0xFFFF:
            progress(done / total)
        raised = nextafter(level, inf)
        for offset in offsets:
            neighbour = cell + offset
            if closed[neighbour]:
                continue
            closed[neighbour] = 1
            if flat_z[neighbour] <= level:
                flat_z[neighbour] = raised      # fond de cuvette : relevé juste au-dessus
                pit.append(neighbour)
            else:
                heappush(heap, (flat_z[neighbour], neighbour))
    filled = _to_numpy(flat_z, "d").reshape(rows + 2, width)[1:-1, 1:-1]
    return numpy.where(valid, filled, numpy.nan)


def flow_directions(filled: "numpy.ndarray", valid: "numpy.ndarray", cell_size: float = 1.0):
    """Sens D8 : (codes uint8, indice aval à plat). La pente diagonale tient compte
    de la distance √2."""
    import numpy

    rows, columns = filled.shape
    padded = _padded(numpy.where(valid, filled, numpy.inf), numpy.inf)
    best = numpy.zeros((rows, columns), dtype=numpy.float64)
    code = numpy.zeros((rows, columns), dtype=numpy.uint8)
    for k, (dr, dc) in enumerate(DIRECTIONS):
        neighbour = padded[1 + dr:1 + dr + rows, 1 + dc:1 + dc + columns]
        distance = cell_size * (math.sqrt(2.0) if dr and dc else 1.0)
        with numpy.errstate(invalid="ignore"):
            drop = filled - neighbour
            drop /= distance
        better = valid & (drop > best)
        best = numpy.where(better, drop, best)
        code = numpy.where(better, k + 1, code)
    code = numpy.where(valid, code, NODATA_DIRECTION).astype(numpy.uint8)
    down = numpy.full(rows * columns, -1, dtype=numpy.int64)
    flat_code = code.ravel()
    for k, (dr, dc) in enumerate(DIRECTIONS):
        cells = numpy.flatnonzero(flat_code == k + 1)
        down[cells] = cells + (dr * columns + dc)
    return code, down


def flow_grid(dem: "numpy.ndarray", valid: "numpy.ndarray", cell_size: float,
              progress=None) -> FlowGrid:
    """Comblement, sens de l'écoulement et accumulation, en une fois."""
    import numpy

    rows, columns = dem.shape
    if not valid.any():
        raise HydrologyError(tr("Le MNT ne contient aucune altitude valide."))
    filled = fill_depressions(dem, valid,
                              (lambda share: progress(share * 0.6)) if progress else None)
    direction, down = flow_directions(filled, valid, cell_size)
    flat = filled.ravel()
    cells = numpy.flatnonzero(valid.ravel())
    # De l'amont vers l'aval : altitudes comblées décroissantes (strictes le long d'un
    # écoulement, grâce à ε).
    order = cells[numpy.argsort(-flat[cells], kind="stable")]
    grid = FlowGrid(rows, columns, valid, filled, down, direction, order, cell_size=cell_size)
    if progress is not None:
        progress(0.7)
    grid.accumulation = accumulate(grid)
    if progress is not None:
        progress(0.8)
    return grid


def accumulate(grid: FlowGrid, weights=None) -> "numpy.ndarray":
    """Nombre de cellules (ou somme des poids) qui s'écoulent par chaque cellule,
    elle-même comprise."""
    import numpy

    size = grid.rows * grid.columns
    if weights is None:
        accumulation = _compact(numpy.where(grid.valid.ravel(), 1.0, 0.0), "d")
    else:
        accumulation = _compact(numpy.where(grid.valid.ravel(), weights.ravel(), 0.0), "d")
    down = _compact(grid.down, "q")
    for cell in _compact(grid.order, "q"):
        target = down[cell]
        if target >= 0:
            accumulation[target] += accumulation[cell]
    return _to_numpy(accumulation, "d")[:size]


def threshold_cells(grid: FlowGrid, threshold_km2: float) -> float:
    """Seuil en km² converti en nombre de cellules (au moins 2)."""
    if threshold_km2 <= 0:
        raise HydrologyError(tr("Le seuil des cours d'eau doit être positif."))
    return max(2.0, threshold_km2 * 1_000_000 / grid.cell_area)


@dataclass
class StreamLink:
    """Tronçon de cours d'eau, d'une source ou d'un confluent au suivant."""
    cells: list                 # indices à plat, de l'amont vers l'aval
    order: int = 1              # ordre de Strahler
    upstream_cells: float = 0.0  # cellules drainées au bas du tronçon


def stream_links(grid: FlowGrid, threshold: float) -> list:
    """Découpe le réseau (accumulation ≥ ``threshold`` cellules) en tronçons, avec
    leur ordre de Strahler."""
    import numpy

    accumulation = grid.accumulation
    stream = grid.valid.ravel() & (accumulation >= threshold)
    down = grid.down
    has_down = stream & (down >= 0)
    sources = numpy.flatnonzero(has_down)
    indegree = numpy.bincount(down[sources], minlength=down.size)
    # Un tronçon commence à une source (aucun affluent) ou à un confluent (2 ou plus).
    starts = stream & (indegree != 1)
    stream_list = bytearray(stream.astype(numpy.uint8).tobytes())
    start_list = bytearray(starts.astype(numpy.uint8).tobytes())
    down_list = _compact(down, "q")
    filled = grid.filled.ravel()
    start_cells = numpy.flatnonzero(starts)
    start_cells = start_cells[numpy.argsort(-filled[start_cells], kind="stable")].tolist()

    incoming = {}               # cellule de départ → ordres des tronçons qui y arrivent
    links = []
    for start in start_cells:
        orders = incoming.get(start, [])
        if orders:
            top = max(orders)
            order = top + 1 if orders.count(top) >= 2 else top
        else:
            order = 1
        cells = [start]
        cell = start
        while True:
            target = down_list[cell]
            if target < 0 or not stream_list[target]:
                break
            cells.append(target)
            if start_list[target]:
                incoming.setdefault(target, []).append(order)
                break
            cell = target
        last_own = cells[-2] if len(cells) > 1 and start_list[cells[-1]] else cells[-1]
        links.append(StreamLink(cells, order, float(accumulation[last_own])))
    return links


def snap_outlet(grid: FlowGrid, row: int, column: int, radius_cells: int) -> int:
    """Cellule de plus forte accumulation autour de (row, column) : l'exutoire est
    ainsi posé sur le cours d'eau, même si le point est un peu à côté."""
    import numpy

    top, bottom = max(0, row - radius_cells), min(grid.rows, row + radius_cells + 1)
    left, right = max(0, column - radius_cells), min(grid.columns, column + radius_cells + 1)
    window = grid.accumulation.reshape(grid.rows, grid.columns)[top:bottom, left:right]
    valid = grid.valid[top:bottom, left:right]
    if not valid.any():
        return -1
    masked = numpy.where(valid, window, -1.0)
    best = int(numpy.argmax(masked))
    best_row, best_column = divmod(best, right - left)
    return (top + best_row) * grid.columns + left + best_column


def label_basins(grid: FlowGrid, outlets: list) -> "numpy.ndarray":
    """Numéro du bassin de chaque cellule (0 = aucun) ; ``outlets`` : indices à plat,
    le bassin n° k + 1 se jette dans ``outlets[k]``. Un exutoire en amont d'un autre
    découpe un sous-bassin."""
    import numpy

    labels = _compact(numpy.zeros(grid.rows * grid.columns), "q")
    for number, outlet in enumerate(outlets, start=1):
        if outlet >= 0:
            labels[outlet] = number
    down = _compact(grid.down, "q")
    for cell in _compact(grid.order[::-1], "q"):   # de l'aval vers l'amont
        if not labels[cell]:
            target = down[cell]
            if target >= 0:
                labels[cell] = labels[target]
    return _to_numpy(labels, "q").astype(numpy.int32).reshape(grid.rows, grid.columns)


def edge_outlets(grid: FlowGrid, threshold: float) -> list:
    """Sorties du MNT qui drainent au moins ``threshold`` cellules, de la plus grande
    à la plus petite."""
    import numpy

    outlets = numpy.flatnonzero(grid.valid.ravel() & (grid.down < 0)
                                & (grid.accumulation >= threshold))
    return outlets[numpy.argsort(-grid.accumulation[outlets], kind="stable")].tolist()


def height_above_drainage(grid: FlowGrid, dem: "numpy.ndarray", drains: "numpy.ndarray"):
    """(hauteur, distance) : pour chaque cellule, altitude moins celle de la cellule
    de ``drains`` où son eau arrive, et longueur du chemin (en mètres) ; NaN si l'eau
    sort du MNT sans rencontrer de drain."""
    import numpy

    size = grid.rows * grid.columns
    drain_flat = bytearray((drains & grid.valid).ravel().astype(numpy.uint8).tobytes())
    dem_flat = _compact(dem.ravel(), "d")
    down = _compact(grid.down, "q")
    columns = grid.columns
    diagonal = grid.cell_size * math.sqrt(2.0)
    straight = grid.cell_size
    nan = math.nan
    level = _compact(numpy.full(size, nan), "d")
    distance = _compact(numpy.full(size, nan), "d")
    for cell in _compact(grid.order[::-1], "q"):    # l'aval est déjà connu
        if drain_flat[cell]:
            level[cell] = dem_flat[cell]
            distance[cell] = 0.0
            continue
        target = down[cell]
        if target >= 0:
            level[cell] = level[target]
            step = straight if (target - cell) in (1, -1, columns, -columns) else diagonal
            distance[cell] = distance[target] + step
    level = _to_numpy(level, "d").reshape(grid.rows, grid.columns)
    distance = _to_numpy(distance, "d").reshape(grid.rows, grid.columns)
    height = numpy.maximum(dem.astype(numpy.float64) - level, 0.0)
    return height, distance


# ----------------------------------------------------------------------
# 2. Préparation (fil principal)
# ----------------------------------------------------------------------
@dataclass
class Outlet:
    x: float                    # dans le SCR du MNT de travail (mètres)
    y: float
    name: str = ""


@dataclass
class HydroInput:
    dem_path: str
    output_path: str            # GeoPackage (cours d'eau ou bassins)
    task: str                   # « streams » ou « basins »
    threshold_km2: float = DEFAULT_THRESHOLD_KM2
    outlets: list = field(default_factory=list)      # vide : grands bassins automatiques
    snap_distance: float = DEFAULT_SNAP_DISTANCE
    accumulation_path: str = ""  # GeoTIFF facultatif (surface drainée, km²)
    direction_path: str = ""     # GeoTIFF facultatif (codes D8)
    work_crs: str = ""           # SCR des exutoires (celui du calcul)
    name: str = ""


@dataclass
class HydroResult:
    task: str
    path: str
    count: int                  # tronçons ou bassins
    rasters: dict = field(default_factory=dict)      # « accumulation », « direction » → chemin
    notes: list = field(default_factory=list)
    max_order: int = 0
    total_km: float = 0.0
    areas_km2: list = field(default_factory=list)    # (nom, surface) par bassin

    def message(self) -> str:
        if self.task == "streams":
            text = tr("{0} tronçons de cours d'eau ({1} km, ordre de Strahler jusqu'à {2}).") \
                .format(self.count, format_number(self.total_km, 1), self.max_order)
        else:
            text = tr("{0} bassin(s) versant(s).").format(self.count)
            if self.areas_km2:
                text += " " + "; ".join(
                    tr("{0} : {1} km²").format(name, format_number(area, 2))
                    for name, area in self.areas_km2[:5])
        return " ".join([text] + self.notes)


def _is_meters(crs: QgsCoordinateReferenceSystem) -> bool:
    return crs.isValid() and not crs.isGeographic() and crs.mapUnits() == Qgis.DistanceUnit.Meters


def work_crs(dem: QgsRasterLayer) -> QgsCoordinateReferenceSystem:
    """SCR du calcul : celui du MNT s'il est en mètres, sinon UTM 31N."""
    return dem.crs() if _is_meters(dem.crs()) else QgsCoordinateReferenceSystem(WORK_CRS)


def _output(path: str, extension: str) -> str:
    if not path:
        raise HydrologyError(tr("Choisissez le fichier du résultat."))
    if not path.lower().endswith(extension):
        path += extension
    folder = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(folder):
        raise HydrologyError(tr("Le dossier « {0} » n'existe pas.").format(folder))
    return path


def check_dem(dem) -> str:
    """Chemin du MNT ; refuse ce que GDAL ne peut pas lire ou qui est trop grand."""
    if not isinstance(dem, QgsRasterLayer) or not dem.isValid():
        raise HydrologyError(tr("Choisissez un modèle numérique de terrain (raster) valide."))
    if dem.providerType() != "gdal":
        raise HydrologyError(tr("« {0} » n'est pas un fichier raster (ex. GeoTIFF).")
                             .format(dem.name()))
    cells = dem.width() * dem.height()
    if cells > MAX_CELLS:
        raise HydrologyError(tr("« {0} » est trop grand pour l'hydrologie ({1} cellules, "
                                "maximum {2}) : découpez-le sur votre zone (onglet Imagerie, "
                                "Découper un raster).")
                             .format(dem.name(), format_number(cells), format_number(MAX_CELLS)))
    return dem.source().split("|")[0]


def outlets_from_points(points: list, crs: QgsCoordinateReferenceSystem,
                        dem: QgsRasterLayer, project: QgsProject = None) -> list:
    """``points`` : liste de (QgsPointXY, nom) dans ``crs`` → exutoires dans le SCR de
    calcul."""
    transform = QgsCoordinateTransform(crs, work_crs(dem),
                                       (project or QgsProject.instance()).transformContext())
    outlets = []
    for point, name in points:
        projected = transform.transform(QgsPointXY(point))
        outlets.append(Outlet(projected.x(), projected.y(), str(name or "")))
    return outlets


def outlets_from_layer(layer: QgsVectorLayer, dem: QgsRasterLayer, name_field: str = "",
                       only_selected: bool = False, project: QgsProject = None) -> list:
    """Exutoires lus dans une couche de points (un bassin par point)."""
    if not isinstance(layer, QgsVectorLayer) or not layer.isValid() \
            or layer.geometryType() != Qgis.GeometryType.Point:
        raise HydrologyError(tr("Choisissez une couche de points (les exutoires)."))
    features = layer.selectedFeatures() if only_selected else layer.getFeatures()
    points = []
    for number, feature in enumerate(features, start=1):
        if not feature.hasGeometry():
            continue
        geometry = feature.geometry()
        point = geometry.asMultiPoint()[0] if geometry.isMultipart() else geometry.asPoint()
        name = feature[name_field] if name_field else None
        if name is None or str(name) in ("", "NULL"):
            name = tr("Bassin {0}").format(number)
        points.append((point, name))
    if not points:
        if only_selected:
            raise HydrologyError(tr("Aucun point n'est sélectionné dans « {0} ».")
                                 .format(layer.name()))
        raise HydrologyError(tr("« {0} » ne contient aucun point.").format(layer.name()))
    return outlets_from_points(points, layer.crs(), dem, project)


def prepare(dem: QgsRasterLayer, output_path: str, task: str = "streams",
            threshold_km2: float = DEFAULT_THRESHOLD_KM2, outlets: list = None,
            snap_distance: float = DEFAULT_SNAP_DISTANCE, accumulation_path: str = "",
            direction_path: str = "") -> HydroInput:
    """Vérifie les entrées et rassemble ce dont ``compute`` a besoin."""
    if task not in ("streams", "basins"):
        raise HydrologyError(tr("Calcul hydrologique inconnu : {0}").format(task))
    path = check_dem(dem)
    if threshold_km2 <= 0:
        raise HydrologyError(tr("Le seuil des cours d'eau doit être positif."))
    if snap_distance < 0:
        raise HydrologyError(tr("La distance d'accrochage ne peut pas être négative."))
    output_path = _output(output_path, ".gpkg")
    accumulation_path = _output(accumulation_path, ".tif") if accumulation_path else ""
    direction_path = _output(direction_path, ".tif") if direction_path else ""
    return HydroInput(path, output_path, task, threshold_km2, list(outlets or []),
                      snap_distance, accumulation_path, direction_path,
                      work_crs(dem).toWkt(), dem.name())


# ----------------------------------------------------------------------
# 3. Calcul (GDAL et numpy seulement)
# ----------------------------------------------------------------------
def open_dem(path: str, notes: list, band: int = 1):
    """(jeu GDAL, altitudes float64, cellules valides) ; reprojette en UTM 31N un MNT
    qui n'est pas en mètres."""
    import numpy
    from osgeo import gdal, osr

    dataset = gdal.Open(path)
    if dataset is None:
        raise HydrologyError(tr("Impossible de lire le MNT : {0}").format(path))
    srs = osr.SpatialReference(wkt=dataset.GetProjection())
    if not srs.IsProjected() or abs(srs.GetLinearUnits() - 1.0) > 1e-9:
        dataset = gdal.Warp("", dataset, format="MEM", dstSRS=WORK_CRS, resampleAlg="bilinear")
        if dataset is None:
            raise HydrologyError(tr("La reprojection du MNT en UTM 31N a échoué."))
        notes.append(tr("Le MNT n'était pas en mètres : il a été reprojeté en UTM 31N "
                        "(EPSG:32631) pour le calcul."))
    if dataset.RasterXSize * dataset.RasterYSize > MAX_CELLS:
        raise HydrologyError(tr("Le MNT est trop grand ({0} cellules) : découpez-le sur la "
                                "zone d'étude.").format(
                                    format_number(dataset.RasterXSize * dataset.RasterYSize)))
    geo = dataset.GetGeoTransform()
    if abs(abs(geo[1]) - abs(geo[5])) > abs(geo[1]) * 0.01 or geo[2] or geo[4]:
        notes.append(tr("Cellules non carrées : la taille moyenne est utilisée."))
    raster_band = dataset.GetRasterBand(band)
    dem = raster_band.ReadAsArray().astype(numpy.float64)
    nodata = raster_band.GetNoDataValue()
    valid = numpy.isfinite(dem)
    if nodata is not None:
        valid &= dem != nodata
    return dataset, dem, valid


def _cell_size(dataset) -> float:
    geo = dataset.GetGeoTransform()
    return (abs(geo[1]) + abs(geo[5])) / 2.0


def _cell_center(dataset, index: int, columns: int) -> tuple:
    geo = dataset.GetGeoTransform()
    row, column = divmod(int(index), columns)
    return (geo[0] + (column + 0.5) * geo[1] + (row + 0.5) * geo[2],
            geo[3] + (column + 0.5) * geo[4] + (row + 0.5) * geo[5])


def _write_raster(dataset, array, path: str, data_type, nodata) -> str:
    from osgeo import gdal

    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            raise HydrologyError(tr("Impossible de remplacer « {0} » : est-il ouvert dans un "
                                    "autre logiciel ?").format(path)) from None
    out = gdal.GetDriverByName("GTiff").Create(path, array.shape[1], array.shape[0], 1,
                                               data_type, options=["COMPRESS=LZW"])
    if out is None:
        raise HydrologyError(tr("Impossible d'écrire « {0} ».").format(path))
    out.SetGeoTransform(dataset.GetGeoTransform())
    out.SetProjection(dataset.GetProjection())
    band = out.GetRasterBand(1)
    band.SetNoDataValue(nodata)
    band.WriteArray(array)
    out.FlushCache()
    out = None
    return path


def _new_gpkg(path: str, layer_name: str, dataset, geometry_type):
    from osgeo import ogr, osr

    driver = ogr.GetDriverByName("GPKG")
    if os.path.exists(path):
        try:
            driver.DeleteDataSource(path)
        except RuntimeError:
            pass
        if os.path.exists(path):
            raise HydrologyError(tr("Impossible de remplacer « {0} » : est-il ouvert dans un "
                                    "autre logiciel ?").format(path))
    target = driver.CreateDataSource(path)
    if target is None:
        raise HydrologyError(tr("Impossible d'écrire « {0} ».").format(path))
    srs = osr.SpatialReference()
    srs.ImportFromWkt(dataset.GetProjection())
    return target, target.CreateLayer(layer_name, srs, geometry_type)


def write_streams(dataset, grid: FlowGrid, links: list, path: str) -> tuple:
    """GeoPackage des tronçons ; retourne (nombre, longueur totale en km, ordre max)."""
    from osgeo import ogr

    target, layer = _new_gpkg(path, "cours_eau", dataset, ogr.wkbLineString)
    for name, kind in (("ordre", ogr.OFTInteger), ("longueur_m", ogr.OFTReal),
                       ("bassin_km2", ogr.OFTReal)):
        layer.CreateField(ogr.FieldDefn(name, kind))
    definition = layer.GetLayerDefn()
    total = 0.0
    max_order = 0
    count = 0
    layer.StartTransaction()
    for link in links:
        if len(link.cells) < 2:
            continue            # une seule cellule (sortie du MNT) : pas de ligne
        line = ogr.Geometry(ogr.wkbLineString)
        for cell in link.cells:
            x, y = _cell_center(dataset, cell, grid.columns)
            line.AddPoint_2D(x, y)
        length = line.Length()
        feature = ogr.Feature(definition)
        feature.SetGeometry(line)
        feature.SetField("ordre", int(link.order))
        feature.SetField("longueur_m", round(length, 1))
        feature.SetField("bassin_km2", round(link.upstream_cells * grid.cell_area / 1e6, 3))
        layer.CreateFeature(feature)
        total += length
        max_order = max(max_order, link.order)
        count += 1
    layer.CommitTransaction()
    del layer, target           # ferme le GeoPackage (écrit sur le disque)
    return count, total / 1000.0, max_order


def write_basins(dataset, grid: FlowGrid, labels, names: list, path: str,
                 outlets: list = None) -> list:
    """GeoPackage des bassins (un polygone, ou multipolygone, par bassin) ; retourne
    [(nom, surface km²)]. ``surface_km2`` : surface propre du bassin (sans les
    sous-bassins d'exutoires situés en amont) ; ``amont_km2`` : toute la surface
    drainée à l'exutoire."""
    import numpy
    from osgeo import gdal, ogr, osr

    memory = gdal.GetDriverByName("MEM").Create("", grid.columns, grid.rows, 1, gdal.GDT_Int32)
    memory.SetGeoTransform(dataset.GetGeoTransform())
    memory.SetProjection(dataset.GetProjection())
    band = memory.GetRasterBand(1)
    band.WriteArray(labels)
    srs = osr.SpatialReference(wkt=dataset.GetProjection())
    source = ogr.GetDriverByName("Memory").CreateDataSource("bassins")
    pieces = source.CreateLayer("bassins", srs, ogr.wkbPolygon)
    pieces.CreateField(ogr.FieldDefn("numero", ogr.OFTInteger))
    gdal.Polygonize(band, band, pieces, 0, ["8CONNECTED=8"])

    geometries = {}
    for feature in pieces:
        number = feature.GetField("numero")
        if number <= 0:
            continue
        geometries.setdefault(number, []).append(feature.GetGeometryRef().Clone())
    counts = numpy.bincount(labels.ravel(), minlength=len(names) + 1)

    target, layer = _new_gpkg(path, "bassins_versants", dataset, ogr.wkbMultiPolygon)
    for name, kind in (("numero", ogr.OFTInteger), ("nom", ogr.OFTString),
                       ("surface_km2", ogr.OFTReal), ("amont_km2", ogr.OFTReal)):
        layer.CreateField(ogr.FieldDefn(name, kind))
    definition = layer.GetLayerDefn()
    areas = []
    layer.StartTransaction()
    for number in sorted(geometries):
        merged = ogr.Geometry(ogr.wkbMultiPolygon)
        for polygon in geometries[number]:
            merged.AddGeometry(polygon)
        merged = merged.UnionCascaded() if merged.GetGeometryCount() > 1 else merged
        merged = ogr.ForceToMultiPolygon(merged)
        area = float(counts[number]) * grid.cell_area / 1e6
        name = names[number - 1] if number - 1 < len(names) else str(number)
        feature = ogr.Feature(definition)
        feature.SetGeometry(merged)
        feature.SetField("numero", number)
        feature.SetField("nom", name)
        feature.SetField("surface_km2", round(area, 3))
        if outlets is not None and number - 1 < len(outlets):
            upstream = grid.accumulation[outlets[number - 1]] * grid.cell_area / 1e6
            feature.SetField("amont_km2", round(float(upstream), 3))
        layer.CreateFeature(feature)
        areas.append((name, area))
    layer.CommitTransaction()
    del layer, target
    return areas


def compute(inp: HydroInput, progress=None) -> HydroResult:
    """Calcule le réseau ou les bassins et écrit les fichiers demandés."""
    import numpy
    from osgeo import gdal

    def step(value):
        if progress is not None:
            progress(value)

    notes = []
    dataset, dem, valid = open_dem(inp.dem_path, notes)
    step(5)
    cell_size = _cell_size(dataset)
    grid = flow_grid(dem, valid, cell_size,
                     lambda share: step(5 + share * 80))
    threshold = threshold_cells(grid, inp.threshold_km2)
    rasters = {}
    if inp.accumulation_path:
        surface = numpy.where(valid.ravel(), grid.accumulation * grid.cell_area / 1e6, -1.0)
        rasters["accumulation"] = _write_raster(
            dataset, surface.reshape(grid.rows, grid.columns).astype(numpy.float32),
            inp.accumulation_path, gdal.GDT_Float32, -1.0)
    if inp.direction_path:
        rasters["direction"] = _write_raster(dataset, grid.direction, inp.direction_path,
                                             gdal.GDT_Byte, NODATA_DIRECTION)
    step(88)

    if inp.task == "streams":
        links = stream_links(grid, threshold)
        if not links:
            raise HydrologyError(tr("Aucun cours d'eau : aucune cellule ne draine {0} km². "
                                    "Baissez le seuil.").format(
                                        format_number(inp.threshold_km2, 2)))
        count, total_km, max_order = write_streams(dataset, grid, links, inp.output_path)
        if count == 0:
            raise HydrologyError(tr("Aucun cours d'eau : baissez le seuil."))
        step(100)
        return HydroResult("streams", inp.output_path, count, rasters, notes, max_order,
                           total_km)

    # Bassins versants
    if inp.outlets:
        geo = dataset.GetGeoTransform()
        radius = max(0, int(round(inp.snap_distance / cell_size)))
        cells, names = [], []
        outside = 0
        for outlet in inp.outlets:
            column = int(math.floor((outlet.x - geo[0]) / geo[1]))
            row = int(math.floor((outlet.y - geo[3]) / geo[5]))
            if not (0 <= row < grid.rows and 0 <= column < grid.columns):
                outside += 1
                continue
            cell = snap_outlet(grid, row, column, radius)
            if cell < 0:
                outside += 1
                continue
            cells.append(cell)
            names.append(outlet.name or tr("Bassin {0}").format(len(cells)))
        if outside:
            notes.append(tr("{0} exutoire(s) hors du MNT ignoré(s).").format(outside))
        if not cells:
            raise HydrologyError(tr("Aucun exutoire ne tombe sur le MNT : vérifiez que les "
                                    "points et le MNT se superposent."))
        duplicates = len(cells) - len(set(cells))
        if duplicates:
            notes.append(tr("{0} exutoire(s) accroché(s) à la même cellule qu'un autre : "
                            "rapprochez-les du cours d'eau ou réduisez l'accrochage.")
                         .format(duplicates))
    else:
        cells = edge_outlets(grid, threshold)
        if not cells:
            raise HydrologyError(tr("Aucun bassin ne draine {0} km² : baissez le seuil.")
                                 .format(format_number(inp.threshold_km2, 2)))
        names = [tr("Bassin {0}").format(number) for number in range(1, len(cells) + 1)]
    labels = label_basins(grid, cells)
    step(92)
    areas = write_basins(dataset, grid, labels, names, inp.output_path, cells)
    if not areas:
        raise HydrologyError(tr("Aucun bassin n'a pu être délimité."))
    step(100)
    return HydroResult("basins", inp.output_path, len(areas), rasters, notes,
                       areas_km2=areas)


# ----------------------------------------------------------------------
# 4. Résultats (fil principal)
# ----------------------------------------------------------------------
def load_result(result: HydroResult, name: str = "") -> list:
    """Couches à ajouter à la carte : rasters d'abord (dessous), puis le vecteur."""
    layers = []
    for kind, path in result.rasters.items():
        title = tr("Surface drainée (km²)") if kind == "accumulation" else \
            tr("Sens de l'écoulement")
        if name:
            title += " — " + name
        layer = QgsRasterLayer(path, title, "gdal")
        if not layer.isValid():
            raise HydrologyError(tr("Le fichier « {0} » n'a pas pu être ouvert.").format(path))
        if kind == "accumulation":
            style_accumulation(layer)
        else:
            style_directions(layer)
        layer.setCustomProperty(HYDRO_PROPERTY, kind)
        layers.append(layer)
    if result.task == "streams":
        title = tr("Cours d'eau calculés")
        layer_name = "cours_eau"
    else:
        title = tr("Bassins versants")
        layer_name = "bassins_versants"
    if name:
        title += " — " + name
    layer = QgsVectorLayer(f"{result.path}|layername={layer_name}", title, "ogr")
    if not layer.isValid():
        raise HydrologyError(tr("Le fichier « {0} » n'a pas pu être ouvert.").format(result.path))
    if result.task == "streams":
        style_streams(layer)
    else:
        style_basins(layer)
    layer.setCustomProperty(HYDRO_PROPERTY, result.task)
    layers.append(layer)
    return layers


def style_streams(layer: QgsVectorLayer) -> None:
    """Bleu, d'autant plus épais que l'ordre de Strahler est grand."""
    index = layer.fields().indexOf("ordre")
    top = int(layer.maximumValue(index) or 1) if index >= 0 else 1
    ranges = []
    for order in range(1, max(1, top) + 1):
        width = STRAHLER_WIDTHS[min(order, len(STRAHLER_WIDTHS)) - 1]
        symbol = QgsLineSymbol.createSimple({"color": "#1f6fb2", "width": str(width),
                                             "capstyle": "round", "joinstyle": "round"})
        ranges.append(QgsRendererRange(order - 0.5, order + 0.5, symbol,
                                       tr("Ordre {0}").format(order)))
    layer.setRenderer(QgsGraduatedSymbolRenderer("ordre", ranges))
    layer.triggerRepaint()


def style_basins(layer: QgsVectorLayer) -> None:
    """Une couleur claire par bassin, contour brun, nom affiché."""
    from cafoui.core.symbology import apply_labels

    categories = []
    for position, feature in enumerate(layer.getFeatures()):
        color = QColor(BASIN_COLORS[position % len(BASIN_COLORS)])
        symbol = QgsFillSymbol.createSimple({"color": color.name(), "outline_color": "#7a4b1e",
                                             "outline_width": "0.5"})
        symbol.setOpacity(0.55)
        categories.append(QgsRendererCategory(feature["numero"], symbol, str(feature["nom"])))
    layer.setRenderer(QgsCategorizedSymbolRenderer("numero", categories))
    try:
        apply_labels(layer, "nom")
    except Exception:  # pragma: no cover - étiquettes facultatives
        pass
    layer.triggerRepaint()


def style_accumulation(layer: QgsRasterLayer) -> None:
    """Dégradé de bleus sur une échelle « logarithmique » (paliers ×10)."""
    from qgis.core import (
        QgsColorRampShader,
        QgsRasterShader,
        QgsSingleBandPseudoColorRenderer,
    )

    stats = layer.dataProvider().bandStatistics(1)
    high = max(stats.maximumValue, 1e-6)
    cell_km2 = max(stats.minimumValue, 1e-6)
    colors = ("#f7fbff", "#c6dbef", "#6baed6", "#2171b5", "#08306b")
    items = []
    value = cell_km2
    steps = []
    while value < high and len(steps) < 12:
        steps.append(value)
        value *= 10
    steps.append(high)
    for position, step in enumerate(steps):
        color = colors[min(len(colors) - 1, round(position * (len(colors) - 1)
                                                  / max(1, len(steps) - 1)))]
        items.append(QgsColorRampShader.ColorRampItem(step, QColor(color),
                                                      format_number(step, 3)))
    ramp = QgsColorRampShader(steps[0], steps[-1])
    ramp.setColorRampType(QgsColorRampShader.Type.Interpolated)
    ramp.setColorRampItemList(items)
    shader = QgsRasterShader()
    shader.setRasterShaderFunction(ramp)
    renderer = QgsSingleBandPseudoColorRenderer(layer.dataProvider(), 1, shader)
    renderer.setClassificationMin(steps[0])
    renderer.setClassificationMax(steps[-1])
    layer.setRenderer(renderer)
    layer.triggerRepaint()


def style_directions(layer: QgsRasterLayer) -> None:
    """Une couleur par direction (E, NE, N…), sorties en noir."""
    from qgis.core import QgsPalettedRasterRenderer

    hues = (0, 45, 90, 135, 180, 225, 270, 315)
    classes = [QgsPalettedRasterRenderer.Class(0, QColor("#000000"), tr("Sortie du MNT"))]
    for code, (hue, label) in enumerate(zip(hues, DIRECTION_LABELS), start=1):
        classes.append(QgsPalettedRasterRenderer.Class(code, QColor.fromHsv(hue, 150, 230),
                                                       label))
    layer.setRenderer(QgsPalettedRasterRenderer(layer.dataProvider(), 1, classes))
    layer.triggerRepaint()


def is_hydrology_layer(layer) -> bool:
    return bool(layer is not None and layer.customProperty(HYDRO_PROPERTY, ""))


def run(dem: QgsRasterLayer, output_path: str, task: str = "streams", **options) -> list:
    """Raccourci synchrone (tests, Kpanlingan) : prepare, compute, load_result.
    Retourne (couches, résultat)."""
    result = compute(prepare(dem, output_path, task, **options))
    return load_result(result, dem.name()), result
