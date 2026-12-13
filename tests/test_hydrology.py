"""Tests de l'hydrologie (core/hydrology.py), de l'exposition des versants
(core/relief.aspect) et de la méthode « écoulement » des zones inondables.

Données synthétiques : la vallée du module inondation (200 × 200 cellules de
10 m, axe nord-sud à la colonne 100, pente de 0,1 m par cellule vers l'axe et de
0,01 m par cellule vers le sud).
"""

import os

import numpy
import pytest
from osgeo import gdal
from qgis.core import QgsPointXY, QgsRasterLayer

from cafoui.core import hydrology
from cafoui.core.flood import FloodSettings, flood_zones
from cafoui.core.hydrology import (
    HYDRO_PROPERTY,
    FlowGrid,
    HydrologyError,
    Outlet,
    accumulate,
    edge_outlets,
    fill_depressions,
    flow_grid,
    height_above_drainage,
    is_hydrology_layer,
    label_basins,
    outlets_from_layer,
    prepare,
    snap_outlet,
    stream_links,
    threshold_cells,
)
from cafoui.core.relief import aspect, aspect_label, is_dem_candidate
from tests import data_factory as factory
from tests.test_flood import vector, write_dem


def valley(rows=40, columns=31):
    """Petite vallée en V vers le sud, axe à la colonne du milieu ; versants assez
    raides (2 m par cellule) pour que l'eau aille droit vers l'axe."""
    r, c = numpy.indices((rows, columns))
    return (100.0 - 0.5 * r + 2.0 * numpy.abs(c - columns // 2)).astype(numpy.float64)


def read(path):
    dataset = gdal.Open(path)
    return dataset.GetRasterBand(1).ReadAsArray()


def points_layer(wkts, names=None, crs="EPSG:32631"):
    """Couche de points (exutoires), avec un champ « nom » si ``names`` est donné."""
    from qgis.core import QgsFeature, QgsGeometry, QgsVectorLayer

    uri = f"Point?crs={crs}" + ("&field=nom:string" if names else "")
    layer = QgsVectorLayer(uri, "exutoires", "memory")
    for position, wkt in enumerate(wkts):
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromWkt(wkt))
        if names:
            feature["nom"] = names[position]
        layer.dataProvider().addFeature(feature)
    layer.updateExtents()
    return layer


@pytest.fixture
def dem(qgis_app, tmp_path):
    return QgsRasterLayer(write_dem(str(tmp_path / "mnt.tif")), "mnt")


# ----------------------------------------------------------------------
# Grille : comblement, sens, accumulation
# ----------------------------------------------------------------------
def test_pit_is_filled_and_drains():
    dem = valley()
    dem[20, 15] -= 8                       # cuvette au milieu de la vallée
    valid = numpy.ones(dem.shape, bool)
    filled = fill_depressions(dem, valid)
    assert filled[20, 15] > filled[21, 15]   # comblée : elle déborde vers l'aval
    assert filled[20, 15] <= dem[19, 15] + 1e-6
    # Ailleurs, le MNT n'est pas modifié.
    assert filled[5, 3] == dem[5, 3]
    grid = flow_grid(dem, valid, 10.0)
    assert grid.direction[20, 15] != 0
    # Toute l'eau finit par sortir : la cellule la plus chargée draine tout le MNT.
    assert grid.accumulation.max() == dem.size


def test_flat_area_still_drains():
    dem = numpy.full((15, 15), 5.0)
    valid = numpy.ones(dem.shape, bool)
    grid = flow_grid(dem, valid, 10.0)
    # Chaque cellule a un chemin vers le bord : la somme des sorties vaut tout le MNT.
    outlets = grid.valid.ravel() & (grid.down < 0)
    assert grid.accumulation[outlets].sum() == dem.size
    assert (grid.direction[1:-1, 1:-1] != 0).all()


def test_directions_follow_the_steepest_slope():
    grid = flow_grid(valley(), numpy.ones((40, 31), bool), 10.0)
    assert grid.direction[10, 5] == 1     # versant ouest : vers l'est (code 1)
    assert grid.direction[10, 25] == 5    # versant est : vers l'ouest (code 5)
    assert grid.direction[10, 15] == 7    # axe : vers le sud (code 7)
    # La sortie principale est au bas de l'axe.
    assert grid.accumulation.argmax() == grid.index(39, 15)


def test_nodata_cells_are_ignored():
    dem = valley()
    valid = numpy.ones(dem.shape, bool)
    valid[:, :3] = False
    grid = flow_grid(dem, valid, 10.0)
    assert (grid.direction[:, :3] == hydrology.NODATA_DIRECTION).all()
    assert grid.accumulation.reshape(dem.shape)[:, :3].sum() == 0
    assert grid.accumulation.max() <= valid.sum()


def test_empty_dem_is_refused():
    with pytest.raises(HydrologyError, match="aucune altitude"):
        flow_grid(numpy.zeros((5, 5)), numpy.zeros((5, 5), bool), 10.0)


def test_weighted_accumulation():
    grid = flow_grid(valley(), numpy.ones((40, 31), bool), 10.0)
    rain = numpy.full((40, 31), 2.0)
    assert accumulate(grid, rain).max() == pytest.approx(2.0 * 40 * 31)


def test_threshold_in_cells():
    grid = flow_grid(valley(), numpy.ones((40, 31), bool), 10.0)
    assert threshold_cells(grid, 0.01) == pytest.approx(100)    # 10 000 m² / 100 m²
    assert threshold_cells(grid, 1e-9) == 2
    with pytest.raises(HydrologyError):
        threshold_cells(grid, 0)


# ----------------------------------------------------------------------
# Réseau et ordre de Strahler
# ----------------------------------------------------------------------
def test_strahler_order_on_a_confluence():
    # Deux sources (0, 0) et (0, 2) se rejoignent en (1, 1), puis (2, 1) sort.
    valid = numpy.zeros((3, 3), bool)
    for row, column in ((0, 0), (0, 2), (1, 1), (2, 1)):
        valid[row, column] = True
    down = numpy.full(9, -1, dtype=numpy.int64)
    down[0] = down[2] = 4
    down[4] = 7
    filled = numpy.full((3, 3), numpy.nan)
    filled[0, 0] = filled[0, 2] = 3
    filled[1, 1], filled[2, 1] = 2, 1
    order = numpy.array([0, 2, 4, 7])
    grid = FlowGrid(3, 3, valid, filled, down, numpy.zeros((3, 3), numpy.uint8), order)
    grid.accumulation = accumulate(grid)
    links = stream_links(grid, 1)
    by_start = {link.cells[0]: link for link in links}
    assert by_start[0].cells == [0, 4] and by_start[0].order == 1
    assert by_start[2].order == 1
    assert by_start[4].cells == [4, 7] and by_start[4].order == 2
    assert by_start[4].upstream_cells == 4


def test_stream_links_of_a_valley():
    grid = flow_grid(valley(), numpy.ones((40, 31), bool), 10.0)
    links = stream_links(grid, 200)
    # Seul l'axe draine plus de 200 cellules : un tronçon d'ordre 1 qui sort au sud.
    assert len(links) == 1
    columns = {grid.row_column(cell)[1] for cell in links[0].cells}
    assert columns == {15}
    assert grid.row_column(links[0].cells[-1])[0] == 39


# ----------------------------------------------------------------------
# Bassins versants
# ----------------------------------------------------------------------
def test_snap_outlet_moves_to_the_stream():
    grid = flow_grid(valley(), numpy.ones((40, 31), bool), 10.0)
    # Point à 3 cellules à l'est de l'axe : accroché sur l'axe (colonne 15).
    assert grid.row_column(snap_outlet(grid, 20, 18, 3))[1] == 15
    # Sans accrochage, le point reste où il est.
    assert snap_outlet(grid, 20, 18, 0) == grid.index(20, 18)


def test_label_basins_and_sub_basins():
    grid = flow_grid(valley(), numpy.ones((40, 31), bool), 10.0)
    lower, upper = grid.index(39, 15), grid.index(19, 15)
    labels = label_basins(grid, [lower, upper])
    assert labels[39, 15] == 1 and labels[19, 15] == 2
    assert labels[5, 15] == 2                 # en amont du second exutoire
    assert labels[30, 15] == 1
    # Les deux bassins couvrent ensemble tout ce qui s'écoule vers l'exutoire du bas.
    assert (labels > 0).sum() == grid.accumulation[lower]


def test_edge_outlets_sorted_by_size():
    grid = flow_grid(valley(), numpy.ones((40, 31), bool), 10.0)
    outlets = edge_outlets(grid, 2)
    assert outlets[0] == grid.index(39, 15)
    sizes = grid.accumulation[outlets]
    assert list(sizes) == sorted(sizes, reverse=True)


def test_height_above_drainage():
    dem = valley()
    grid = flow_grid(dem, numpy.ones(dem.shape, bool), 10.0)
    drains = numpy.zeros(dem.shape, bool)
    drains[:, 15] = True
    height, distance = height_above_drainage(grid, dem, drains)
    assert height[10, 15] == 0 and distance[10, 15] == 0
    assert height[10, 10] == pytest.approx(10)     # 5 cellules × 2 m
    assert distance[10, 10] == pytest.approx(50)
    # Sans drain, l'eau sort du MNT : hauteur inconnue.
    height, _distance = height_above_drainage(grid, dem, numpy.zeros(dem.shape, bool))
    assert numpy.isnan(height).all()


# ----------------------------------------------------------------------
# Calcul complet (fichiers, couches)
# ----------------------------------------------------------------------
def test_streams_file_and_layer(dem, tmp_path):
    layers, result = hydrology.run(dem, str(tmp_path / "reseau"), "streams",
                                   threshold_km2=0.5,
                                   accumulation_path=str(tmp_path / "acc"),
                                   direction_path=str(tmp_path / "dir.tif"))
    assert result.path.endswith("reseau.gpkg") and os.path.exists(result.path)
    assert os.path.exists(str(tmp_path / "acc.tif"))
    assert set(result.rasters) == {"accumulation", "direction"}
    accumulation, direction, streams = layers
    assert isinstance(accumulation, QgsRasterLayer) and accumulation.isValid()
    assert direction.renderer().type() == "paletted"
    assert streams.isValid() and streams.featureCount() == result.count >= 1
    assert streams.name() == "Cours d'eau calculés — mnt"
    assert streams.renderer().type() == "graduatedSymbol"
    assert {f.name() for f in streams.fields()} >= {"ordre", "longueur_m", "bassin_km2"}
    # L'axe de la vallée (x = 431 005) porte le cours d'eau principal.
    main = max(streams.getFeatures(), key=lambda f: f["bassin_km2"])
    assert abs(main.geometry().centroid().asPoint().x() - 431_005) < 15
    assert main["bassin_km2"] > 3
    assert result.total_km > 1 and result.max_order >= 1
    assert "tronçons" in result.message()
    for layer in layers:
        assert is_hydrology_layer(layer) and not is_dem_candidate(layer)
    assert streams.customProperty(HYDRO_PROPERTY) == "streams"
    # Surface drainée en km² : le maximum vaut presque tout le MNT (4 km²).
    stats = accumulation.dataProvider().bandStatistics(1)
    assert stats.maximumValue == pytest.approx(4, abs=0.3)


def test_basins_from_points(dem, tmp_path):
    points = points_layer(["POINT(431030 709000)"])
    outlets = outlets_from_layer(points, dem)
    assert outlets[0].name == "Bassin 1"
    layers, result = hydrology.run(dem, str(tmp_path / "bassins"), "basins",
                                   outlets=outlets, snap_distance=50)
    basins = layers[-1]
    assert basins.featureCount() == 1 and result.count == 1
    feature = next(basins.getFeatures())
    # Exutoire au milieu de la vallée : un peu plus de la moitié nord du MNT (2 km²).
    assert feature["surface_km2"] == pytest.approx(2, abs=0.2)
    assert feature["amont_km2"] == pytest.approx(feature["surface_km2"])
    assert feature.geometry().area() / 1e6 == pytest.approx(feature["surface_km2"], rel=0.02)
    assert basins.renderer().type() == "categorizedSymbol"
    assert "km²" in result.message()


def test_basins_points_names_and_outside(dem, tmp_path):
    points = points_layer(
        ["POINT(431005 709000)", "POINT(431005 708500)", "POINT(500000 800000)"],
        ["Amont", "Aval", "Loin"])
    outlets = outlets_from_layer(points, dem, "nom")
    layers, result = hydrology.run(dem, str(tmp_path / "b.gpkg"), "basins", outlets=outlets)
    basins = {f["nom"]: f for f in layers[-1].getFeatures()}
    assert set(basins) == {"Amont", "Aval"}
    assert any("hors du MNT" in note for note in result.notes)
    # Sous-bassin : « Aval » ne compte que sa propre surface, mais draine les deux.
    assert basins["Aval"]["amont_km2"] == pytest.approx(
        basins["Aval"]["surface_km2"] + basins["Amont"]["surface_km2"], rel=0.01)


def test_automatic_basins(dem, tmp_path):
    layers, result = hydrology.run(dem, str(tmp_path / "b"), "basins", threshold_km2=1)
    assert result.count == 1
    assert result.areas_km2[0][1] > 3.5


def test_selected_points_only(dem, qgis_app):
    points = points_layer(["POINT(431005 709000)", "POINT(431005 708500)"])
    points.selectByIds([next(points.getFeatures()).id()])
    assert len(outlets_from_layer(points, dem, only_selected=True)) == 1
    points.removeSelection()
    with pytest.raises(HydrologyError, match="sélectionné"):
        outlets_from_layer(points, dem, only_selected=True)


def test_outlets_in_degrees_are_reprojected(dem):
    points = points_layer(["POINT(2.38 6.42)"], crs="EPSG:4326")
    outlet = outlets_from_layer(points, dem)[0]
    assert 400_000 < outlet.x < 450_000 and 700_000 < outlet.y < 720_000


def test_geographic_dem_is_reprojected(qgis_app, tmp_path):
    layer = QgsRasterLayer(write_dem(str(tmp_path / "mnt.tif"), 4326), "mnt")
    _layers, result = hydrology.run(layer, str(tmp_path / "r"), "streams", threshold_km2=1)
    assert any("UTM 31N" in note for note in result.notes)
    assert result.count >= 1


def test_wrong_inputs(dem, tmp_path):
    output = str(tmp_path / "r.gpkg")
    with pytest.raises(HydrologyError, match="valide"):
        prepare(None, output)
    with pytest.raises(HydrologyError, match="inconnu"):
        prepare(dem, output, "lacs")
    with pytest.raises(HydrologyError, match="positif"):
        prepare(dem, output, threshold_km2=0)
    with pytest.raises(HydrologyError, match="n'existe pas"):
        prepare(dem, str(tmp_path / "absent" / "r.gpkg"))
    with pytest.raises(HydrologyError, match="fichier du résultat"):
        prepare(dem, "")
    with pytest.raises(HydrologyError, match="points"):
        outlets_from_layer(vector("LineString", ["LINESTRING(0 0, 1 1)"]), dem)
    with pytest.raises(HydrologyError, match="Baissez|baissez"):
        hydrology.run(dem, output, "streams", threshold_km2=500)
    with pytest.raises(HydrologyError, match="superposent"):
        hydrology.run(dem, output, "basins", outlets=[Outlet(0, 0)])


def test_too_large(dem, tmp_path, monkeypatch):
    monkeypatch.setattr(hydrology, "MAX_CELLS", 100)
    with pytest.raises(HydrologyError, match="trop grand"):
        prepare(dem, str(tmp_path / "r.gpkg"))


def test_progress_is_reported(dem, tmp_path):
    values = []
    hydrology.compute(prepare(dem, str(tmp_path / "r.gpkg")), values.append)
    assert values[-1] == 100 and values == sorted(values)


# ----------------------------------------------------------------------
# Exposition des versants
# ----------------------------------------------------------------------
def test_aspect(qgis_app, tmp_path):
    hill = QgsRasterLayer(factory.make_dem(str(tmp_path)), "mnt")
    layer = aspect(hill, str(tmp_path / "exposition"))
    assert layer.isValid() and layer.name() == "Exposition des versants"
    assert not is_dem_candidate(layer)
    provider = layer.dataProvider()
    east = provider.sample(QgsPointXY(430_705, 709_495), 1)[0]
    north = provider.sample(QgsPointXY(430_505, 709_695), 1)[0]
    assert east == pytest.approx(90, abs=3)
    assert north == pytest.approx(0, abs=3) or north == pytest.approx(360, abs=3)
    assert layer.renderer().type() == "singlebandpseudocolor"


def test_aspect_label():
    assert aspect_label(0) == "Nord"
    assert aspect_label(359) == "Nord"
    assert aspect_label(90) == "Est"
    assert aspect_label(225) == "Sud-ouest"
    assert aspect_label(-45) == "Nord-ouest"


# ----------------------------------------------------------------------
# Inondation, méthode « écoulement »
# ----------------------------------------------------------------------
def test_flood_flow_method(dem, tmp_path):
    river = vector("LineString", ["LINESTRING(431005 710000, 431005 708000)"])
    # Seuils décalés : pas d'altitude du MNT pile sur une limite de classe.
    thresholds = (1.05, 3.05, 5.05)
    distance = flood_zones(dem, river, str(tmp_path / "a.tif"), FloodSettings(thresholds))
    flow = flood_zones(dem, river, str(tmp_path / "b.tif"),
                       FloodSettings(thresholds, method="flow"))
    # Vallée simple : l'eau descend droit vers la rivière, les deux méthodes concordent.
    for value in (1, 2, 3):
        assert flow.areas[value] == pytest.approx(distance.areas[value], abs=0.5)


def test_flood_flow_ignores_water_it_cannot_reach(dem, tmp_path):
    # Rivière sur le versant ouest seulement (colonne 50) : le versant est s'écoule
    # vers l'axe puis sort au sud, sans la rencontrer.
    river = vector("LineString", ["LINESTRING(430505 710000, 430505 708000)"])
    flow = flood_zones(dem, river, str(tmp_path / "b.tif"), FloodSettings(method="flow"))
    assert read(flow.path)[100, 150] == 0          # hors étude : l'eau n'y arrive pas
    distance = flood_zones(dem, river, str(tmp_path / "a.tif"))
    assert read(distance.path)[100, 150] != 0


def test_flood_method_is_checked():
    with pytest.raises(Exception, match="inconnue"):
        FloodSettings(method="pluie").check()
