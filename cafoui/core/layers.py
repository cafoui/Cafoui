"""Chargement des fichiers de données (vecteur et raster) et ajout au projet.

Formats pris en charge : shapefile, GeoPackage, GeoJSON, données de terrain
GPS (GPX) et Google Earth (KML, KMZ) via OGR, et GeoTIFF via GDAL.
Les CSV XY sont traités dans ``csv_xy.py``.

Principe : on demande à QGIS la liste des « sous-couches » d'un fichier
(``querySublayers``). Un shapefile en contient une ; un GeoPackage peut en
contenir plusieurs. Chaque sous-couche se transforme ensuite en couche QGIS.
Ce module ne dépend que de ``qgis.core`` : il fonctionne sans affichage.
"""

import os
from dataclasses import dataclass

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsMapLayer,
    QgsProject,
    QgsProviderRegistry,
    QgsProviderSublayerDetails,
    QgsRectangle,
)

from cafoui.core.i18n import tr, tr_noop
from cafoui.core.project import default_crs

# Fichiers de terrain : GPS (GPX) et Google Earth (KML, KMZ). Ils sont petits ;
# on y compte les entités pour écarter les couches vides.
FIELD_EXTENSIONS = {".gpx", ".kml", ".kmz"}
VECTOR_EXTENSIONS = {".shp", ".gpkg", ".geojson", ".json"} | FIELD_EXTENSIONS

# Couches d'un fichier GPX : nom OGR → libellé français.
GPX_LAYERS = {
    "waypoints": tr_noop("Points GPS"),
    "tracks": tr_noop("Traces"),
    "routes": tr_noop("Itinéraires"),
    "track_points": tr_noop("Points des traces"),
    "route_points": tr_noop("Points des itinéraires"),
}
# Couches GPX proposées mais non cochées par défaut (redondantes avec les traces).
GPX_OPTIONAL_LAYERS = {"track_points", "route_points"}
RASTER_EXTENSIONS = {".tif", ".tiff"}
CSV_EXTENSIONS = {".csv", ".txt"}
SUPPORTED_EXTENSIONS = VECTOR_EXTENSIONS | RASTER_EXTENSIONS | CSV_EXTENSIONS

# Propriété posée sur les couches de fond de carte (XYZ, WMS).
BASEMAP_PROPERTY = "cafoui/basemap"


class LayerLoadError(Exception):
    """Erreur de chargement, avec un message en français destiné à l'utilisateur."""


@dataclass
class LoadedLayer:
    """Une couche chargée, avec ce qu'il faut signaler à l'utilisateur."""

    layer: QgsMapLayer
    # Vrai si le fichier n'avait pas de SCR et qu'on lui a attribué EPSG:32631.
    crs_was_missing: bool = False


def file_kind(path: str):
    """Retourne ``"vector"``, ``"raster"``, ``"csv"`` ou ``None`` selon l'extension."""
    extension = os.path.splitext(path)[1].lower()
    if extension in VECTOR_EXTENSIONS:
        return "vector"
    if extension in RASTER_EXTENSIONS:
        return "raster"
    if extension in CSV_EXTENSIONS:
        return "csv"
    return None


def is_supported_file(path: str) -> bool:
    return file_kind(path) is not None


def _check_file(path: str) -> None:
    if not os.path.isfile(path):
        raise LayerLoadError(tr("Fichier introuvable : {0}").format(path))
    if file_kind(path) in (None, "csv"):
        raise LayerLoadError(
            tr("Format non pris en charge pour un chargement direct : {0}")
            .format(os.path.basename(path))
        )


def list_sublayers(path: str) -> list:
    """Liste les couches contenues dans un fichier (``QgsProviderSublayerDetails``).

    Pour un GeoPackage, on obtient une entrée par table ; on ignore les
    tables non spatiales et les styles enregistrés.
    """
    _check_file(path)
    if _is_field_file(path):
        # Compter les entités (couches vides écartées) et séparer les types de
        # géométrie d'un dossier KML : rapide sur ces petits fichiers.
        flags = Qgis.SublayerQueryFlags(Qgis.SublayerQueryFlag.CountFeatures
                                        | Qgis.SublayerQueryFlag.ResolveGeometryType)
        details = QgsProviderRegistry.instance().querySublayers(path, flags)
        details = [d for d in details if d.featureCount() != 0]
    else:
        details = QgsProviderRegistry.instance().querySublayers(path)
    # Les GeoPackages contiennent parfois une table « layer_styles » : on l'écarte.
    details = [d for d in details if d.name() != "layer_styles"]
    if not details:
        raise LayerLoadError(
            tr("Aucune couche lisible dans le fichier : {0}").format(os.path.basename(path))
        )
    return details


def _is_field_file(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in FIELD_EXTENSIONS


def _is_gpx(path: str) -> bool:
    return os.path.splitext(path)[1].lower() == ".gpx"


def sublayer_label(details: QgsProviderSublayerDetails, path: str) -> str:
    """Nom à montrer pour une sous-couche (couches GPX traduites en français)."""
    if _is_gpx(path) and details.name() in GPX_LAYERS:
        return tr(GPX_LAYERS[details.name()])
    return details.name()


def checked_by_default(details: QgsProviderSublayerDetails, path: str) -> bool:
    """Faut-il cocher cette sous-couche dans la liste proposée à l'utilisateur ?"""
    return not (_is_gpx(path) and details.name() in GPX_OPTIONAL_LAYERS)


def ensure_crs(layer: QgsMapLayer) -> bool:
    """Attribue EPSG:32631 à une couche sans SCR. Retourne vrai si c'était le cas."""
    if layer.crs().isValid():
        return False
    layer.setCrs(default_crs())
    return True


def _layer_name(details: QgsProviderSublayerDetails, path: str, single: bool) -> str:
    base = os.path.splitext(os.path.basename(path))[0]
    if single or not details.name():
        return base
    if _is_gpx(path):
        return f"{base} — {sublayer_label(details, path)}"
    return details.name()


def load_file(path: str, sublayer_names=None) -> list:
    """Charge un fichier et retourne une liste de ``LoadedLayer``.

    ``sublayer_names`` permet de ne charger que certaines couches d'un
    GeoPackage ; par défaut, toutes sont chargées.
    """
    details = list_sublayers(path)
    # Un fichier à une seule couche prend le nom du fichier ; sinon chaque
    # couche garde son propre nom (même si on n'en charge qu'une).
    single = len(details) == 1
    if sublayer_names is not None:
        wanted = set(sublayer_names)
        details = [d for d in details if d.name() in wanted]
        if not details:
            raise LayerLoadError(tr("Aucune des couches demandées n'existe dans ce fichier."))

    options = QgsProviderSublayerDetails.LayerOptions(
        QgsProject.instance().transformContext()
    )
    loaded = []
    for detail in details:
        layer = detail.toLayer(options)
        if layer is None or not layer.isValid():
            raise LayerLoadError(
                tr("Impossible de lire la couche « {0} » "
                   "(fichier endommagé ou format inattendu).").format(detail.name() or path)
            )
        layer.setName(_layer_name(detail, path, single))
        loaded.append(LoadedLayer(layer, ensure_crs(layer)))
    return loaded


def add_layer(project: QgsProject, layer: QgsMapLayer, basemap: bool = False) -> None:
    """Ajoute une couche au projet.

    Une couche de données se place en haut du panneau Contenu (elle est
    dessinée par-dessus les autres) ; un fond de carte se place en bas.
    """
    project.addMapLayer(layer, False)
    root = project.layerTreeRoot()
    if basemap:
        layer.setCustomProperty(BASEMAP_PROPERTY, True)
        root.addLayer(layer)
    else:
        root.insertLayer(0, layer)


def is_basemap(layer: QgsMapLayer) -> bool:
    return bool(layer.customProperty(BASEMAP_PROPERTY, False))


def layer_extent_in_crs(layer: QgsMapLayer, crs: QgsCoordinateReferenceSystem,
                        project: QgsProject = None):
    """Retourne l'emprise de la couche dans ``crs``, ou ``None`` si elle est vide.

    Une couche réduite à un seul point reçoit une petite emprise autour de
    ce point, pour que le zoom reste utilisable.
    """
    extent = layer.extent()
    if extent.isNull():
        return None
    if layer.crs() != crs:
        context = (project or QgsProject.instance()).transformContext()
        transform = QgsCoordinateTransform(layer.crs(), crs, context)
        extent = transform.transformBoundingBox(extent)
    if extent.width() == 0 and extent.height() == 0:
        margin = 0.001 if crs.isGeographic() else 100.0
        center = extent.center()
        extent = QgsRectangle(center.x() - margin, center.y() - margin,
                              center.x() + margin, center.y() + margin)
    return extent


# ----------------------------------------------------------------------
# Export
# ----------------------------------------------------------------------
EXPORT_DRIVERS = {".gpkg": "GPKG", ".shp": "ESRI Shapefile", ".geojson": "GeoJSON",
                  ".json": "GeoJSON", ".gpx": "GPX", ".kml": "KML"}
# Formats lus par les GPS et les téléphones : toujours en WGS 84.
WGS84_DRIVERS = {"GeoJSON", "GPX", "KML"}
# Champ affiché comme nom du point ou de la trace sur le GPS ou dans Google Earth.
NAME_FIELDS = ("name", "nom", "numero", "libelle", "label", "id")


def name_field(layer) -> str:
    """Premier champ qui ressemble à un nom (« nom », « numero »…), ou ``""``."""
    names = {field.name().lower(): field.name() for field in layer.fields()}
    return next((names[key] for key in NAME_FIELDS if key in names), "")


def _gpx_copy(layer, only_selected: bool):
    """Copie en WGS 84 prête pour le GPX : champ « name », points simples, traces.

    Le format GPX n'a que des points (waypoints) et des lignes (traces) ; les
    multipoints sont séparés en points.
    """
    from qgis.core import (
        Qgis,
        QgsCoordinateReferenceSystem,
        QgsFeature,
        QgsField,
        QgsGeometry,
        QgsVectorLayer,
    )

    geometry_type = layer.geometryType()
    if geometry_type not in (Qgis.GeometryType.Point, Qgis.GeometryType.Line):
        raise LayerLoadError(tr("Le format GPX n'accepte que des points et des lignes : "
                                "exportez « {0} » en KML.").format(layer.name()))
    label = name_field(layer)
    kind = "Point" if geometry_type == Qgis.GeometryType.Point else "MultiLineString"
    copy = QgsVectorLayer(f"{kind}?crs=EPSG:4326", layer.name(), "memory")
    # « name » est réservé au nom affiché ; les autres champs suivent en extensions GPX.
    fields = [QgsField(f) for f in layer.fields() if f.name() != label
              and f.name().lower() != "name"]
    from cafoui.core.attributes import qt_field_types

    copy.dataProvider().addAttributes([QgsField("name", qt_field_types()["text"])] + fields)
    copy.updateFields()
    transform = QgsCoordinateTransform(layer.crs(), QgsCoordinateReferenceSystem("EPSG:4326"),
                                       QgsProject.instance().transformContext())
    source = layer.getSelectedFeatures() if only_selected else layer.getFeatures()
    features = []
    for feature in source:
        if not feature.hasGeometry():
            continue
        geometry = QgsGeometry(feature.geometry())
        geometry.transform(transform)
        name = feature[label] if label else None
        values = [None if name is None else str(name)] + [feature[f.name()] for f in fields]
        parts = ([QgsGeometry(part.clone()) for part in geometry.constParts()]
                 if kind == "Point" else [QgsGeometry(geometry)])
        for part in parts:
            if kind != "Point":
                part.convertToMultiType()
            out = QgsFeature(copy.fields())
            out.setGeometry(part)
            out.setAttributes(values)
            features.append(out)
    copy.dataProvider().addFeatures(features)
    return copy


def export_layer(layer, path: str, only_selected: bool = False) -> str:
    """Enregistre une couche vecteur dans un fichier ; retourne la source de la nouvelle couche.

    Le format dépend de l'extension : .gpkg, .shp, .geojson, .gpx, .kml.
    GeoJSON, GPX et KML sont écrits en WGS 84 (EPSG:4326), comme le veulent ces
    formats. En GPX et KML, le champ « nom » (ou « numero »…) devient le nom
    affiché par le GPS, le téléphone ou Google Earth.
    """
    from qgis.core import (
        QgsCoordinateReferenceSystem,
        QgsCoordinateTransformContext,
        QgsVectorFileWriter,
        QgsVectorLayer,
    )

    if not isinstance(layer, QgsVectorLayer):
        raise LayerLoadError(tr("Seules les couches vecteur peuvent être exportées."))
    extension = os.path.splitext(path)[1].lower()
    if extension not in EXPORT_DRIVERS:
        raise LayerLoadError(
            tr("Format d'export non pris en charge : {0} (choisissez .gpkg, .shp, .geojson, "
               ".gpx ou .kml)")
            .format(extension or path)
        )
    if only_selected and not layer.selectedFeatureCount():
        raise LayerLoadError(tr("Aucune entité n'est sélectionnée dans « {0} ».").format(layer.name()))

    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = EXPORT_DRIVERS[extension]
    if options.driverName == "GPX":
        layer = _gpx_copy(layer, only_selected)
        only_selected = False
        options.datasourceOptions = ["GPX_USE_EXTENSIONS=YES"]
    elif options.driverName == "KML" and name_field(layer):
        options.datasourceOptions = [f"NameField={name_field(layer)}"]
    options.fileEncoding = "UTF-8"
    options.onlySelectedFeatures = only_selected
    layer_name = os.path.splitext(os.path.basename(path))[0]
    if options.driverName == "GPKG":
        options.layerName = layer_name
    if options.driverName in WGS84_DRIVERS and layer.crs().authid() != "EPSG:4326":
        options.ct = QgsCoordinateTransform(layer.crs(), QgsCoordinateReferenceSystem("EPSG:4326"),
                                            QgsProject.instance().transformContext())
    error, message, new_path, new_layer = QgsVectorFileWriter.writeAsVectorFormatV3(
        layer, path, QgsCoordinateTransformContext(), options
    )
    if error != QgsVectorFileWriter.WriterError.NoError:
        raise LayerLoadError(
            tr("L'export de « {0} » a échoué : {1}").format(layer.name(), message)
        )
    source = new_path or path
    if options.driverName == "GPKG" and "|layername=" not in source:
        source = f"{source}|layername={layer_name}"
    if options.driverName == "GPX":
        from qgis.core import Qgis

        gpx_layer = "waypoints" if layer.geometryType() == Qgis.GeometryType.Point else "tracks"
        source = f"{source}|layername={gpx_layer}"
    return source
