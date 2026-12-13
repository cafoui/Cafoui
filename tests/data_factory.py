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

from cafoui.core.attributes import qt_field_types

_T = qt_field_types()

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
    provider.addAttributes([QgsField("nom", _T["text"]), QgsField("rang", _T["integer"])])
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
    provider.addAttributes([QgsField("nom", _T["text"]), QgsField("code", _T["integer"]),
                            QgsField("valeur", _T["decimal"])])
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
    types = qt_field_types()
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


# ----------------------------------------------------------------------
# Fichiers de terrain : GPS (GPX) et Google Earth (KML, KMZ)
# ----------------------------------------------------------------------
GPX_TEXT = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Cafoui tests" xmlns="http://www.topografix.com/GPX/1/1">
  <wpt lat="6.3654" lon="2.4183"><ele>12</ele><name>Borne B1</name></wpt>
  <wpt lat="6.3660" lon="2.4190"><ele>13</ele><name>Borne B2</name></wpt>
  <trk><name>Relevé du matin</name><trkseg>
    <trkpt lat="6.3654" lon="2.4183"><ele>12</ele><time>2026-12-01T08:00:00Z</time></trkpt>
    <trkpt lat="6.3660" lon="2.4190"><ele>13</ele><time>2026-12-01T08:05:00Z</time></trkpt>
    <trkpt lat="6.3670" lon="2.4195"><ele>14</ele><time>2026-12-01T08:10:00Z</time></trkpt>
  </trkseg></trk>
</gpx>
"""

KML_TEXT = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>Terrain</name>
<Folder><name>Puits</name>
<Placemark><name>Puits 1</name><description>Eau potable</description>
<Point><coordinates>2.42,6.37,0</coordinates></Point></Placemark>
<Placemark><name>Puits 2</name><Point><coordinates>2.43,6.38,0</coordinates></Point></Placemark>
</Folder>
<Folder><name>Zones</name>
<Placemark><name>Zone A</name><Polygon><outerBoundaryIs><LinearRing>
<coordinates>2.41,6.36 2.42,6.36 2.42,6.37 2.41,6.36</coordinates>
</LinearRing></outerBoundaryIs></Polygon></Placemark>
</Folder></Document></kml>
"""


def make_gpx(folder) -> str:
    path = os.path.join(folder, "releve.gpx")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(GPX_TEXT)
    return path


def make_kml(folder, zipped: bool = False) -> str:
    """Fichier KML (ou KMZ : le même KML compressé, sous le nom doc.kml)."""
    if not zipped:
        path = os.path.join(folder, "terrain.kml")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(KML_TEXT)
        return path
    import zipfile

    path = os.path.join(folder, "terrain.kmz")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("doc.kml", KML_TEXT)
    return path


# ----------------------------------------------------------------------
# MNT synthétique : une colline ronde sur un plateau
# ----------------------------------------------------------------------
DEM_ORIGIN = (430_000, 710_000)   # coin haut-gauche, UTM 31N
DEM_SIZE = 100                    # 100 × 100 cellules de 10 m (1 km de côté)


def make_dem(folder, epsg: int = 32631) -> str:
    """Colline de 50 m (sommet à 60 m au centre) sur un plateau à 10 m.

    En ``epsg`` autre que 32631, le MNT est reprojeté (ex. 4326 pour des degrés).
    """
    import numpy

    rows, columns = numpy.mgrid[0:DEM_SIZE, 0:DEM_SIZE]
    distance = numpy.hypot(rows - 50, columns - 50) * 10          # mètres au centre
    dem = (10 + 50 * numpy.clip(1 - distance / 400, 0, None)).astype(numpy.float32)
    path = os.path.join(folder, "mnt.tif")
    dataset = gdal.GetDriverByName("GTiff").Create(path, DEM_SIZE, DEM_SIZE, 1,
                                                   gdal.GDT_Float32)
    dataset.SetGeoTransform((DEM_ORIGIN[0], 10, 0, DEM_ORIGIN[1], 0, -10))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32631)
    dataset.SetProjection(srs.ExportToWkt())
    dataset.GetRasterBand(1).WriteArray(dem)
    dataset = None
    if epsg != 32631:
        warped = os.path.join(folder, f"mnt_{epsg}.tif")
        gdal.Warp(warped, path, dstSRS=f"EPSG:{epsg}")
        return warped
    return path
