"""Fabrique de petites données de test, créées à la volée dans un dossier temporaire.

Ainsi, aucun fichier de données n'est stocké dans le dépôt.
"""

import json
import os
import struct

from osgeo import gdal, osr
from qgis.core import (
    QgsCoordinateTransformContext,
    QgsFeature,
    QgsField,
    QgsGeometry,
    QgsPointXY,
    QgsVectorFileWriter,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QVariant

# Quelques villes du Bénin (longitude, latitude).
CITIES = [
    ("Cotonou", 2.4183, 6.3654),
    ("Porto-Novo", 2.6036, 6.4969),
    ("Parakou", 2.6289, 9.3372),
]


def memory_points(crs_authid: str = "EPSG:4326", name: str = "villes") -> QgsVectorLayer:
    """Couche mémoire de points (les villes ci-dessus)."""
    layer = QgsVectorLayer(f"Point?crs={crs_authid}", name, "memory")
    provider = layer.dataProvider()
    provider.addAttributes([QgsField("nom", QVariant.String), QgsField("rang", QVariant.Int)])
    layer.updateFields()
    features = []
    for rank, (city, lon, lat) in enumerate(CITIES, start=1):
        feature = QgsFeature(layer.fields())
        feature.setAttributes([city, rank])
        feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(lon, lat)))
        features.append(feature)
    provider.addFeatures(features)
    layer.updateExtents()
    return layer


def write_vector(layer: QgsVectorLayer, path: str, driver: str, layer_name: str = None,
                 append_to_existing: bool = False) -> str:
    """Écrit une couche dans un fichier (shapefile, GeoPackage, GeoJSON…)."""
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = driver
    if layer_name:
        options.layerName = layer_name
    if append_to_existing:
        options.actionOnExistingFile = QgsVectorFileWriter.ActionOnExistingFile.CreateOrOverwriteLayer
    result = QgsVectorFileWriter.writeAsVectorFormatV3(
        layer, path, QgsCoordinateTransformContext(), options
    )
    assert result[0] == QgsVectorFileWriter.WriterError.NoError, result
    return path


def make_shapefile(folder, with_prj: bool = True) -> str:
    path = write_vector(memory_points(), os.path.join(folder, "villes.shp"), "ESRI Shapefile")
    if not with_prj:
        os.remove(os.path.join(folder, "villes.prj"))
    return path


def make_geojson(folder) -> str:
    path = os.path.join(folder, "villes.geojson")
    data = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"nom": city},
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
            }
            for city, lon, lat in CITIES
        ],
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    return path


def make_geopackage(folder) -> str:
    """GeoPackage à deux couches : « villes » et « villes_utm »."""
    path = os.path.join(folder, "benin.gpkg")
    write_vector(memory_points(), path, "GPKG", "villes")
    utm = memory_points()
    write_vector(utm, path, "GPKG", "villes_bis", append_to_existing=True)
    return path


def make_geotiff(folder, epsg: int = 32631) -> str:
    """Petit raster 10 × 10 sur Cotonou, valeurs = indice de ligne."""
    path = os.path.join(folder, "altitude.tif")
    dataset = gdal.GetDriverByName("GTiff").Create(path, 10, 10, 1, gdal.GDT_Float32)
    dataset.SetGeoTransform((430000, 100, 0, 710000, 0, -100))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    dataset.SetProjection(srs.ExportToWkt())
    band = dataset.GetRasterBand(1)
    values = [float(row) for row in range(10) for _ in range(10)]
    band.WriteRaster(0, 0, 10, 10, struct.pack("100f", *values))
    dataset.FlushCache()
    dataset = None
    return path


def make_csv(folder, name: str, text: str, encoding: str = "utf-8") -> str:
    path = os.path.join(folder, name)
    with open(path, "w", encoding=encoding, newline="") as handle:
        handle.write(text)
    return path


# Parcelles carrées (côté en mètres) près de Cotonou, en UTM 31N.
PARCELS = [
    # (nom, code, x0, y0, côté)
    ("L'Akpakpa", 1, 435_000, 704_000, 1000),
    ("Fidjrossè", 2, 430_000, 704_000, 500),
    ("100%_bio", 3, 440_000, 704_000, 200),
    ("Ganhi", 4, 436_000, 706_000, 100),
]


def memory_parcels(name: str = "parcelles") -> QgsVectorLayer:
    """Couche mémoire de polygones (EPSG:32631) avec les champs nom, code, valeur."""
    layer = QgsVectorLayer("Polygon?crs=EPSG:32631", name, "memory")
    provider = layer.dataProvider()
    provider.addAttributes([QgsField("nom", QVariant.String), QgsField("code", QVariant.Int),
                            QgsField("valeur", QVariant.Double)])
    layer.updateFields()
    features = []
    for nom, code, x0, y0, side in PARCELS:
        feature = QgsFeature(layer.fields())
        feature.setAttributes([nom, code, code * 1.5])
        feature.setGeometry(QgsGeometry.fromWkt(
            f"POLYGON(({x0} {y0}, {x0 + side} {y0}, {x0 + side} {y0 + side}, "
            f"{x0} {y0 + side}, {x0} {y0}))"
        ))
        features.append(feature)
    provider.addFeatures(features)
    layer.updateExtents()
    return layer


def make_parcels(folder, driver: str = "GPKG") -> QgsVectorLayer:
    """Écrit les parcelles dans un fichier (GeoPackage ou shapefile) et l'ouvre."""
    extension = {"GPKG": "gpkg", "ESRI Shapefile": "shp"}[driver]
    path = os.path.join(folder, f"parcelles.{extension}")
    write_vector(memory_parcels(), path, driver, "parcelles" if driver == "GPKG" else None)
    layer = QgsVectorLayer(path, "parcelles", "ogr")
    assert layer.isValid()
    return layer


def memory_polygons(wkts_and_attributes, crs_authid: str = "EPSG:32631", name: str = "zones",
                    fields=(("nom", "text"),)) -> QgsVectorLayer:
    """Couche mémoire de polygones à partir de ``[(wkt, [valeurs…]), …]``."""
    layer = QgsVectorLayer(f"Polygon?crs={crs_authid}", name, "memory")
    types = {"text": QVariant.String, "integer": QVariant.Int, "decimal": QVariant.Double}
    layer.dataProvider().addAttributes([QgsField(n, types[t]) for n, t in fields])
    layer.updateFields()
    features = []
    for wkt, attributes in wkts_and_attributes:
        feature = QgsFeature(layer.fields())
        feature.setAttributes(list(attributes))
        feature.setGeometry(QgsGeometry.fromWkt(wkt))
        features.append(feature)
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()
    return layer


def square(x0: float, y0: float, side: float) -> str:
    return (f"POLYGON(({x0} {y0}, {x0 + side} {y0}, {x0 + side} {y0 + side}, "
            f"{x0} {y0 + side}, {x0} {y0}))")
