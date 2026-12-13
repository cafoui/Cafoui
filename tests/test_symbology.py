"""Symbologie et étiquettes (module 13), partie cœur."""

import pytest
from qgis.core import (
    QgsCategorizedSymbolRenderer,
    QgsGraduatedSymbolRenderer,
    QgsMapSettings,
    QgsProject,
    QgsRasterLayer,
    QgsSingleBandPseudoColorRenderer,
    QgsSingleSymbolRenderer,
)
from qgis.PyQt.QtCore import QSize

from cafoui.core.symbology import (
    CLASS_METHODS,
    COLOR_RAMPS,
    MAX_CATEGORIES,
    PALETTE,
    StyleError,
    SymbolStyle,
    apply_categories,
    apply_classes,
    apply_labels,
    apply_raster_ramp,
    apply_single,
    current_style,
    label_settings,
    legend_items,
    make_ramp,
    set_item,
    style_kind,
    unique_values,
)
from tests import data_factory as factory


@pytest.fixture
def zones(qgis_app):
    """Douze carrés : nom, type de sol (3 valeurs + une vide), population."""
    rows = []
    for i in range(12):
        sol = ("argile", "sable", "latérite", None)[i % 4]
        rows.append((factory.square(431000 + i * 100, 705000, 80), [f"Z{i}", sol, i * i * 10]))
    return factory.memory_polygons(rows, fields=(("nom", "text"), ("sol", "text"),
                                                 ("population", "integer")))


def test_single_symbol_round_trip(zones):
    style = SymbolStyle(color="#ff8800", outline_color="#112233", outline_width=0.5,
                        opacity=0.7)
    apply_single(zones, style)
    assert isinstance(zones.renderer(), QgsSingleSymbolRenderer) and style_kind(zones) == "single"
    read = current_style(zones)
    assert (read.color, read.outline_color, read.outline_width) == ("#ff8800", "#112233", 0.5)
    assert zones.opacity() == pytest.approx(0.7)


def test_single_symbol_for_points_and_lines(qgis_app):
    points = factory.memory_points()
    apply_single(points, SymbolStyle(color="#00aa00", size=4))
    assert current_style(points).size == 4
    assert points.renderer().symbol().color().name() == "#00aa00"


def test_categories(zones):
    assert unique_values(zones, "sol") == ["argile", "latérite", "sable", None]
    assert apply_categories(zones, "sol") == 4
    assert isinstance(zones.renderer(), QgsCategorizedSymbolRenderer)
    items = legend_items(zones)
    assert [label for label, _ in items] == ["argile", "latérite", "sable", "(sans valeur)"]
    assert [color for _, color in items[:3]] == list(PALETTE[:3])
    set_item(zones, 1, color="#000000", label="Terre de barre")
    assert legend_items(zones)[1] == ("Terre de barre", "#000000")
    with pytest.raises(StyleError, match="n'existe pas"):
        set_item(zones, 9, color="#000000")


def test_too_many_categories_go_to_others(zones):
    rows = [(factory.square(431000 + i * 10, 705000, 5), [f"v{i:03d}"]) for i in range(60)]
    many = factory.memory_polygons(rows)
    assert apply_categories(many, "nom") == MAX_CATEGORIES + 1
    assert legend_items(many)[-1][0] == "Autres valeurs"


@pytest.mark.parametrize("method", sorted(CLASS_METHODS))
def test_classes(zones, method):
    bounds = apply_classes(zones, "population", method, 4, "bleus")
    assert isinstance(zones.renderer(), QgsGraduatedSymbolRenderer)
    assert style_kind(zones) == "classes" and len(bounds) == 4
    assert bounds[0][0] == pytest.approx(0) and bounds[-1][1] == pytest.approx(1210)
    colors = [color for _, color in legend_items(zones)]
    assert colors[0] == "#eaf3fb" and colors[-1] == "#123f73"     # dégradé « Bleus »


def test_classes_errors(zones):
    with pytest.raises(StyleError, match="pas un champ numérique"):
        apply_classes(zones, "sol")
    with pytest.raises(StyleError, match="entre 2 et 12"):
        apply_classes(zones, "population", classes=20)
    with pytest.raises(StyleError, match="Champ inconnu"):
        apply_classes(zones, "altitude")


def test_ramps_are_valid():
    for key, (_label, colors) in COLOR_RAMPS.items():
        ramp = make_ramp(key)
        assert ramp.color1().name() == colors[0] and ramp.color2().name() == colors[-1]


def test_labels(zones):
    assert label_settings(zones)["field"] == ""
    apply_labels(zones, "nom", size=11, color="#aa0000", halo=False)
    assert zones.labelsEnabled()
    assert label_settings(zones) == {"field": "nom", "size": 11, "color": "#aa0000",
                                     "halo": False}
    apply_labels(zones, None)
    assert not zones.labelsEnabled() and label_settings(zones)["field"] == ""


def test_styled_layer_renders(zones, tmp_path):
    """Le style et les étiquettes se dessinent sans erreur (rendu hors écran)."""
    from qgis.core import QgsMapRendererSequentialJob

    apply_classes(zones, "population")
    apply_labels(zones, "nom")
    settings = QgsMapSettings()
    settings.setLayers([zones])
    settings.setExtent(zones.extent())
    settings.setOutputSize(QSize(300, 100))
    settings.setDestinationCrs(zones.crs())
    job = QgsMapRendererSequentialJob(settings)
    job.start()
    job.waitForFinished()
    assert not job.renderedImage().isNull() and not job.errors()


def test_raster_ramp(qgis_app, tmp_path):
    dem = QgsRasterLayer(factory.make_geotiff(str(tmp_path)), "mnt")
    assert apply_raster_ramp(dem) == (0, 9)
    assert isinstance(dem.renderer(), QgsSingleBandPseudoColorRenderer)
    assert style_kind(dem) == "raster"
    assert apply_raster_ramp(dem, "bleus", minimum=2, maximum=6, classes=4) == (2, 6)
    with pytest.raises(StyleError, match="inférieur"):
        apply_raster_ramp(dem, minimum=5, maximum=5)
    with pytest.raises(StyleError, match="bande 3"):
        apply_raster_ramp(dem, band=3)


def test_style_is_saved_in_project(zones, tmp_path):
    apply_categories(zones, "sol")
    apply_labels(zones, "nom")
    path = str(tmp_path / "carte.gpkg")
    factory.write_vector(zones, path, "GPKG", "zones")
    from qgis.core import QgsVectorLayer

    layer = QgsVectorLayer(path, "zones", "ogr")
    apply_categories(layer, "sol")
    set_item(layer, 0, color="#123456")
    apply_labels(layer, "nom", size=12)
    project = QgsProject()
    project.addMapLayer(layer)
    assert project.write(str(tmp_path / "carte.qgz"))
    reopened = QgsProject()
    assert reopened.read(str(tmp_path / "carte.qgz"))
    again = reopened.mapLayersByName("zones")[0]
    assert legend_items(again)[0][1] == "#123456"
    assert label_settings(again)["size"] == 12


def test_few_values_give_no_empty_class(qgis_app):
    """Avec peu de valeurs, Jenks de QGIS crée des classes « 0 - 0 » : elles sont retirées."""
    rows = [(factory.square(431000 + i * 100, 705000, 80), [i * 10]) for i in range(8)]
    layer = factory.memory_polygons(rows, fields=(("population", "integer"),))
    bounds = apply_classes(layer, "population", "jenks", 5, "oranges")
    assert all(low < high for low, high in bounds) and bounds[0][0] == 0
    colors = [color for _, color in legend_items(layer)]
    assert colors[0] == "#fdeee0" and colors[-1] == "#a4410a"    # dégradé complet


# ----------------------------------------------------------------------
# Fichiers de style .qml (module 14c)
# ----------------------------------------------------------------------
def test_save_and_load_style_file(zones, tmp_path):
    from cafoui.core.symbology import load_style, save_style

    apply_classes(zones, "population", "quantile", 3, "rouges")
    apply_labels(zones, "nom", size=13)
    path = save_style(zones, str(tmp_path / "population"))
    assert path.endswith("population.qml")
    other = factory.memory_polygons(
        [(factory.square(0, 0, 10), ["a", "x", 5]), (factory.square(20, 0, 10), ["b", "y", 50])],
        fields=(("nom", "text"), ("sol", "text"), ("population", "integer")))
    assert load_style(other, path) == []
    assert style_kind(other) == "classes" and len(legend_items(other)) == 3
    assert label_settings(other)["size"] == 13
    # Les champs de la couche ne sont pas touchés par le style.
    assert other.fields().names() == ["nom", "sol", "population"]


def test_load_style_checks(zones, tmp_path):
    from cafoui.core.symbology import load_style, save_style

    apply_categories(zones, "sol")
    path = save_style(zones, str(tmp_path / "sols.qml"))
    with pytest.raises(StyleError, match="autre type de géométrie"):
        load_style(factory.memory_points(), path)
    without_field = factory.memory_polygons([(factory.square(0, 0, 10), ["a"])])
    warnings = load_style(without_field, path)
    assert len(warnings) == 1 and "« sol », absent" in warnings[0]
    with pytest.raises(StyleError, match="introuvable"):
        load_style(zones, str(tmp_path / "absent.qml"))
    bad = tmp_path / "faux.qml"
    bad.write_text("pas du XML", encoding="utf-8")
    with pytest.raises(StyleError, match="pas un style lisible"):
        load_style(zones, str(bad))
