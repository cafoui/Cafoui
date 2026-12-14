"""Accessibilité par le réseau routier : plus court chemin, zones desservies,
service le plus proche.

Le graphe est construit par les outils réseau de QGIS (``qgis.analysis`` :
``QgsVectorLayerDirector`` et ``QgsGraphBuilder``, hors ligne) : chaque sommet
des lignes devient un nœud, deux routes qui partagent une extrémité (à la
tolérance près) sont reliées. Les points de départ (écoles, centres de
santé, localités…) sont « accrochés » à la route la plus proche.

Le coût d'un trajet est :

- **distance** : longueur au sol, en mètres ;
- **temps** : longueur ÷ vitesse de chaque route. La vitesse vient d'un champ
  numérique (km/h), ou du type de route (champ texte des données
  OpenStreetMap : ``highway``, ``fclass``… → ``OSM_SPEEDS``), sinon d'une
  vitesse par défaut.

Le trajet entre un point et sa route (hors réseau) est compté en ligne droite,
à pied (5 km/h) pour le temps.

Le calcul des coûts (algorithme de Dijkstra « à plusieurs départs ») est écrit
ici en Python : un seul passage donne, pour chaque nœud, le service le plus
proche et son coût.

Limites : les sens uniques et les ponts sans nœud commun sont ignorés (deux
routes qui se croisent sans sommet partagé ne sont pas reliées).
"""

import heapq
import math
from dataclasses import dataclass, field

from qgis.core import (
    Qgis,
    QgsCategorizedSymbolRenderer,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsFillSymbol,
    QgsGeometry,
    QgsLineSymbol,
    QgsPointXY,
    QgsProject,
    QgsRendererCategory,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtGui import QColor

from cafoui.core.attributes import make_field
from cafoui.core.formatting import format_number
from cafoui.core.i18n import tr

WORK_CRS = "EPSG:32631"
MODES = ("distance", "time")
DEFAULT_SPEED = 30.0             # km/h, route de type inconnu
ACCESS_SPEED = 5.0               # km/h, à pied entre un point et sa route
DEFAULT_TOLERANCE = 1.0          # m : extrémités plus proches = même carrefour
DEFAULT_BAND = 250.0             # m : demi-largeur de la bande desservie (polygones)
FAR_FROM_ROAD = 2000.0           # m : au-delà, le point est signalé « loin du réseau »
NETWORK_PROPERTY = "cafoui/network"

# Vitesses indicatives (km/h) selon le type de route OpenStreetMap.
OSM_SPEEDS = {
    "motorway": 90, "trunk": 80, "primary": 70, "secondary": 60, "tertiary": 50,
    "motorway_link": 50, "trunk_link": 50, "primary_link": 50, "secondary_link": 40,
    "tertiary_link": 40, "unclassified": 40, "residential": 30, "living_street": 15,
    "service": 20, "road": 30, "track": 20, "path": 5, "footway": 5, "pedestrian": 5,
    "steps": 3, "cycleway": 15, "bridleway": 5,
}
CLASS_COLORS = ("#1a9850", "#91cf60", "#fee08b", "#fc8d59", "#d73027", "#7f0000")


class NetworkError(Exception):
    """Erreur expliquée à l'utilisateur, en français."""


@dataclass
class NetworkSettings:
    mode: str = "distance"               # « distance » (m) ou « time » (min)
    speed_field: str = ""                # champ de vitesse (km/h) ou de type de route
    default_speed: float = DEFAULT_SPEED
    access_speed: float = ACCESS_SPEED
    tolerance: float = DEFAULT_TOLERANCE

    def check(self) -> None:
        if self.mode not in MODES:
            raise NetworkError(tr("Mode de coût inconnu : {0}").format(self.mode))
        if self.default_speed <= 0 or self.access_speed <= 0:
            raise NetworkError(tr("Les vitesses doivent être positives."))
        if self.tolerance < 0:
            raise NetworkError(tr("La tolérance ne peut pas être négative."))

    # Coûts internes : mètres (distance) ou secondes (temps).
    def to_cost(self, value: float) -> float:
        """Seuil de l'utilisateur (m ou min) → coût interne."""
        return value * 60.0 if self.mode == "time" else value

    def from_cost(self, cost: float) -> float:
        return cost / 60.0 if self.mode == "time" else cost

    def access_cost(self, distance: float) -> float:
        """Coût du trajet hors réseau (ligne droite) entre un point et sa route."""
        return distance / (self.access_speed / 3.6) if self.mode == "time" else distance

    def unit(self) -> str:
        return tr("min") if self.mode == "time" else tr("m")

    def label(self, value: float) -> str:
        """« 2 km », « 500 m » ou « 15 min » pour un seuil de l'utilisateur."""
        if self.mode == "time":
            return tr("{0} min").format(format_number(value, 1).removesuffix(",0"))
        if value >= 1000:
            return tr("{0} km").format(format_number(value / 1000, 2).rstrip("0").rstrip(","))
        return tr("{0} m").format(format_number(value, 0))


# ----------------------------------------------------------------------
# Construction du graphe
# ----------------------------------------------------------------------
def _is_meters(crs: QgsCoordinateReferenceSystem) -> bool:
    return crs.isValid() and not crs.isGeographic() and crs.mapUnits() == Qgis.DistanceUnit.Meters


def work_crs(layer: QgsVectorLayer) -> QgsCoordinateReferenceSystem:
    """SCR du calcul : celui des routes s'il est en mètres, sinon UTM 31N."""
    return layer.crs() if _is_meters(layer.crs()) else QgsCoordinateReferenceSystem(WORK_CRS)


def check_roads(roads) -> None:
    if not isinstance(roads, QgsVectorLayer) or not roads.isValid() \
            or roads.geometryType() != Qgis.GeometryType.Line:
        raise NetworkError(tr("Choisissez une couche de routes (lignes)."))
    if roads.featureCount() == 0:
        raise NetworkError(tr("« {0} » ne contient aucune route.").format(roads.name()))


# Noms de champs reconnus pour la vitesse (km/h) ou le type de route (OpenStreetMap).
SPEED_FIELD_NAMES = ("maxspeed", "vitesse", "speed", "highway", "fclass", "type")


def guess_speed_field(layer) -> str:
    """Champ de vitesse ou de type de route de ``layer`` (« » si aucun ne ressemble)."""
    if layer is None:
        return ""
    names = {field.name().lower(): field.name() for field in layer.fields()}
    return next((names[name] for name in SPEED_FIELD_NAMES if name in names), "")


def speed_of(value, settings: NetworkSettings) -> float:
    """Vitesse (km/h) d'une route d'après la valeur de son champ de vitesse ou de type."""
    if value is None or str(value) in ("", "NULL"):
        return settings.default_speed
    try:
        speed = float(value)
    except (TypeError, ValueError):
        return float(OSM_SPEEDS.get(str(value).strip().lower(), settings.default_speed))
    return speed if speed > 0 else settings.default_speed


def _working_roads(roads: QgsVectorLayer, crs, settings: NetworkSettings, project):
    """Copie en mémoire, dans le SCR de calcul, avec un champ « _vitesse » (km/h)."""
    if settings.speed_field and roads.fields().indexOf(settings.speed_field) < 0:
        raise NetworkError(tr("Le champ « {0} » n'existe pas dans « {1} ».")
                           .format(settings.speed_field, roads.name()))
    copy = QgsVectorLayer(f"LineString?crs={crs.authid()}", "routes", "memory")
    copy.dataProvider().addAttributes([make_field("_vitesse", "decimal")])
    copy.updateFields()
    transform = QgsCoordinateTransform(roads.crs(), crs, project.transformContext())
    features = []
    for feature in roads.getFeatures():
        if not feature.hasGeometry():
            continue
        geometry = QgsGeometry(feature.geometry())
        try:
            geometry.transform(transform)
        except Exception:  # noqa: BLE001 - route impossible à reprojeter : ignorée
            continue
        speed = speed_of(feature[settings.speed_field], settings) if settings.speed_field \
            else settings.default_speed
        for part in geometry.asGeometryCollection() if geometry.isMultipart() else [geometry]:
            if part.isEmpty():
                continue
            copy_feature = QgsFeature(copy.fields())
            copy_feature.setGeometry(part)
            copy_feature.setAttributes([speed])
            features.append(copy_feature)
    if not features:
        raise NetworkError(tr("« {0} » ne contient aucune route utilisable.").format(roads.name()))
    copy.dataProvider().addFeatures(features)
    return copy


@dataclass
class Network:
    """Graphe routier prêt pour Dijkstra (listes Python)."""
    points: list                 # QgsPointXY de chaque nœud (SCR de calcul)
    adjacency: list              # nœud → [(voisin, coût, longueur en m, durée en s)]
    tied: list                   # point demandé → (nœud, distance hors réseau en m)
    crs: QgsCoordinateReferenceSystem = None
    edge_count: int = 0


def build_network(roads: QgsVectorLayer, points: list, settings: NetworkSettings,
                  project: QgsProject = None) -> Network:
    """Graphe des routes ; ``points`` (QgsPointXY dans le SCR de calcul) y sont accrochés."""
    from qgis.analysis import (
        QgsGraphBuilder,
        QgsNetworkDistanceStrategy,
        QgsNetworkSpeedStrategy,
        QgsVectorLayerDirector,
    )

    settings.check()
    check_roads(roads)
    project = project or QgsProject.instance()
    crs = work_crs(roads)
    working = _working_roads(roads, crs, settings, project)
    director = QgsVectorLayerDirector(working, -1, "", "", "",
                                      QgsVectorLayerDirector.Direction.DirectionBoth)
    director.addStrategy(QgsNetworkDistanceStrategy())
    director.addStrategy(QgsNetworkSpeedStrategy(0, settings.default_speed, 1000.0 / 3600.0))
    builder = QgsGraphBuilder(crs, True, settings.tolerance)
    tied_points = director.makeGraph(builder, [QgsPointXY(p) for p in points])
    graph = builder.graph()
    count = graph.vertexCount()
    if count == 0:
        raise NetworkError(tr("Le réseau routier est vide."))
    timed = settings.mode == "time"
    adjacency = [[] for _ in range(count)]
    for index in range(graph.edgeCount()):
        edge = graph.edge(index)
        length, seconds = edge.cost(0), edge.cost(1)
        adjacency[edge.fromVertex()].append((edge.toVertex(), seconds if timed else length,
                                             length, seconds))
    node_points = [QgsPointXY(graph.vertex(v).point()) for v in range(count)]
    tied = []
    for original, snapped in zip(points, tied_points):
        vertex = graph.findVertex(snapped)
        offset = math.hypot(original.x() - snapped.x(), original.y() - snapped.y())
        tied.append((vertex, offset))
    return Network(node_points, adjacency, tied, crs, graph.edgeCount())


@dataclass
class Paths:
    """Résultat de ``dijkstra`` : une valeur par nœud (``math.inf`` : non atteint)."""
    cost: list
    length: list                 # m, le long du meilleur chemin
    seconds: list                # durée du même chemin
    label: list                  # départ d'où vient le meilleur chemin
    previous: list               # nœud précédent (-1 : départ ou non atteint)


def dijkstra(network: Network, sources: dict, cutoff: float = math.inf) -> Paths:
    """Plus courts chemins depuis plusieurs départs (un seul passage).

    ``sources`` : nœud → (coût, longueur, durée, étiquette) au départ. Chaque nœud
    garde le départ le moins coûteux : c'est le « service le plus proche »."""
    count = len(network.points)
    cost = [math.inf] * count
    length = [math.inf] * count
    seconds = [math.inf] * count
    label = [None] * count
    previous = [-1] * count
    heap = []
    for node, (start_cost, start_length, start_seconds, start_label) in sources.items():
        if node < 0 or start_cost >= cost[node]:
            continue
        cost[node], length[node], seconds[node] = start_cost, start_length, start_seconds
        label[node] = start_label
        heap.append((start_cost, node))
    heapq.heapify(heap)
    adjacency = network.adjacency
    while heap:
        current, node = heapq.heappop(heap)
        if current > cost[node]:
            continue
        for neighbour, edge_cost, edge_length, edge_seconds in adjacency[node]:
            candidate = current + edge_cost
            if candidate < cost[neighbour] and candidate <= cutoff:
                cost[neighbour] = candidate
                length[neighbour] = length[node] + edge_length
                seconds[neighbour] = seconds[node] + edge_seconds
                label[neighbour] = label[node]
                previous[neighbour] = node
                heapq.heappush(heap, (candidate, neighbour))
    return Paths(cost, length, seconds, label, previous)


def _sources(network: Network, ties: list, settings: NetworkSettings) -> dict:
    """Départs de Dijkstra pour des points accrochés : le trajet hors réseau compte."""
    sources = {}
    for number, (node, offset) in enumerate(ties):
        if node < 0:
            continue
        start = (settings.access_cost(offset), offset, offset / (settings.access_speed / 3.6),
                 number)
        if start[0] < sources.get(node, (math.inf,))[0]:
            sources[node] = start
    return sources


# ----------------------------------------------------------------------
# Lecture des points
# ----------------------------------------------------------------------
def layer_points(layer: QgsVectorLayer, crs, only_selected: bool = False,
                 project: QgsProject = None) -> list:
    """[(entité, QgsPointXY dans ``crs``)] ; lignes et polygones : point intérieur."""
    if not isinstance(layer, QgsVectorLayer) or not layer.isValid() or not layer.isSpatial():
        raise NetworkError(tr("Choisissez une couche de points (ou d'objets localisés)."))
    if only_selected and not layer.selectedFeatureCount():
        raise NetworkError(tr("Aucune entité n'est sélectionnée dans « {0} ».")
                           .format(layer.name()))
    transform = QgsCoordinateTransform(layer.crs(), crs,
                                       (project or QgsProject.instance()).transformContext())
    result = []
    features = layer.getSelectedFeatures() if only_selected else layer.getFeatures()
    for feature in features:
        if not feature.hasGeometry() or feature.geometry().isEmpty():
            continue
        geometry = QgsGeometry(feature.geometry())
        if geometry.type() != Qgis.GeometryType.Point:
            geometry = geometry.pointOnSurface()
        elif geometry.isMultipart():
            geometry = QgsGeometry.fromPointXY(geometry.asMultiPoint()[0])
        try:
            geometry.transform(transform)
        except Exception:  # noqa: BLE001
            continue
        result.append((feature, geometry.asPoint()))
    if not result:
        raise NetworkError(tr("« {0} » ne contient aucun point utilisable.").format(layer.name()))
    return result


def _label_of(feature: QgsFeature, name_field: str, number: int) -> str:
    if name_field:
        value = feature[name_field]
        if value is not None and str(value) not in ("", "NULL"):
            return str(value)
    return tr("n° {0}").format(number)


# ----------------------------------------------------------------------
# 1. Plus court chemin
# ----------------------------------------------------------------------
@dataclass
class PathResult:
    length: float               # m (réseau + accès)
    duration: float             # min, au vitesses des routes (accès à pied)
    off_network: float          # m hors réseau (départ + arrivée)

    def message(self) -> str:
        text = tr("Trajet de {0} km, environ {1} min.").format(
            format_number(self.length / 1000, 2), format_number(self.duration, 0))
        if self.off_network > 50:
            text += " " + tr("Dont {0} m hors des routes (en ligne droite).").format(
                format_number(self.off_network, 0))
        return text


def shortest_path(roads: QgsVectorLayer, start: QgsPointXY, end: QgsPointXY,
                  crs: QgsCoordinateReferenceSystem, settings: NetworkSettings = None,
                  project: QgsProject = None) -> tuple:
    """Itinéraire le plus court (ou le plus rapide) entre deux points donnés dans ``crs``.
    Retourne (couche de la ligne, PathResult)."""
    from cafoui.core.geoprocessing import TEMPORARY_RESULT_PROPERTY

    settings = settings or NetworkSettings()
    settings.check()
    check_roads(roads)
    project = project or QgsProject.instance()
    target_crs = work_crs(roads)
    transform = QgsCoordinateTransform(crs, target_crs, project.transformContext())
    start_w, end_w = transform.transform(QgsPointXY(start)), transform.transform(QgsPointXY(end))
    network = build_network(roads, [start_w, end_w], settings, project)
    (start_node, start_offset), (end_node, end_offset) = network.tied
    if start_node < 0 or end_node < 0:
        raise NetworkError(tr("Impossible d'accrocher le départ ou l'arrivée au réseau."))
    paths = dijkstra(network, _sources(network, [network.tied[0]], settings))
    previous = paths.previous
    if math.isinf(paths.cost[end_node]):
        raise NetworkError(tr("Aucun chemin : le départ et l'arrivée sont sur des routes qui ne "
                              "se rejoignent pas."))
    nodes = [end_node]
    while previous[nodes[-1]] >= 0:
        nodes.append(previous[nodes[-1]])
    nodes.reverse()
    line = [start_w] + [network.points[n] for n in nodes] + [end_w]
    total_length = paths.length[end_node] + end_offset
    duration = paths.seconds[end_node] + end_offset / (settings.access_speed / 3.6)

    layer = QgsVectorLayer(f"LineString?crs={target_crs.authid()}", tr("Itinéraire"), "memory")
    layer.dataProvider().addAttributes([make_field("longueur_m", "decimal"),
                                        make_field("duree_min", "decimal")])
    layer.updateFields()
    feature = QgsFeature(layer.fields())
    feature.setGeometry(QgsGeometry.fromPolylineXY(_dedupe(line)))
    feature.setAttributes([round(total_length, 1), round(duration / 60.0, 1)])
    layer.dataProvider().addFeature(feature)
    layer.updateExtents()
    layer.renderer().setSymbol(QgsLineSymbol.createSimple(
        {"color": "#c0392b", "width": "1.2", "capstyle": "round"}))
    layer.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
    layer.setCustomProperty(NETWORK_PROPERTY, "path")
    return layer, PathResult(total_length, duration / 60.0, start_offset + end_offset)


def _dedupe(points: list) -> list:
    out = []
    for point in points:
        if not out or out[-1] != point:
            out.append(point)
    if len(out) == 1:
        out.append(out[0])
    return out


# ----------------------------------------------------------------------
# 2. Zones desservies
# ----------------------------------------------------------------------
@dataclass
class ServiceReport:
    services: int = 0
    off_network: int = 0         # services à plus de FAR_FROM_ROAD m d'une route
    areas: list = field(default_factory=list)    # (libellé, surface km²)

    def message(self) -> str:
        text = tr("{0} service(s) pris en compte.").format(self.services)
        if self.areas:
            text += " " + tr("Surface desservie {0}.").format(" ; ".join(
                tr("{0} : {1} km²").format(label, format_number(area, 2))
                for label, area in self.areas))
        if self.off_network:
            text += " " + tr("{0} service(s) à plus de {1} km d'une route.").format(
                self.off_network, format_number(FAR_FROM_ROAD / 1000, 0))
        return text


def _check_thresholds(thresholds) -> list:
    values = sorted({float(value) for value in thresholds or []})
    if not values or values[0] <= 0:
        raise NetworkError(tr("Indiquez au moins un seuil positif."))
    return values


def _edge_pieces(cost_u: float, cost_v: float, edge_cost: float, limits: list) -> list:
    """Morceaux [(début, fin, classe)] (fractions de l'arête) atteints sous chaque seuil.

    Le coût au point x de l'arête vaut min(cu + x·c, cv + (1 − x)·c) : on coupe
    aux passages des seuils, puis chaque morceau prend la classe de son milieu."""
    if edge_cost <= 0:
        best = min(cost_u, cost_v)
        for position, limit in enumerate(limits):
            if best <= limit:
                return [(0.0, 1.0, position)]
        return []
    cuts = {0.0, 1.0}
    if not math.isinf(cost_u) and not math.isinf(cost_v):
        cuts.add((cost_v - cost_u + edge_cost) / (2 * edge_cost))
    for limit in limits:
        if not math.isinf(cost_u):
            cuts.add((limit - cost_u) / edge_cost)
        if not math.isinf(cost_v):
            cuts.add(1 - (limit - cost_v) / edge_cost)
    cuts = sorted(x for x in cuts if 0.0 <= x <= 1.0)
    pieces = []
    for start, end in zip(cuts, cuts[1:]):
        if end - start < 1e-9:
            continue
        middle = (start + end) / 2
        value = min(cost_u + middle * edge_cost, cost_v + (1 - middle) * edge_cost)
        for position, limit in enumerate(limits):
            if value <= limit:
                if pieces and pieces[-1][2] == position and abs(pieces[-1][1] - start) < 1e-9:
                    pieces[-1] = (pieces[-1][0], end, position)
                else:
                    pieces.append((start, end, position))
                break
    return pieces


def _interpolate(a: QgsPointXY, b: QgsPointXY, t: float) -> QgsPointXY:
    return QgsPointXY(a.x() + (b.x() - a.x()) * t, a.y() + (b.y() - a.y()) * t)


def service_areas(roads: QgsVectorLayer, services: QgsVectorLayer, thresholds,
                  settings: NetworkSettings = None, only_selected: bool = False,
                  band: float = DEFAULT_BAND, project: QgsProject = None) -> tuple:
    """Routes et zones atteintes depuis les services, sous chaque seuil (m ou min).

    Retourne (couche des routes desservies, couche des zones, ServiceReport). Les
    zones sont des bandes de ``band`` m de part et d'autre des routes atteintes,
    cumulées : la zone « 2 km » contient celle « 1 km »."""
    from cafoui.core.geoprocessing import TEMPORARY_RESULT_PROPERTY

    settings = settings or NetworkSettings()
    settings.check()
    check_roads(roads)
    if band <= 0:
        raise NetworkError(tr("La largeur de la bande desservie doit être positive."))
    values = _check_thresholds(thresholds)
    limits = [settings.to_cost(value) for value in values]
    project = project or QgsProject.instance()
    crs = work_crs(roads)
    located = layer_points(services, crs, only_selected, project)
    network = build_network(roads, [point for _f, point in located], settings, project)
    report = ServiceReport(services=len(located))
    report.off_network = sum(1 for _node, offset in network.tied if offset > FAR_FROM_ROAD)
    cost = dijkstra(network, _sources(network, network.tied, settings), limits[-1]).cost

    pieces_by_class = [[] for _ in limits]
    for node, edges in enumerate(network.adjacency):
        for neighbour, edge_cost, _length, _seconds in edges:
            if neighbour < node and any(entry[0] == node for entry in
                                        network.adjacency[neighbour]):
                continue        # arête déjà vue dans l'autre sens
            if math.isinf(cost[node]) and math.isinf(cost[neighbour]):
                continue
            a, b = network.points[node], network.points[neighbour]
            for start, end, position in _edge_pieces(cost[node], cost[neighbour], edge_cost,
                                                     limits):
                pieces_by_class[position].append(
                    QgsGeometry.fromPolylineXY([_interpolate(a, b, start),
                                                _interpolate(a, b, end)]))

    labels = [_class_label(values, position, settings) for position in range(len(values))]
    lines = QgsVectorLayer(f"MultiLineString?crs={crs.authid()}",
                           tr("Routes desservies — {0}").format(services.name()), "memory")
    lines.dataProvider().addAttributes([make_field("classe", "integer"),
                                        make_field("seuil", "decimal"),
                                        make_field("libelle", "text"),
                                        make_field("longueur_km", "decimal")])
    lines.updateFields()
    zones = QgsVectorLayer(f"MultiPolygon?crs={crs.authid()}",
                           tr("Zones desservies — {0}").format(services.name()), "memory")
    zones.dataProvider().addAttributes([make_field("classe", "integer"),
                                        make_field("seuil", "decimal"),
                                        make_field("libelle", "text"),
                                        make_field("surface_km2", "decimal")])
    zones.updateFields()
    line_features, zone_features = [], []
    area = None
    for position, pieces in enumerate(pieces_by_class):
        if not pieces:
            continue
        merged = QgsGeometry.collectGeometry(pieces).mergeLines()
        feature = QgsFeature(lines.fields())
        feature.setGeometry(merged)
        feature.setAttributes([position + 1, values[position], labels[position],
                               round(merged.length() / 1000, 3)])
        line_features.append(feature)
        # Une bande par morceau, puis une seule fusion : bien plus rapide (et moins
        # gourmand en mémoire) que la bande d'une collection de milliers de morceaux.
        ring = QgsGeometry.unaryUnion([piece.buffer(band, 4) for piece in pieces])
        area = ring if area is None else QgsGeometry.unaryUnion([area, ring])
        zone = QgsFeature(zones.fields())
        zone.setGeometry(area)
        zone.setAttributes([position + 1, values[position],
                            tr("à moins de {0}").format(settings.label(values[position])),
                            round(area.area() / 1e6, 3)])
        zone_features.append(zone)
        report.areas.append((tr("à moins de {0}").format(settings.label(values[position])),
                             area.area() / 1e6))
    if not line_features:
        raise NetworkError(tr("Aucune route n'est atteinte : les services sont-ils proches du "
                              "réseau routier ?"))
    lines.dataProvider().addFeatures(line_features)
    lines.updateExtents()
    # Zones : la plus grande dessous, la plus petite dessus.
    zones.dataProvider().addFeatures(list(reversed(zone_features)))
    zones.updateExtents()
    _style_classes(lines, len(values), "line")
    _style_classes(zones, len(values), "fill")
    for layer, kind in ((lines, "service_lines"), (zones, "service_zones")):
        layer.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
        layer.setCustomProperty(NETWORK_PROPERTY, kind)
    return lines, zones, report


def _class_label(values: list, position: int, settings: NetworkSettings) -> str:
    low = values[position - 1] if position else 0
    if position == 0:
        return tr("moins de {0}").format(settings.label(values[0]))
    return tr("{0} à {1}").format(settings.label(low), settings.label(values[position]))


def _style_classes(layer: QgsVectorLayer, count: int, kind: str) -> None:
    categories = []
    for feature in layer.getFeatures():
        position = feature["classe"] - 1
        color = QColor(CLASS_COLORS[round(position * (len(CLASS_COLORS) - 1) / max(1, count - 1))
                                    if count > 1 else 0])
        if kind == "line":
            symbol = QgsLineSymbol.createSimple({"color": color.name(), "width": "0.9"})
        else:
            symbol = QgsFillSymbol.createSimple({"color": color.name(), "outline_style": "no"})
            symbol.setOpacity(0.35)
        categories.append(QgsRendererCategory(feature["classe"], symbol, feature["libelle"]))
    categories.sort(key=lambda category: category.value())
    layer.setRenderer(QgsCategorizedSymbolRenderer("classe", categories))


# ----------------------------------------------------------------------
# 3. Service le plus proche
# ----------------------------------------------------------------------
@dataclass
class NearestReport:
    places: int = 0
    reached: int = 0
    isolated: int = 0            # au-delà du seuil, ou non reliés au réseau
    unreachable: int = 0         # non reliés du tout
    mean: float = 0.0            # coût moyen (m ou min) des lieux reliés
    maximum: float = 0.0
    threshold: float = None
    by_service: dict = field(default_factory=dict)   # service → [nombre, somme des coûts]
    unit: str = ""

    mode: str = "distance"

    def message(self) -> str:
        label = NetworkSettings(self.mode).label
        text = tr("{0} lieu(x) : en moyenne à {1} du service le plus proche, au plus à {2}.") \
            .format(self.places, label(round(self.mean, 1)), label(round(self.maximum, 1)))
        if self.threshold is not None:
            text += " " + tr("{0} au-delà de {1}.").format(self.isolated, label(self.threshold))
        if self.unreachable:
            text += " " + tr("{0} sans route qui mène à un service.").format(self.unreachable)
        return text

    def table(self) -> tuple:
        """(en-têtes, lignes) : un service par ligne, du plus fréquenté au moins fréquenté ;
        distance moyenne en km, ou durée moyenne en minutes."""
        if self.mode == "time":
            mean_header, scale, digits = tr("Durée moyenne (min)"), 1, 1
        else:
            mean_header, scale, digits = tr("Distance moyenne (km)"), 1000, 2
        headers = [tr("Service"), tr("Lieux desservis"), mean_header]
        rows = [[name, count, round(total / count / scale, digits) if count else None]
                for name, (count, total) in sorted(self.by_service.items(),
                                                   key=lambda item: -item[1][0])]
        return headers, rows


def nearest_service(roads: QgsVectorLayer, places: QgsVectorLayer, services: QgsVectorLayer,
                    settings: NetworkSettings = None, threshold: float = None,
                    service_name_field: str = "", only_selected: bool = False,
                    project: QgsProject = None) -> tuple:
    """Copie de ``places`` avec, pour chaque lieu, le service le plus proche par la route.

    Champs ajoutés : ``service``, ``distance_m`` (réseau + accès), ``duree_min``
    (aux vitesses des routes), ``acces_m`` (distance du lieu à sa route) et, si ``threshold``
    est donné (m ou min), ``isole`` (« oui » / « non »)."""
    from cafoui.core.geoprocessing import TEMPORARY_RESULT_PROPERTY
    from cafoui.core.layers import name_field

    settings = settings or NetworkSettings()
    settings.check()
    check_roads(roads)
    if threshold is not None and threshold <= 0:
        raise NetworkError(tr("Le seuil doit être positif."))
    project = project or QgsProject.instance()
    crs = work_crs(roads)
    located_places = layer_points(places, crs, only_selected, project)
    located_services = layer_points(services, crs, False, project)
    service_field = service_name_field or name_field(services)
    names = [_label_of(feature, service_field, number)
             for number, (feature, _p) in enumerate(located_services, start=1)]
    all_points = [p for _f, p in located_services] + [p for _f, p in located_places]
    network = build_network(roads, all_points, settings, project)
    service_ties = network.tied[:len(located_services)]
    place_ties = network.tied[len(located_services):]
    paths = dijkstra(network, _sources(network, service_ties, settings))

    kind = QgsWkbTypes.displayString(places.wkbType())
    result = QgsVectorLayer(f"{kind}?crs={places.crs().authid()}",
                            tr("{0} — service le plus proche").format(places.name()), "memory")
    fields = places.fields().toList()
    existing = {f.name() for f in fields}
    new_fields = [("service", "text"), ("distance_m", "decimal"), ("duree_min", "decimal"),
                  ("acces_m", "decimal")]
    if threshold is not None:
        new_fields.append(("isole", "text"))
    added = []
    for name, type_key in new_fields:
        unique = name
        suffix = 2
        while unique in existing:
            unique = f"{name}_{suffix}"
            suffix += 1
        existing.add(unique)
        added.append(unique)
        fields.append(make_field(unique, type_key))
    result.dataProvider().addAttributes(fields)
    result.updateFields()

    report = NearestReport(places=len(located_places), unit=settings.unit(),
                           threshold=threshold, mode=settings.mode)
    limit = settings.to_cost(threshold) if threshold is not None else None
    costs = []
    copies = []
    for (feature, _point), (node, offset) in zip(located_places, place_ties):
        values = {}
        total = paths.cost[node] + settings.access_cost(offset) if node >= 0 else math.inf
        if math.isinf(total):
            report.unreachable += 1
            values = {"service": None, "distance_m": None, "duree_min": None}
        else:
            user_cost = settings.from_cost(total)
            service = names[paths.label[node]]
            seconds = paths.seconds[node] + offset / (settings.access_speed / 3.6)
            values = {"service": service,
                      "distance_m": round(paths.length[node] + offset, 1),
                      "duree_min": round(seconds / 60.0, 1)}
            costs.append(user_cost)
            entry = report.by_service.setdefault(service, [0, 0.0])
            entry[0] += 1
            entry[1] += user_cost
        values["acces_m"] = round(offset, 1)
        isolated = math.isinf(total) or (limit is not None and total > limit)
        if isolated and threshold is not None:
            report.isolated += 1
        values["isole"] = tr("oui") if isolated else tr("non")
        copy = QgsFeature(result.fields())
        copy.setGeometry(feature.geometry())
        copy.setAttributes(list(feature.attributes()) +
                           [values[name] for name, _t in new_fields])
        copies.append(copy)
    result.dataProvider().addFeatures(copies)
    result.updateExtents()
    report.reached = len(costs)
    if costs:
        report.mean = sum(costs) / len(costs)
        report.maximum = max(costs)
    if threshold is not None:
        _style_isolated(result, added[-1])
    result.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
    result.setCustomProperty(NETWORK_PROPERTY, "nearest")
    return result, report


def _style_isolated(layer: QgsVectorLayer, field_name: str) -> None:
    from qgis.core import QgsSymbol

    categories = []
    for value, color, label in ((tr("non"), "#1a9850", tr("Desservi")),
                                (tr("oui"), "#d73027", tr("Isolé"))):
        symbol = QgsSymbol.defaultSymbol(layer.geometryType())
        symbol.setColor(QColor(color))
        categories.append(QgsRendererCategory(value, symbol, label))
    layer.setRenderer(QgsCategorizedSymbolRenderer(field_name, categories))


def is_network_layer(layer) -> bool:
    return bool(layer is not None and layer.customProperty(NETWORK_PROPERTY, ""))
