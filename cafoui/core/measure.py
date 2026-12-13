"""Mesures de distance et de surface (sans affichage, sans créer de couche).

Deux façons de mesurer, qui diffèrent un peu au Bénin :

- **sur le terrain** : calcul sur l'ellipsoïde WGS 84 (``QgsDistanceArea``),
  la vraie distance au sol, quel que soit le SCR de la carte ;
- **sur le plan UTM 31N** : calcul dans les coordonnées en mètres, comme les
  plans et fiches parcellaires. La projection déforme légèrement : près de
  Cotonou (facteur d'échelle 0,99966), une surface sur le plan est environ
  0,07 % plus petite qu'au sol (7 m² par hectare).

On donne la mesure sur le terrain, et la mesure sur le plan à côté.
"""

from dataclasses import dataclass, field

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsDistanceArea,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
)

from cafoui.core.formatting import format_number
from cafoui.core.i18n import tr
from cafoui.core.land import format_area_haca
from cafoui.core.project import DEFAULT_CRS_AUTHID

# Ellipsoïde WGS 84, désigné par son code EPSG.
ELLIPSOID = "EPSG:7030"


@dataclass
class Measurement:
    """Résultat d'une mesure ; longueurs en mètres, surfaces en m²."""

    kind: str                                    # "distance" ou "area"
    length: float = 0.0                          # longueur totale ou périmètre (terrain)
    area: float = 0.0                            # surface (terrain), 0 pour une distance
    segments: list = field(default_factory=list)  # longueur de chaque segment (terrain)
    plan_length: float = 0.0                     # mêmes mesures sur le plan UTM 31N
    plan_area: float = 0.0

    def lines(self) -> list:
        """Lignes de texte en français pour l'affichage."""
        if self.kind == "distance":
            lines = [tr("Distance : {0}").format(format_length(self.length))]
            if len(self.segments) > 1:
                lines.append(tr("Dernier segment : {0}").format(format_length(self.segments[-1])))
            lines.append(tr("Sur le plan UTM 31N : {0}").format(format_length(self.plan_length)))
            return lines
        return [
            tr("Surface : {0}").format(format_area(self.area)),
            tr("soit {0}").format(format_area_haca(self.area)),
            tr("Périmètre : {0}").format(format_length(self.length)),
            tr("Sur le plan UTM 31N : {0}").format(format_area(self.plan_area)),
        ]


def format_length(meters: float) -> str:
    """« 845,20 m » ; au-delà de 1 km : « 12,346 km »."""
    if meters >= 1000:
        return format_number(meters / 1000, 3) + " km"
    return format_number(meters, 2) + " m"


def format_area(square_meters: float) -> str:
    """« 850,5 m² », « 12,3457 ha » ; au-delà de 1 km² : « 3,456 km² »."""
    if square_meters >= 1_000_000:
        return format_number(square_meters / 1_000_000, 3) + " km²"
    if square_meters >= 10_000:
        return format_number(square_meters / 10_000, 4) + " ha"
    return format_number(square_meters, 1) + " m²"


def _distance_area(crs: QgsCoordinateReferenceSystem, project: QgsProject = None) -> QgsDistanceArea:
    project = project or QgsProject.instance()
    calculator = QgsDistanceArea()
    calculator.setSourceCrs(crs, project.transformContext())
    calculator.setEllipsoid(ELLIPSOID)
    return calculator


def _to_plan(points: list, crs: QgsCoordinateReferenceSystem, project: QgsProject) -> list:
    """Points convertis en UTM 31N (identiques si la carte y est déjà)."""
    utm = QgsCoordinateReferenceSystem(DEFAULT_CRS_AUTHID)
    if crs == utm:
        return [QgsPointXY(p) for p in points]
    transform = QgsCoordinateTransform(crs, utm, project.transformContext())
    return [transform.transform(QgsPointXY(p)) for p in points]


def measure_line(points: list, crs: QgsCoordinateReferenceSystem,
                 project: QgsProject = None) -> Measurement:
    """Mesure une ligne brisée (points exprimés dans ``crs``)."""
    project = project or QgsProject.instance()
    calculator = _distance_area(crs, project)
    points = [QgsPointXY(p) for p in points]
    segments = [calculator.measureLine(a, b) for a, b in zip(points, points[1:])]
    plan = QgsGeometry.fromPolylineXY(_to_plan(points, crs, project)) if len(points) > 1 else None
    return Measurement("distance", length=sum(segments), segments=segments,
                       plan_length=plan.length() if plan else 0.0)


def measure_polygon(points: list, crs: QgsCoordinateReferenceSystem,
                    project: QgsProject = None) -> Measurement:
    """Mesure la surface et le périmètre du polygone fermé par ``points``."""
    project = project or QgsProject.instance()
    points = [QgsPointXY(p) for p in points]
    if len(points) < 3:
        line = measure_line(points + points[:1], crs, project)
        return Measurement("area", length=line.length, segments=line.segments,
                           plan_length=line.plan_length)
    calculator = _distance_area(crs, project)
    ring = points + [points[0]]
    geometry = QgsGeometry.fromPolygonXY([ring])
    plan = QgsGeometry.fromPolygonXY([_to_plan(ring, crs, project)])
    segments = [calculator.measureLine(a, b) for a, b in zip(ring, ring[1:])]
    return Measurement("area", length=sum(segments), area=calculator.measureArea(geometry),
                       segments=segments, plan_length=plan.length(), plan_area=plan.area())
