"""Projet SIG : système de coordonnées, emprise par défaut, ouverture et enregistrement.

Ce module ne dépend que de ``qgis.core`` : il fonctionne sans affichage.

Les projets sont des fichiers QGIS : ``.qgz`` (compressé, format d'enregistrement
de Cafoui) ou ``.qgs`` (texte XML, ouvert aussi). Un projet Cafoui s'ouvre donc
dans QGIS, et inversement.
"""

import os
from dataclasses import dataclass, field

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsCoordinateTransformContext,
    QgsProject,
    QgsRectangle,
    QgsReferencedRectangle,
)

from cafoui.core.i18n import tr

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


# ----------------------------------------------------------------------
# Ouverture et enregistrement
# ----------------------------------------------------------------------
PROJECT_EXTENSION = ".qgz"
PROJECT_EXTENSIONS = (".qgz", ".qgs")
# Même valeur que geoprocessing.TEMPORARY_RESULT_PROPERTY (pas d'import croisé).
_TEMPORARY_PROPERTY = "cafoui/temporary_result"


class ProjectError(Exception):
    """Erreur d'ouverture ou d'enregistrement, avec un message en français."""


@dataclass
class OpenReport:
    """Bilan de l'ouverture d'un projet."""

    path: str
    # Couches dont les données sont introuvables (fichier déplacé, supprimé…).
    missing_layers: list = field(default_factory=list)
    # Résultats temporaires : leurs entités n'étaient pas dans le projet, ils sont vides.
    emptied_layers: list = field(default_factory=list)


def is_project_file(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in PROJECT_EXTENSIONS


def project_path(path: str) -> str:
    """Ajoute l'extension ``.qgz`` si le nom n'a pas d'extension de projet."""
    return path if is_project_file(path) else path + PROJECT_EXTENSION


def _use_relative_paths(project: QgsProject) -> None:
    """Chemins des données enregistrés par rapport au dossier du projet.

    On peut ainsi copier tout le dossier (clé USB, autre PC) sans casser les liens.
    """
    if hasattr(project, "setFilePathStorage"):
        project.setFilePathStorage(Qgis.FilePathType.Relative)
    else:  # versions anciennes de QGIS
        project.writeEntryBool("Paths", "/Absolute", False)


def save_project(project: QgsProject, path: str, view_extent: QgsRectangle = None,
                 view_crs: QgsCoordinateReferenceSystem = None) -> str:
    """Enregistre le projet dans ``path`` et retourne le chemin écrit.

    ``view_extent`` (dans ``view_crs``) est la vue de la carte à retrouver à la
    réouverture.
    """
    path = project_path(path)
    _use_relative_paths(project)
    if view_extent is not None and not view_extent.isEmpty():
        crs = view_crs if view_crs is not None else project.crs()
        project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(view_extent, crs))
    if not project.write(path):
        raise ProjectError(tr("Impossible d'enregistrer le projet « {0} » : {1}").format(
            os.path.basename(path), project.error() or tr("erreur inconnue")))
    return path


def open_project(project: QgsProject, path: str) -> OpenReport:
    """Ouvre le projet ``path`` (le projet courant est remplacé).

    Une couche dont les données manquent n'empêche pas l'ouverture : elle est
    signalée dans le bilan.
    """
    if not os.path.isfile(path):
        raise ProjectError(tr("Le fichier « {0} » est introuvable.").format(path))
    if not is_project_file(path):
        raise ProjectError(tr("« {0} » n'est pas un projet (.qgz ou .qgs).").format(
            os.path.basename(path)))
    if not project.read(path):
        error = project.error() or tr("fichier illisible")
        project.clear()
        configure_project(project)
        raise ProjectError(tr("Impossible d'ouvrir le projet « {0} » : {1}").format(
            os.path.basename(path), error))
    report = OpenReport(path)
    for node in project.layerTreeRoot().findLayers():
        layer = node.layer()
        if layer is None:
            continue
        if not layer.isValid():
            report.missing_layers.append(layer.name())
        elif layer.customProperty(_TEMPORARY_PROPERTY, False):
            report.emptied_layers.append(layer.name())
    return report


def saved_view_extent(project: QgsProject, crs: QgsCoordinateReferenceSystem) -> QgsRectangle:
    """Vue enregistrée avec le projet, exprimée dans ``crs`` (``None`` s'il n'y en a pas)."""
    extent = project.viewSettings().defaultViewExtent()
    if extent.isEmpty():
        return None
    if extent.crs().isValid() and extent.crs() != crs:
        transform = QgsCoordinateTransform(extent.crs(), crs, project.transformContext())
        try:
            return transform.transformBoundingBox(extent)
        except Exception:  # QgsCsException : vue impossible à reprojeter
            return None
    return QgsRectangle(extent)
