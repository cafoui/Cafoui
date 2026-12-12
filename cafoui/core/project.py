"""Configuration du projet SIG : système de coordonnées et emprise par défaut.

Ce module ne dépend que de ``qgis.core`` : il fonctionne sans affichage.
"""

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsCoordinateTransformContext,
    QgsProject,
    QgsRectangle,
)

# SCR par défaut de Cafoui : WGS 84 / UTM zone 31N, qui couvre tout le Bénin.
DEFAULT_CRS_AUTHID = "EPSG:32631"
# SCR géographique WGS 84 (latitude/longitude), aussi pris en charge.
GEOGRAPHIC_CRS_AUTHID = "EPSG:4326"

# Emprise approximative du Bénin en WGS 84 : (xmin, ymin, xmax, ymax),
# c'est-à-dire (longitude ouest, latitude sud, longitude est, latitude nord).
BENIN_EXTENT_WGS84 = (0.77, 6.14, 3.85, 12.42)


def default_crs() -> QgsCoordinateReferenceSystem:
    """Retourne le SCR par défaut de Cafoui (EPSG:32631)."""
    return QgsCoordinateReferenceSystem(DEFAULT_CRS_AUTHID)


def geographic_crs() -> QgsCoordinateReferenceSystem:
    """Retourne le SCR géographique WGS 84 (EPSG:4326)."""
    return QgsCoordinateReferenceSystem(GEOGRAPHIC_CRS_AUTHID)


def benin_extent(crs: QgsCoordinateReferenceSystem = None) -> QgsRectangle:
    """Retourne l'emprise du Bénin exprimée dans le SCR demandé.

    Sans argument, l'emprise est donnée dans le SCR par défaut (EPSG:32631).
    La reprojection d'un rectangle se fait avec ``transformBoundingBox``, qui
    densifie les bords : le résultat englobe bien toute la zone.
    """
    if crs is None:
        crs = default_crs()
    extent = QgsRectangle(*BENIN_EXTENT_WGS84)
    source = geographic_crs()
    if crs == source:
        return extent
    transform = QgsCoordinateTransform(source, crs, QgsCoordinateTransformContext())
    return transform.transformBoundingBox(extent)


def configure_project(project: QgsProject, crs: QgsCoordinateReferenceSystem = None) -> None:
    """Applique les réglages Cafoui à un projet (SCR par défaut, notamment).

    Ces réglages initiaux ne comptent pas comme une modification par
    l'utilisateur : l'état « modifié » du projet est conservé.
    """
    was_dirty = project.isDirty()
    project.setCrs(crs if crs is not None else default_crs())
    project.setDirty(was_dirty)


def new_project(project: QgsProject) -> None:
    """Vide le projet (couches, réglages) et lui réapplique les réglages Cafoui."""
    project.clear()
    configure_project(project)
