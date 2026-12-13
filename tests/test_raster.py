"""Tests du module 20 (rasters et imagerie) : sans affichage, sur de petits GeoTIFF fabriqués."""

import os

import numpy
import pytest
from osgeo import gdal, osr
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsGeometry,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
    QgsVectorLayer,
)

from cafoui.core import raster
from cafoui.core.raster import RasterError, Rule

X0, Y0, CELL, SIZE = 430_000.0, 710_000.0, 10.0, 20


def write_tif(path, bands, nodata=None, epsg=32631, origin=(X0, Y0), cell=CELL):
    rows, columns = bands[0].shape
    dataset = gdal.GetDriverByName("GTiff").Create(str(path), columns, rows, len(bands),
                                                   gdal.GDT_Float32)
    dataset.SetGeoTransform((origin[0], cell, 0, origin[1], 0, -cell))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    dataset.SetProjection(srs.ExportToWkt())
    for index, values in enumerate(bands, start=1):
        band = dataset.GetRasterBand(index)
        if nodata is not None:
            band.SetNoDataValue(nodata)
        band.WriteArray(values.astype(numpy.float32))
    dataset.FlushCache()
    dataset = None
    return str(path)


@pytest.fixture
def rows_raster(qgis_app, tmp_path):
    """Valeur = numéro de ligne (0 en haut … 19 en bas) ; une cellule sans donnée."""
    values = numpy.repeat(numpy.arange(SIZE, dtype=float)[:, None], SIZE, axis=1)
    values[19, 19] = -1
    layer = QgsRasterLayer(write_tif(tmp_path / "lignes.tif", [values], nodata=-1), "lignes")
    assert layer.isValid()
    return layer


@pytest.fixture
def image(qgis_app, tmp_path):
    """Image à 4 bandes (R, V, B, PIR) : moitié gauche sol nu (NDVI 0), droite végétation (0,6)."""
    red = numpy.full((SIZE, SIZE), 50.0)
    nir = numpy.full((SIZE, SIZE), 200.0)
    red[:, :10] = 100
    nir[:, :10] = 100
    green = blue = numpy.full((SIZE, SIZE), 30.0)
    layer = QgsRasterLayer(write_tif(tmp_path / "image.tif", [red, green, blue, nir]), "image")
    assert layer.isValid() and layer.bandCount() == 4
    return layer


def square(x, y, size, crs="EPSG:32631", name="zones", features=None):
    layer = QgsVectorLayer(f"Polygon?crs={crs}&field=nom:string", name, "memory")
    items = features or [("A", x, y, size)]
    feats = []
    for label, fx, fy, fsize in items:
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromRect(QgsRectangle(fx, fy - fsize, fx + fsize, fy)))
        feature.setAttributes([label])
        feats.append(feature)
    layer.dataProvider().addFeatures(feats)
    return layer


def read(path):
    dataset = gdal.Open(path)
    band = dataset.GetRasterBand(1)
    return band.ReadAsArray(), band.GetNoDataValue(), dataset


# ----------------------------------------------------------------------
# 20a — Statistiques zonales
# ----------------------------------------------------------------------
def test_compute_stats():
    stats = raster.compute_stats(numpy.array([1.0, 2.0, 2.0, 5.0]))
    assert stats == {"mean": 2.5, "min": 1.0, "max": 5.0, "sum": 10.0,
                     "std": pytest.approx(1.5), "count": 4, "majority": 2.0}
    empty = raster.compute_stats(numpy.array([]))
    assert empty["count"] == 0 and empty["mean"] is None


def test_zonal_statistics(rows_raster):
    zones = square(0, 0, 0, features=[
        ("haut", X0, Y0, 50),                    # lignes 0 à 4, 25 cellules
        ("dehors", X0 + 5000, Y0, 50),           # hors du raster
        ("minuscule", X0 + 102, Y0 - 32, 2),     # plus petit qu'une cellule (ligne 3)
        ("coin", X0 + 190, Y0 - 190, 10),        # la cellule sans donnée
    ])
    result, report = raster.zonal_statistics(zones, rows_raster)
    assert result.featureCount() == 4
    assert zones.fields().names() == ["nom"]                 # l'original n'est pas modifié
    assert result.fields().names() == ["nom", "moyenne", "minimum", "maximum", "somme",
                                       "ecart_type", "nb_cellules", "majorite"]
    rows = {f["nom"]: f for f in result.getFeatures()}
    top = rows["haut"]
    assert (top["moyenne"], top["minimum"], top["maximum"]) == (2, 0, 4)
    assert top["somme"] == 50 and top["nb_cellules"] == 25 and top["majorite"] == 0
    assert top["ecart_type"] == pytest.approx(numpy.sqrt(2))
    assert rows["minuscule"]["nb_cellules"] == 1 and rows["minuscule"]["moyenne"] == 3
    assert rows["dehors"]["nb_cellules"] == 0
    assert rows["coin"]["nb_cellules"] == 0                    # sans donnée : ignorée
    assert report.zones == 4 and report.empty == 2
    assert "2 zone(s) sans valeur" in report.message()


def test_zonal_statistics_options(rows_raster):
    zones = square(0, 0, 0, features=[("a", X0, Y0, 50), ("b", X0, Y0 - 100, 50)])
    zones.selectByExpression("\"nom\" = 'b'")
    result, _ = raster.zonal_statistics(zones, rows_raster, stats=("mean", "count"),
                                        prefix="alt_", only_selected=True)
    assert result.fields().names() == ["nom", "alt_moyenne", "alt_nb_cellules"]
    (feature,) = result.getFeatures()
    assert feature["alt_moyenne"] == 12            # lignes 10 à 14
    zones.removeSelection()
    with pytest.raises(RasterError, match="sélectionnée"):
        raster.zonal_statistics(zones, rows_raster, only_selected=True)
    with pytest.raises(RasterError, match="bande 2"):
        raster.zonal_statistics(zones, rows_raster, band=2)
    with pytest.raises(RasterError, match="statistique"):
        raster.zonal_statistics(zones, rows_raster, stats=())


def test_zonal_field_names_do_not_clash(rows_raster):
    zones = QgsVectorLayer("Polygon?crs=EPSG:32631&field=moyenne:double", "z", "memory")
    feature = QgsFeature(zones.fields())
    feature.setGeometry(QgsGeometry.fromRect(QgsRectangle(X0, Y0 - 50, X0 + 50, Y0)))
    zones.dataProvider().addFeatures([feature])
    result, report = raster.zonal_statistics(zones, rows_raster, stats=("mean",))
    assert result.fields().names() == ["moyenne", "moyenne_2"]
    assert report.fields == ["moyenne_2"]


def test_zonal_statistics_other_crs(rows_raster):
    """Zones en degrés (EPSG:4326) sur un raster en UTM : reprojetées à la volée."""
    rect = QgsGeometry.fromRect(QgsRectangle(X0, Y0 - 50, X0 + 50, Y0))
    rect.transform(QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:32631"),
                                          QgsCoordinateReferenceSystem("EPSG:4326"),
                                          QgsProject.instance()))
    zones = QgsVectorLayer("Polygon?crs=EPSG:4326&field=nom:string", "z", "memory")
    feature = QgsFeature(zones.fields())
    feature.setGeometry(rect)
    zones.dataProvider().addFeatures([feature])
    result, _ = raster.zonal_statistics(zones, rows_raster, stats=("mean", "count"))
    (feature,) = result.getFeatures()
    assert 20 <= feature["nb_cellules"] <= 30 and feature["moyenne"] == pytest.approx(2, abs=0.3)


def test_zonal_statistics_rejects_points(rows_raster):
    points = QgsVectorLayer("Point?crs=EPSG:32631", "p", "memory")
    with pytest.raises(RasterError, match="polygones"):
        raster.zonal_statistics(points, rows_raster)


# ----------------------------------------------------------------------
# 20b — Calculatrice, NDVI, reclassification
# ----------------------------------------------------------------------
def test_parse_expression():
    tree, refs = raster.parse_expression('("image@4" - "image@3") / 2')
    assert [(r.layer_name, r.band) for r in refs] == [("image", 4), ("image", 3)]
    assert raster.parse_expression('"mnt@1" > 100 AND "mnt@1" <= 200')[1][0].band == 1
    for bad, message in [("", "vide"), ("1 + 2", "Citez"), ('"a@1" +', "parenthèses"),
                         ('"a@1" + foo', "Nom inconnu"), ('__import__("os")', "Citez"),
                         ('"a@1" + open(1)', "Fonction inconnue"),
                         ('"a@1".real', "non permis")]:
        with pytest.raises(RasterError, match=message):
            raster.parse_expression(bad)


def test_raster_calculator(image, tmp_path):
    project = QgsProject()
    project.addMapLayer(image, False)
    layer = raster.raster_calculator('"image@4" * 2 + max("image@1", 60) ^ 1 / 10', project,
                                     str(tmp_path / "calcul"))
    assert layer.isValid() and layer.source().endswith("calcul.tif")
    values, nodata, _ = read(layer.source())
    assert values[0, 0] == pytest.approx(100 * 2 + 10)       # gauche : PIR 100, rouge 100
    assert values[0, 15] == pytest.approx(200 * 2 + 6)       # droite : PIR 200, rouge 50→60
    assert nodata == raster.NODATA
    # Conditions : 1 où c'est vrai, 0 sinon ; division par zéro → sans donnée.
    layer = raster.raster_calculator('("image@4" > 150) and ("image@2" = 30)', project,
                                     str(tmp_path / "condition.tif"))
    values, _, _ = read(layer.source())
    assert values[0, 0] == 0 and values[0, 15] == 1
    layer = raster.raster_calculator('"image@1" / ("image@4" - 100)', project,
                                     str(tmp_path / "zero.tif"))
    values, nodata, _ = read(layer.source())
    assert values[0, 0] == nodata and values[0, 15] == pytest.approx(0.5)
    with pytest.raises(RasterError, match="inconnu"):
        raster.raster_calculator('"absent@1" + 1', project, str(tmp_path / "x.tif"))
    with pytest.raises(RasterError, match="bande 9"):
        raster.raster_calculator('"image@9" + 1', project, str(tmp_path / "x.tif"))


def test_calculator_aligns_rasters(image, tmp_path):
    """Un second raster sur une autre grille est ramené sur celle du premier."""
    coarse = numpy.full((5, 5), 7.0)
    other = QgsRasterLayer(write_tif(tmp_path / "grossier.tif", [coarse], cell=40), "grossier")
    layer = raster.raster_calculator('"image@1" + "grossier@1"',
                                     {"image": image, "grossier": other},
                                     str(tmp_path / "somme.tif"))
    values, _, dataset = read(layer.source())
    assert (dataset.RasterXSize, dataset.RasterYSize) == (SIZE, SIZE)
    assert values[0, 15] == pytest.approx(57)


def test_ndvi(image, tmp_path):
    layer = raster.ndvi(image, 1, image, 4, str(tmp_path / "ndvi.tif"))
    values, _, _ = read(layer.source())
    assert values[5, 2] == pytest.approx(0)
    assert values[5, 15] == pytest.approx(0.6)
    assert layer.name() == "NDVI"
    renderer = layer.renderer()
    assert renderer.classificationMin() == -1 and renderer.classificationMax() == 1
    with pytest.raises(RasterError, match="différentes"):
        raster.ndvi(image, 4, image, 4, str(tmp_path / "x.tif"))


def test_reclassify(rows_raster, tmp_path):
    rules = [Rule(None, 5, 1), Rule(5, 10, 2), Rule(10, None, 3)]
    layer = raster.reclassify(rows_raster, 1, rules, str(tmp_path / "classes.tif"))
    values, nodata, dataset = read(layer.source())
    assert dataset.GetRasterBand(1).DataType == gdal.GDT_Int32
    assert list(values[[0, 4, 5, 9, 10, 18], 0]) == [1, 1, 2, 2, 3, 3]
    assert values[19, 19] == nodata                     # sans donnée au départ : le reste
    legend = [item.label for item in layer.renderer().classes()]
    assert legend == ["1 — moins de 5", "2 — 5 à 10", "3 — 10 et plus"]
    # Valeurs non classées : sans donnée, ou gardées.
    layer = raster.reclassify(rows_raster, 1, [Rule(0, 2, 100)], str(tmp_path / "p.tif"))
    values, nodata, _ = read(layer.source())
    assert values[1, 0] == 100 and values[3, 0] == nodata
    layer = raster.reclassify(rows_raster, 1, [Rule(0, 2, 100)], str(tmp_path / "k.tif"),
                              keep_others=True)
    values, _, _ = read(layer.source())
    assert values[1, 0] == 100 and values[3, 0] == 3


def test_rules_checks():
    with pytest.raises(RasterError, match="au moins une"):
        raster.check_rules([])
    with pytest.raises(RasterError, match="Classe 2"):
        raster.check_rules([Rule(0, 1, 1), Rule(5, 2, 2)])
    rules = raster.equal_interval_rules(0, 30, 3)
    assert [(r.minimum, r.maximum, r.value) for r in rules] == [
        (None, 10, 1), (10, 20, 2), (20, None, 3)]


# ----------------------------------------------------------------------
# 20c — Découpe
# ----------------------------------------------------------------------
def test_clip_raster_by_polygons(rows_raster, tmp_path):
    mask = square(0, 0, 0, features=[("a", X0 + 50, Y0 - 50, 50), ("b", X0 + 150, Y0, 30)])
    mask.selectByExpression("\"nom\" = 'a'")
    layer = raster.clip_raster(rows_raster, str(tmp_path / "decoupe"), mask, only_selected=True)
    values, nodata, dataset = read(layer.source())
    assert (dataset.RasterXSize, dataset.RasterYSize) == (5, 5)
    assert values[0, 0] == 5 and values[4, 0] == 9          # lignes 5 à 9 du raster
    assert layer.name() == "lignes (découpé)"
    # Tout le masque : emprise des deux polygones, « sans donnée » entre eux.
    layer = raster.clip_raster(rows_raster, str(tmp_path / "deux.tif"), mask)
    values, nodata, dataset = read(layer.source())
    assert dataset.RasterXSize == 13 and (values == nodata).any()


def test_clip_raster_errors(rows_raster, tmp_path):
    far = square(X0 + 10_000, Y0, 100)
    with pytest.raises(RasterError, match="ne recouvre pas"):
        raster.clip_raster(rows_raster, str(tmp_path / "x.tif"), far)
    with pytest.raises(RasterError, match="sélectionnée"):
        raster.clip_raster(rows_raster, str(tmp_path / "x.tif"), far, only_selected=True)
    with pytest.raises(RasterError, match="dossier"):
        raster.clip_raster(rows_raster, str(tmp_path / "absent" / "x.tif"), far)


def test_clip_raster_to_commune(qgis_app, tmp_path):
    """Un raster qui couvre Cotonou, découpé sur la commune (limites intégrées)."""
    from cafoui.core.benin import commune_geometry

    box = commune_geometry("Cotonou").boundingBox()
    width, height = int(box.width() // 100) + 4, int(box.height() // 100) + 4
    values = numpy.ones((height, width))
    path = write_tif(tmp_path / "large.tif", [values], cell=100,
                     origin=(box.xMinimum() - 200, box.yMaximum() + 200))
    layer = raster.clip_raster_to_commune(QgsRasterLayer(path, "image"), "cotonou",
                                          str(tmp_path / "cotonou.tif"))
    assert layer.name() == "image — Cotonou"
    result, nodata, dataset = read(layer.source())
    assert dataset.RasterXSize < width and (result == 1).sum() > 0
    assert (result == nodata).any()                            # hors de la commune
    with pytest.raises(RasterError):
        raster.clip_raster_to_commune(QgsRasterLayer(path, "image"), "Paris",
                                      str(tmp_path / "x.tif"))


def test_band_label_and_paths(image, tmp_path):
    assert raster.band_label(image, 2).startswith("Bande 2")
    assert raster.output_path(str(tmp_path / "a")) == str(tmp_path / "a") + ".tif"
    assert os.path.basename(raster.output_path(str(tmp_path / "b.TIF"))) == "b.TIF"
    with pytest.raises(RasterError, match="raster"):
        raster.raster_path(None)
