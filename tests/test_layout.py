"""Tests du cœur de la mise en page (module 5) : construction, enregistrement, export."""

import datetime
import os
import re

import pytest
from qgis.core import (
    QgsLayoutItemLegend,
    QgsLayoutItemPicture,
    QgsLayoutItemScaleBar,
    QgsProject,
    QgsRectangle,
)
from qgis.PyQt import sip
from qgis.PyQt.QtGui import QImage

from cafoui.core.layers import add_layer
from cafoui.core.project import configure_project
from cafoui.core.web_services import OPENSTREETMAP, xyz_layer
from cafoui.layout import composer
from cafoui.layout.composer import LayoutSettings
from tests import data_factory as factory

TODAY = datetime.date(2026, 8, 1)


@pytest.fixture
def project(qgis_app):
    project = QgsProject()
    configure_project(project)
    add_layer(project, factory.memory_parcels())
    yield project
    # Détruire le projet tout de suite : s'il survivait jusqu'à la sortie de Python,
    # il serait détruit après l'application QGIS, ce qui fait planter l'interpréteur.
    project.clear()
    sip.delete(project)


def item_ids(layout) -> set:
    return {item.id() for item in layout.items() if hasattr(item, "id") and item.id()}


def rect_mm(item) -> tuple:
    position, size = item.positionWithUnits(), item.sizeWithUnits()
    return position.x(), position.y(), size.width(), size.height()


# ----------------------------------------------------------------------
# Petits calculs
# ----------------------------------------------------------------------
@pytest.mark.parametrize("raw, expected", [
    (79_730, 100_000), (23_400, 25_000), (50_000, 50_000), (1_100, 1_250), (6_200, 7_500),
])
def test_nice_scale(raw, expected):
    assert composer.nice_scale(raw) == pytest.approx(expected)


def test_scale_bar_segment():
    # 1:100 000 → 1 mm = 100 m : 40 mm représentent 4 km → 2 × 2 km.
    assert composer.scale_bar_segment(100_000, 40) == (2.0, "km", 2)
    assert composer.scale_bar_segment(5_000, 40) == (100.0, "m", 2)
    # 39 mm à 1:2 500 000 = 97,5 km : 3 × 25 km (75 km) plutôt que 2 × 25 km (50 km).
    assert composer.scale_bar_segment(2_500_000, 39) == (25.0, "km", 3)


def test_page_size_and_image_size():
    assert LayoutSettings(paper="A4", orientation="landscape").page_size() == (297, 210)
    assert LayoutSettings(paper="A3", orientation="portrait").page_size() == (297, 420)
    assert composer.image_size_px(LayoutSettings(), 300) == (3507, 2480)
    assert composer.format_scale(100_000) == "1:100\u202f000"


def test_settings_roundtrip():
    settings = LayoutSettings(name="Carte", title="Titre", extent=(1, 2, 3, 4), scale=25_000)
    again = LayoutSettings.from_dict(settings.to_dict())
    assert again == settings
    # Une clé inconnue (version future) est ignorée.
    assert LayoutSettings.from_dict({"name": "x", "nouveau": 1}).name == "x"


# ----------------------------------------------------------------------
# Construction
# ----------------------------------------------------------------------
def test_build_full_landscape_layout(project):
    settings = LayoutSettings(name="Parcelles", title="Parcelles d'Abomey", subtitle="2026",
                              author="Service foncier", source="Cadastre")
    layout = composer.build_layout(project, settings, today=TODAY)
    assert item_ids(layout) == {"titre", "sous_titre", "carte", "legende", "nord", "echelle",
                                "cartouche"}
    page = layout.pageCollection().page(0).pageSize()
    assert (page.width(), page.height()) == (297, 210)

    # Tous les éléments tiennent dans la page, dans les marges.
    for item_id in item_ids(layout):
        x, y, w, h = rect_mm(layout.itemById(item_id))
        assert x >= 9.9 and y >= 9.9, item_id
        assert x + w <= 297 - 9.9 and y + h <= 210 - 9.9, item_id

    # Carte à gauche, légende dans la colonne de droite.
    map_x, _, map_w, _ = rect_mm(layout.itemById("carte"))
    legend_x = rect_mm(layout.itemById("legende"))[0]
    assert legend_x > map_x + map_w


def test_map_uses_project_crs_and_nice_scale(project):
    layout = composer.build_layout(project, LayoutSettings())
    map_item = composer.layout_map(layout)
    assert map_item.crs().authid() == "EPSG:32631"
    assert composer.nice_scale(map_item.scale()) == pytest.approx(map_item.scale())
    # Toutes les parcelles sont visibles.
    parcels = project.mapLayersByName("parcelles")[0]
    assert map_item.extent().contains(parcels.extent())


def test_fixed_scale_and_extent(project):
    extent = (435_000, 704_000, 436_000, 705_000)
    settings = LayoutSettings(extent=extent, scale=25_000, crs_authid="EPSG:32631")
    layout = composer.build_layout(project, settings)
    map_item = composer.layout_map(layout)
    assert map_item.scale() == pytest.approx(25_000)
    assert map_item.extent().center().x() == pytest.approx(435_500)
    assert map_item.extent().center().y() == pytest.approx(704_500)


def test_portrait_puts_legend_below_map(project):
    layout = composer.build_layout(project, LayoutSettings(orientation="portrait"))
    _, map_y, _, map_h = rect_mm(layout.itemById("carte"))
    assert rect_mm(layout.itemById("legende"))[1] > map_y + map_h
    page = layout.pageCollection().page(0).pageSize()
    assert (page.width(), page.height()) == (210, 297)


def test_elements_can_be_hidden(project):
    settings = LayoutSettings(show_legend=False, show_scale_bar=False,
                              show_north_arrow=False, show_info=False)
    layout = composer.build_layout(project, settings)
    assert item_ids(layout) == {"carte"}
    # Sans colonne latérale, la carte occupe toute la largeur utile.
    assert rect_mm(layout.itemById("carte"))[2] == pytest.approx(297 - 20)


def test_legend_lists_only_visible_layers_without_basemap(project):
    hidden = factory.memory_points(crs_authid="EPSG:32631", name="cachée")
    add_layer(project, hidden)
    project.layerTreeRoot().findLayer(hidden.id()).setItemVisibilityChecked(False)
    add_layer(project, xyz_layer(OPENSTREETMAP).layer, basemap=True)

    layout = composer.build_layout(project, LayoutSettings())
    legend = layout.itemById("legende")
    assert isinstance(legend, QgsLayoutItemLegend)
    names = [node.name() for node in legend.model().rootGroup().findLayers()]
    assert names == ["parcelles"]


def test_info_block(project):
    add_layer(project, xyz_layer(OPENSTREETMAP).layer, basemap=True)
    settings = LayoutSettings(author="A. Dossou", source="IGN Bénin", scale=50_000)
    layout = composer.build_layout(project, settings, today=TODAY)
    text = layout.itemById("cartouche").text()
    assert "Auteur : A. Dossou" in text
    assert "Source : IGN Bénin" in text
    assert "contributeurs OpenStreetMap" in text
    assert "SCR : EPSG:32631 — WGS 84 / UTM zone 31N" in text
    assert "Échelle : 1:50\u202f000" in text
    assert "Date : 01/08/2026" in text

    no_date = composer.build_layout(project, LayoutSettings(show_date=False))
    assert "Date" not in no_date.itemById("cartouche").text()


def test_attribution_kept_without_info_block(project):
    add_layer(project, xyz_layer(OPENSTREETMAP).layer, basemap=True)
    layout = composer.build_layout(project, LayoutSettings(show_info=False))
    assert "contributeurs OpenStreetMap" in layout.itemById("credit").text()


def test_north_arrow_and_scale_bar(project):
    layout = composer.build_layout(project, LayoutSettings(scale=100_000))
    arrow = layout.itemById("nord")
    assert isinstance(arrow, QgsLayoutItemPicture)
    assert arrow.picturePath() == composer.NORTH_ARROW_SVG
    assert arrow.linkedMap() is composer.layout_map(layout)

    bar = layout.itemById("echelle")
    assert isinstance(bar, QgsLayoutItemScaleBar)
    assert bar.unitLabel() == "km"
    assert bar.numberOfSegments() in (2, 3, 4)
    # La barre tient dans la colonne latérale.
    x, _, width, _ = rect_mm(bar)
    assert x + width <= 297 - 9.9


def test_warnings(qgis_app):
    project = QgsProject()
    configure_project(project)
    assert composer.layout_warnings(project, LayoutSettings()) == [
        "La carte ne contient aucune couche visible."]
    add_layer(project, factory.memory_points())
    geographic = LayoutSettings(crs_authid="EPSG:4326")
    warnings = composer.layout_warnings(project, geographic)
    assert len(warnings) == 1 and "degrés" in warnings[0]
    assert composer.layout_warnings(project, LayoutSettings(crs_authid="EPSG:4326",
                                                            show_scale_bar=False)) == []
    big = LayoutSettings(paper="A3")
    assert any("très grande" in w for w in composer.layout_warnings(project, big, dpi=600))
    sip.delete(project)


def test_geographic_map(qgis_app):
    project = QgsProject()
    configure_project(project)
    add_layer(project, factory.memory_points())  # villes du Bénin en EPSG:4326
    layout = composer.build_layout(project, LayoutSettings(crs_authid="EPSG:4326"))
    map_item = composer.layout_map(layout)
    assert map_item.crs().authid() == "EPSG:4326"
    assert map_item.extent().intersects(QgsRectangle(0.77, 6.14, 3.85, 12.42))
    sip.delete(project)


# ----------------------------------------------------------------------
# Enregistrement dans le projet
# ----------------------------------------------------------------------
def test_save_and_reload_with_project(project, tmp_path):
    path = str(tmp_path / "carte.qgz")
    assert composer.unique_layout_name(project) == "Mise en page 1"
    settings = LayoutSettings(name="Mise en page 1", title="Parcelles", scale=10_000)
    composer.save_layout(project, settings)
    assert composer.unique_layout_name(project) == "Mise en page 2"
    # Enregistrer à nouveau sous le même nom remplace l'ancienne version.
    settings.title = "Parcelles (v2)"
    composer.save_layout(project, settings)
    assert composer.saved_layout_names(project) == ["Mise en page 1"]
    assert project.write(path)

    reopened = QgsProject()
    assert reopened.read(path)
    assert composer.saved_layout_names(reopened) == ["Mise en page 1"]
    loaded = composer.load_layout_settings(reopened, "Mise en page 1")
    assert loaded.title == "Parcelles (v2)" and loaded.scale == 10_000
    assert composer.load_layout_settings(reopened, "inconnue") is None
    sip.delete(reopened)


def test_save_requires_name(project):
    with pytest.raises(ValueError):
        composer.save_layout(project, LayoutSettings(name="  "))


# ----------------------------------------------------------------------
# Export
# ----------------------------------------------------------------------
def test_export_pdf(project, tmp_path):
    layout = composer.build_layout(project, LayoutSettings(title="Test"))
    path = composer.export_pdf(layout, str(tmp_path / "carte"))
    assert path.endswith("carte.pdf")
    with open(path, "rb") as handle:
        assert handle.read(5) == b"%PDF-"


def test_export_png_size(project, tmp_path):
    settings = LayoutSettings(orientation="portrait")
    layout = composer.build_layout(project, settings)
    path = composer.export_png(layout, str(tmp_path / "carte.png"), dpi=150)
    image = QImage(path)
    assert (image.width(), image.height()) == composer.image_size_px(settings, 150) == (1240, 1753)
    # La carte n'est pas blanche : les parcelles ont été dessinées.
    colors = {image.pixel(x, y) for x in range(0, image.width(), 20)
              for y in range(0, image.height(), 20)}
    assert len(colors) > 3


def test_export_to_missing_folder(project, tmp_path):
    layout = composer.build_layout(project, LayoutSettings())
    blocker = tmp_path / "fichier.txt"
    blocker.write_text("ceci n'est pas un dossier")
    with pytest.raises(composer.LayoutExportError, match="Impossible d'écrire"):
        composer.export_pdf(layout, str(blocker / "carte.pdf"))


# ----------------------------------------------------------------------
# Carroyage (module 14b)
# ----------------------------------------------------------------------
def test_grid_is_optional_and_round(project):
    layout = composer.build_layout(project, LayoutSettings())
    assert composer.layout_map(layout).grids().size() == 0
    layout = composer.build_layout(project, LayoutSettings(show_grid=True))
    map_item = composer.layout_map(layout)
    grid = map_item.grids().grid(0)
    interval = grid.intervalX()
    assert interval == composer.nice_length(interval) and interval == grid.intervalY()
    lines = map_item.extent().width() / interval
    assert 3 <= lines <= 8
    assert grid.annotationFormat() == grid.AnnotationFormat.Decimal
    assert LayoutSettings.from_dict(LayoutSettings(show_grid=True).to_dict()).show_grid


def test_grid_in_degrees_for_geographic_map(qgis_app):
    project = QgsProject()
    configure_project(project)
    add_layer(project, factory.memory_points())
    layout = composer.build_layout(project, LayoutSettings(crs_authid="EPSG:4326",
                                                          show_grid=True))
    grid = composer.layout_map(layout).grids().grid(0)
    assert grid.annotationFormat() == grid.AnnotationFormat.DegreeMinute
    assert grid.intervalX() < 5                       # en degrés, pas en mètres
    sip.delete(project)


def test_grid_is_drawn(project, tmp_path):
    """Le carroyage ajoute des lignes et des coordonnées sur la carte exportée."""
    def render(settings, name):
        layout = composer.build_layout(project, settings)
        return QImage(composer.export_png(layout, str(tmp_path / name), dpi=72))

    plain = LayoutSettings(show_legend=False, show_info=False, show_scale_bar=False,
                           show_north_arrow=False)
    without = render(plain, "sans.png")
    with_grid = render(LayoutSettings(**{**plain.to_dict(), "show_grid": True,
                                         "extent": None}), "avec.png")
    changed = sum(1 for x in range(without.width()) for y in range(without.height())
                  if without.pixel(x, y) != with_grid.pixel(x, y))
    assert changed > 500


# ----------------------------------------------------------------------
# Atlas (module 18a)
# ----------------------------------------------------------------------
def communes_project(qgis_app):
    from cafoui.core.benin import load_boundaries

    project = QgsProject()
    configure_project(project)
    communes = load_boundaries("communes")
    project.addMapLayer(communes)
    communes.selectByExpression("\"nom\" IN ('Parakou', 'Cotonou', 'Djougou')")
    return project, communes


def test_atlas_one_page_per_selected_feature(qgis_app, tmp_path):
    project, communes = communes_project(qgis_app)
    settings = LayoutSettings(name="atlas", title="Communes", atlas_layer=communes.id(),
                              atlas_field="nom", atlas_only_selected=True)
    assert composer.atlas_feature_count(project, settings) == 3
    layout = composer.build_layout(project, settings, TODAY)
    assert composer.is_atlas(layout)
    atlas = layout.atlas()
    assert atlas.count() == 3
    # Première page : Cotonou (ordre alphabétique), échelle arrondie, nom en sous-titre.
    assert layout.itemById("sous_titre").currentText() == "Cotonou"
    map_item = composer.layout_map(layout)
    assert map_item.scale() == composer.nice_scale(map_item.scale())
    assert composer.format_scale(map_item.scale()) in layout.itemById("cartouche").text()
    cotonou_scale = map_item.scale()
    atlas.next()
    assert layout.itemById("sous_titre").currentText() == "Djougou"
    assert map_item.scale() > cotonou_scale             # Djougou est bien plus grande
    assert composer.format_scale(map_item.scale()) in layout.itemById("cartouche").text()

    pdf = composer.export_pdf(layout, str(tmp_path / "atlas"))
    with open(pdf, "rb") as handle:
        assert len(re.findall(rb"/Type\s*/Page[^s]", handle.read())) == 3
    pngs = composer.export_png(layout, str(tmp_path / "communes.png"), 50)
    assert os.path.basename(pngs) == "communes_001.png"
    assert sorted(os.listdir(tmp_path)) == ["atlas.pdf", "communes_001.png",
                                             "communes_002.png", "communes_003.png"]
    project.clear()
    sip.delete(project)


def test_atlas_settings_and_warnings(qgis_app):
    project, communes = communes_project(qgis_app)
    settings = LayoutSettings(name="a", atlas_layer=communes.id(), atlas_field="nom")
    assert composer.atlas_feature_count(project, settings) == 77
    assert LayoutSettings.from_dict(settings.to_dict()) == settings
    communes.removeSelection()
    settings.atlas_only_selected = True
    assert any("aucune page" in w for w in composer.layout_warnings(project, settings))
    settings.atlas_layer = "absente"
    assert not composer.is_atlas(composer.build_layout(project, settings))
    assert any("plus dans le projet" in w for w in composer.layout_warnings(project, settings))
    project.clear()
    sip.delete(project)
