"""Création d'une couche vecteur vide, prête à être dessinée.

La couche est écrite dans un GeoPackage (format ouvert, un seul fichier,
plusieurs couches possibles). Si le fichier existe déjà, la nouvelle couche
y est ajoutée : un fichier existant n'est jamais écrasé.
"""

import os
from dataclasses import dataclass

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransformContext,
    QgsFields,
    QgsVectorFileWriter,
    QgsVectorLayer,
)

from cafoui.core.attributes import _FIELD_NAME_PATTERN, FIELD_TYPES, make_field
from cafoui.core.i18n import tr, tr_noop
from cafoui.core.project import DEFAULT_CRS_AUTHID

# Types de géométrie proposés : (type QGIS, libellé).
GEOMETRY_TYPES = {
    "point": (Qgis.WkbType.Point, tr_noop("Points")),
    "line": (Qgis.WkbType.LineString, tr_noop("Lignes")),
    "polygon": (Qgis.WkbType.Polygon, tr_noop("Polygones")),
}

# Noms réservés par le GeoPackage (identifiant et géométrie).
RESERVED_NAMES = {"fid", "geom", "geometry"}


class NewLayerError(Exception):
    """Erreur de création, avec un message en français pour l'utilisateur."""


@dataclass
class FieldSpec:
    """Un champ de la future couche."""

    name: str
    type_key: str = "text"


def geometry_label(key: str) -> str:
    return tr(GEOMETRY_TYPES[key][1])


def layer_name_from_path(path: str) -> str:
    return os.path.splitext(os.path.basename(path))[0]


def check_fields(fields: list) -> None:
    """Vérifie les champs demandés ; lève ``NewLayerError`` au premier problème."""
    seen = set()
    for spec in fields:
        name = spec.name.strip()
        if not name:
            raise NewLayerError(tr("Un champ n'a pas de nom."))
        if not _FIELD_NAME_PATTERN.match(name):
            raise NewLayerError(
                tr("Le nom « {0} » n'est pas valide : il doit commencer par une lettre et ne "
                   "contenir que des lettres sans accent, des chiffres et « _ ».").format(name))
        if name.lower() in RESERVED_NAMES:
            raise NewLayerError(tr("« {0} » est un nom réservé : choisissez-en un autre.")
                                .format(name))
        if name.lower() in seen:
            raise NewLayerError(tr("Le champ « {0} » est demandé deux fois.").format(name))
        if spec.type_key not in FIELD_TYPES:
            raise NewLayerError(tr("Type de champ inconnu : {0}").format(spec.type_key))
        seen.add(name.lower())


def existing_layer_names(path: str) -> list:
    """Couches déjà présentes dans un GeoPackage (liste vide si pas de fichier)."""
    if not os.path.exists(path):
        return []
    from cafoui.core.layers import list_sublayers

    return [details.name() for details in list_sublayers(path)]


def create_layer(path: str, geometry: str, fields: list = (), crs_authid: str = DEFAULT_CRS_AUTHID,
                 name: str = None) -> str:
    """Crée une couche vide dans un GeoPackage ; retourne sa source pour QGIS.

    ``geometry`` : "point", "line" ou "polygon" ; ``fields`` : liste de ``FieldSpec``.
    """
    if not path.lower().endswith(".gpkg"):
        raise NewLayerError(tr("Une nouvelle couche s'enregistre dans un GeoPackage (.gpkg)."))
    if geometry not in GEOMETRY_TYPES:
        raise NewLayerError(tr("Type de géométrie inconnu : {0}").format(geometry))
    crs = QgsCoordinateReferenceSystem(crs_authid)
    if not crs.isValid():
        raise NewLayerError(tr("Système de coordonnées inconnu : {0}").format(crs_authid))
    name = (name or layer_name_from_path(path)).strip()
    if not name:
        raise NewLayerError(tr("Donnez un nom à la couche."))
    check_fields(list(fields))
    if name.lower() in (n.lower() for n in existing_layer_names(path)):
        raise NewLayerError(tr("Le fichier contient déjà une couche « {0} » : choisissez un "
                               "autre nom.").format(name))
    folder = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(folder):
        raise NewLayerError(tr("Le dossier n'existe pas : {0}").format(folder))

    qgs_fields = QgsFields()
    for spec in fields:
        qgs_fields.append(make_field(spec.name.strip(), spec.type_key))
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    options.fileEncoding = "UTF-8"
    if os.path.exists(path):
        # Ajout dans le fichier existant, sans toucher à ses autres couches.
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    writer = QgsVectorFileWriter.create(path, qgs_fields, GEOMETRY_TYPES[geometry][0], crs,
                                        QgsCoordinateTransformContext(), options)
    if writer.hasError() != QgsVectorFileWriter.WriterError.NoError:
        message = writer.errorMessage()
        del writer
        raise NewLayerError(tr("Impossible de créer la couche : {0}").format(message))
    del writer  # ferme et écrit le fichier
    source = f"{path}|layername={name}"
    layer = QgsVectorLayer(source, name, "ogr")
    if not layer.isValid():
        raise NewLayerError(tr("La couche a été créée mais ne peut pas être ouverte : {0}")
                            .format(path))
    return source
