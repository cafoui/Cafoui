"""Mise en page guidée : construction automatique d'une page de carte et export.

On décrit la carte voulue avec un objet ``LayoutSettings`` (titre, format,
éléments à afficher…), puis ``build_layout`` fabrique une mise en page QGIS
(``QgsPrintLayout``) en plaçant chaque élément automatiquement :

- en haut : le titre et le sous-titre ;
- au centre : la carte (cadre, emprise, échelle arrondie) ;
- sur le côté (paysage) ou en bas (portrait) : légende, flèche du nord,
  barre d'échelle et cartouche (auteur, source, SCR, date).

Atlas : avec ``atlas_layer``, la même page est répétée pour chaque entité
d'une couche (une commune par page, par exemple). C'est l'« atlas » de QGIS
(``QgsLayoutAtlas``) : la carte suit l'entité et le sous-titre donne son nom.

Ce module ne dépend d'aucune fenêtre : il est testable sans affichage.
Le placement automatique est propre à Cafoui ; les objets utilisés
(``QgsLayoutItemMap``, ``QgsLayoutItemLegend``…) sont ceux de l'API de QGIS.
"""

import datetime
import json
import math
import os
from dataclasses import asdict, dataclass, fields

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsExpression,
    QgsLayoutExporter,
    QgsLayoutItemLabel,
    QgsLayoutItemLegend,
    QgsLayoutItemMap,
    QgsLayoutItemMapGrid,
    QgsLayoutItemPicture,
    QgsLayoutItemScaleBar,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsPrintLayout,
    QgsProject,
    QgsRectangle,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QFont

from cafoui.core.formatting import format_number
from cafoui.core.i18n import tr
from cafoui.core.layers import is_basemap, layer_extent_in_crs
from cafoui.core.project import benin_extent
from cafoui.core.web_services import ATTRIBUTION_PROPERTY
from cafoui.resources import resource_path

# Formats de papier en millimètres (largeur, hauteur en portrait).
PAPER_SIZES = {"A4": (210.0, 297.0), "A3": (297.0, 420.0)}
ORIENTATIONS = ("landscape", "portrait")
DPI_CHOICES = (150, 300, 600)
# Au-delà, une image PNG devient lourde pour un PC modeste (≈ 4 octets par pixel).
LARGE_IMAGE_PIXELS = 60_000_000
# Au-delà, l'atlas est refusé : un PDF de plusieurs centaines de pages est lent
# à produire sur un PC modeste (filtrez avec la sélection).
MAX_ATLAS_PAGES = 300
ATLAS_MARGIN = 0.10     # marge autour de l'entité, en fraction de sa taille

# Les réglages sont conservés dans la mise en page enregistrée dans le projet.
SETTINGS_PROPERTY = "cafoui/layout_settings"
NORTH_ARROW_SVG = resource_path("icons", "north_arrow.svg")

# Géométrie de la page (en mm).
MARGIN = 10.0
GAP = 5.0
TITLE_HEIGHT = 12.0
SUBTITLE_HEIGHT = 7.0
SIDE_WIDTH = 65.0        # colonne latérale (paysage)
BAND_HEIGHT = 58.0       # bandeau du bas (portrait)
NORTH_SIZE = (14.0, 22.0)
TOOLS_ROW_HEIGHT = 24.0  # rangée « flèche du nord + barre d'échelle »
INFO_HEIGHT = 30.0

# Échelles « propres » : 1, 1,25, 1,5, 2, 2,5, 3, 4, 5, 7,5 × 10^n.
_NICE_SCALE_STEPS = (1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 7.5, 10.0)
_NICE_LENGTH_STEPS = (1.0, 2.0, 2.5, 5.0, 10.0)

# Les noms de certaines énumérations ont changé entre QGIS 3.34 et 3.40.
_SVG_FORMAT = (Qgis.PictureFormat.SVG if hasattr(Qgis, "PictureFormat")
               else QgsLayoutItemPicture.FormatSVG)


class LayoutExportError(Exception):
    """Erreur d'export, avec un message en français destiné à l'utilisateur."""


@dataclass
class LayoutSettings:
    """Description d'une mise en page guidée."""

    name: str = ""
    title: str = ""
    subtitle: str = ""
    paper: str = "A4"
    orientation: str = "landscape"
    # Emprise (xmin, ymin, xmax, ymax) dans ``crs_authid`` ; ``None`` : toutes les couches.
    extent: tuple = None
    crs_authid: str = ""
    scale: float = 0.0  # 0 : échelle automatique (arrondie)
    show_legend: bool = True
    show_scale_bar: bool = True
    show_north_arrow: bool = True
    show_info: bool = True
    author: str = ""
    source: str = ""
    show_date: bool = True
    show_grid: bool = False   # carroyage : lignes et coordonnées sur la carte
    # Atlas : identifiant de la couche (une page par entité), champ du nom des pages,
    # et limitation aux entités sélectionnées.
    atlas_layer: str = ""
    atlas_field: str = ""
    atlas_only_selected: bool = False

    def to_dict(self) -> dict:
        data = asdict(self)
        data["extent"] = list(self.extent) if self.extent else None
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "LayoutSettings":
        known = {f.name for f in fields(cls)}
        values = {key: value for key, value in data.items() if key in known}
        if values.get("extent"):
            values["extent"] = tuple(float(v) for v in values["extent"])
        return cls(**values)

    def page_size(self) -> tuple:
        """(largeur, hauteur) de la page en mm, selon le format et l'orientation."""
        width, height = PAPER_SIZES.get(self.paper, PAPER_SIZES["A4"])
        if self.orientation == "landscape":
            width, height = height, width
        return width, height


# ----------------------------------------------------------------------
# Petits calculs (sans QGIS)
# ----------------------------------------------------------------------
def nice_scale(scale: float) -> float:
    """Arrondit une échelle à la valeur « propre » immédiatement supérieure.

    Ex. 79 730 → 100 000 ; 23 400 → 25 000. On arrondit vers le haut pour
    que toute l'emprise demandée reste visible.
    """
    if scale <= 0:
        return scale
    power = 10 ** math.floor(math.log10(scale))
    for step in _NICE_SCALE_STEPS:
        if step * power >= scale * (1 - 1e-9):
            return step * power
    return 10 * power


def nice_length(max_length: float) -> float:
    """Plus grande longueur « propre » (1, 2, 2,5 ou 5 × 10^n) ne dépassant pas ``max_length``."""
    if max_length <= 0:
        return 0.0
    power = 10 ** math.floor(math.log10(max_length))
    best = power
    for step in _NICE_LENGTH_STEPS:
        if step * power <= max_length * (1 + 1e-9):
            best = step * power
    return best


def scale_bar_segment(scale: float, max_width_mm: float) -> tuple:
    """Choisit la longueur et le nombre de segments de la barre d'échelle.

    Retourne ``(longueur d'un segment, unité « m » ou « km », nombre de segments)``.
    On essaie 2, 3 et 4 segments de longueur « propre » et on garde la barre
    la plus longue qui tient dans ``max_width_mm`` (à égalité, la plus simple).
    À l'échelle 1:N, 1 mm sur le papier représente N / 1000 mètres.
    """
    max_metres = max_width_mm * scale / 1000.0
    best = (0.0, 2)
    for segments in (2, 3, 4):
        length = nice_length(max_metres / segments)
        if length * segments > best[0] * best[1] * 1.15:
            best = (length, segments)
    length, segments = best
    if length >= 1000:
        return length / 1000.0, "km", segments
    return length, "m", segments


def format_scale(scale: float) -> str:
    """« 1:100 000 »."""
    return "1:" + format_number(scale, 0)


def image_size_px(settings: LayoutSettings, dpi: int) -> tuple:
    """Taille en pixels de l'image PNG exportée (largeur, hauteur).

    QGIS tronque à l'entier inférieur : on fait de même pour annoncer la taille exacte.
    """
    width, height = settings.page_size()
    return int(width / 25.4 * dpi), int(height / 25.4 * dpi)


def unique_layout_name(project: QgsProject) -> str:
    """Premier nom libre parmi « Mise en page 1 », « Mise en page 2 »…"""
    taken = {layout.name() for layout in project.layoutManager().layouts()}
    number = 1
    while tr("Mise en page {0}").format(number) in taken:
        number += 1
    return tr("Mise en page {0}").format(number)


# ----------------------------------------------------------------------
# Lecture du projet
# ----------------------------------------------------------------------
def legend_layers(project: QgsProject) -> list:
    """Couches à montrer dans la légende : visibles, hors fonds de carte, dans l'ordre du panneau."""
    layers = []
    for node in project.layerTreeRoot().findLayers():
        layer = node.layer()
        if layer is not None and node.isVisible() and not is_basemap(layer):
            layers.append(layer)
    return layers


def attributions(project: QgsProject) -> list:
    """Crédits obligatoires des fonds de carte visibles (ex. « © contributeurs OpenStreetMap »)."""
    credits = []
    for node in project.layerTreeRoot().findLayers():
        layer = node.layer()
        if layer is None or not node.isVisible():
            continue
        credit = tr(layer.customProperty(ATTRIBUTION_PROPERTY, ""))
        if credit and credit not in credits:
            credits.append(credit)
    return credits


def map_crs(project: QgsProject, settings: LayoutSettings) -> QgsCoordinateReferenceSystem:
    if settings.crs_authid:
        crs = QgsCoordinateReferenceSystem(settings.crs_authid)
        if crs.isValid():
            return crs
    return project.crs()


def default_extent(project: QgsProject, crs: QgsCoordinateReferenceSystem) -> QgsRectangle:
    """Emprise réunie des couches de la légende, sinon le Bénin."""
    extent = None
    for layer in legend_layers(project):
        layer_extent = layer_extent_in_crs(layer, crs, project)
        if layer_extent is None:
            continue
        if extent is None:
            extent = QgsRectangle(layer_extent)
        else:
            extent.combineExtentWith(layer_extent)
    if extent is None:
        return benin_extent(crs)
    if extent.width() == 0 or extent.height() == 0:  # un seul point
        extent.grow(1000 if not crs.isGeographic() else 0.01)
    else:
        extent.scale(1.05)  # petite marge autour des données
    return extent


def atlas_layer(project: QgsProject, settings: LayoutSettings):
    """Couche de l'atlas (``None`` si pas d'atlas, ou couche absente du projet)."""
    if not settings.atlas_layer:
        return None
    layer = project.mapLayer(settings.atlas_layer)
    if isinstance(layer, QgsVectorLayer) and layer.isValid() and layer.isSpatial():
        return layer
    return None


def atlas_feature_count(project: QgsProject, settings: LayoutSettings) -> int:
    """Nombre de pages de l'atlas (0 sans atlas)."""
    layer = atlas_layer(project, settings)
    if layer is None:
        return 0
    if settings.atlas_only_selected:
        return layer.selectedFeatureCount()
    return layer.featureCount()


def layout_warnings(project: QgsProject, settings: LayoutSettings, dpi: int = None) -> list:
    """Avertissements à montrer avant l'export (aucun ne bloque l'export)."""
    warnings = []
    if settings.atlas_layer:
        pages = atlas_feature_count(project, settings)
        if atlas_layer(project, settings) is None:
            warnings.append(tr("La couche de l'atlas n'est plus dans le projet."))
        elif pages == 0:
            warnings.append(tr("L'atlas n'a aucune page : aucune entité (sélectionnée)."))
        elif pages > MAX_ATLAS_PAGES:
            warnings.append(tr("L'atlas aurait {0} pages (maximum {1}) : sélectionnez "
                               "moins d'entités.").format(pages, MAX_ATLAS_PAGES))
    if not legend_layers(project):
        warnings.append(tr("La carte ne contient aucune couche visible."))
    if settings.show_scale_bar and map_crs(project, settings).isGeographic():
        warnings.append(tr(
            "La carte est en degrés ({0}) : la barre d'échelle n'est exacte qu'au "
            "centre de la carte. Pour une carte mesurable, utilisez EPSG:32631."
        ).format(map_crs(project, settings).authid()))
    if dpi is not None:
        width, height = image_size_px(settings, dpi)
        if width * height > LARGE_IMAGE_PIXELS:
            warnings.append(tr(
                "Image très grande ({0} × {1} pixels) : l'export PNG peut être lent "
                "ou manquer de mémoire. Choisissez une résolution plus faible."
            ).format(width, height))
    return warnings


# ----------------------------------------------------------------------
# Construction de la mise en page
# ----------------------------------------------------------------------
def _text_format(size: float, bold: bool = False, color: str = "#1f2a24") -> QgsTextFormat:
    font = QFont()
    font.setBold(bold)
    text_format = QgsTextFormat()
    text_format.setFont(font)
    text_format.setSize(size)
    text_format.setColor(QColor(color))
    return text_format


def _place(item, x: float, y: float, width: float, height: float) -> None:
    """Place un élément (positions et tailles en mm)."""
    item.attemptMove(QgsLayoutPoint(x, y))
    item.attemptResize(QgsLayoutSize(width, height))


def _add_label(layout, text: str, rect: tuple, size: float, bold: bool = False,
               align=Qt.AlignmentFlag.AlignLeft, item_id: str = "") -> QgsLayoutItemLabel:
    label = QgsLayoutItemLabel(layout)
    label.setText(text)
    label.setTextFormat(_text_format(size, bold))
    label.setHAlign(align)
    label.setVAlign(Qt.AlignmentFlag.AlignTop)
    label.setId(item_id)
    layout.addLayoutItem(label)
    _place(label, *rect)
    return label


def _compute_areas(settings: LayoutSettings) -> dict:
    """Calcule le rectangle (x, y, largeur, hauteur) de chaque zone de la page."""
    width, height = settings.page_size()
    areas = {}
    y = MARGIN
    if settings.title:
        areas["title"] = (MARGIN, y, width - 2 * MARGIN, TITLE_HEIGHT)
        y += TITLE_HEIGHT
    if settings.subtitle:
        areas["subtitle"] = (MARGIN, y, width - 2 * MARGIN, SUBTITLE_HEIGHT)
        y += SUBTITLE_HEIGHT
    if settings.title or settings.subtitle:
        y += 3
    body_height = height - MARGIN - y

    has_tools = settings.show_scale_bar or settings.show_north_arrow
    has_side = settings.show_legend or has_tools or settings.show_info
    if not has_side:
        areas["map"] = (MARGIN, y, width - 2 * MARGIN, body_height)
        return areas

    if settings.orientation == "landscape":
        # Colonne de droite : légende en haut, outils puis cartouche en bas.
        side_x = width - MARGIN - SIDE_WIDTH
        areas["map"] = (MARGIN, y, side_x - GAP - MARGIN, body_height)
        bottom = height - MARGIN
        if settings.show_info:
            areas["info"] = (side_x, bottom - INFO_HEIGHT, SIDE_WIDTH, INFO_HEIGHT)
            bottom -= INFO_HEIGHT + GAP
        if has_tools:
            areas["tools"] = (side_x, bottom - TOOLS_ROW_HEIGHT, SIDE_WIDTH, TOOLS_ROW_HEIGHT)
            bottom -= TOOLS_ROW_HEIGHT + GAP
        if settings.show_legend:
            areas["legend"] = (side_x, y, SIDE_WIDTH, max(bottom - y, 20))
    else:
        # Bandeau du bas : légende à gauche, outils et cartouche à droite.
        band_y = height - MARGIN - BAND_HEIGHT
        areas["map"] = (MARGIN, y, width - 2 * MARGIN, band_y - GAP - y)
        inner = width - 2 * MARGIN
        right_x = MARGIN
        if settings.show_legend:
            legend_width = inner * 0.55 if (has_tools or settings.show_info) else inner
            areas["legend"] = (MARGIN, band_y, legend_width, BAND_HEIGHT)
            right_x = MARGIN + legend_width + GAP
        right_width = width - MARGIN - right_x
        top = band_y
        if has_tools:
            areas["tools"] = (right_x, top, right_width, TOOLS_ROW_HEIGHT)
            top += TOOLS_ROW_HEIGHT + 2
        if settings.show_info:
            areas["info"] = (right_x, top, right_width, height - MARGIN - top)
    return areas


def _add_map(layout, project, settings, rect) -> QgsLayoutItemMap:
    map_item = QgsLayoutItemMap(layout)
    map_item.setId("carte")
    map_item.setFrameEnabled(True)
    layout.addLayoutItem(map_item)
    # La taille d'abord : l'échelle dépend de la taille du cadre.
    _place(map_item, *rect)
    crs = map_crs(project, settings)
    map_item.setCrs(crs)
    if settings.extent:
        extent = QgsRectangle(*settings.extent)
    else:
        extent = default_extent(project, crs)
    map_item.zoomToExtent(extent)
    if settings.scale and settings.scale > 0:
        map_item.setScale(settings.scale)
    else:
        map_item.setScale(nice_scale(map_item.scale()))
    return map_item


def grid_interval(map_item) -> float:
    """Pas du carroyage : une valeur « propre » donnant 3 à 6 lignes sur la largeur."""
    return nice_length(map_item.extent().width() / 4)


def _add_grid(map_item) -> QgsLayoutItemMapGrid:
    """Carroyage : lignes fines et coordonnées écrites à l'intérieur du cadre.

    Coordonnées en mètres (ex. UTM 31N) ou en degrés et minutes (EPSG:4326),
    seulement à gauche et en bas : elles ne chevauchent rien hors du cadre.
    """
    grid = QgsLayoutItemMapGrid(tr("Carroyage"), map_item)
    interval = grid_interval(map_item)
    grid.setIntervalX(interval)
    grid.setIntervalY(interval)
    grid.setStyle(QgsLayoutItemMapGrid.GridStyle.Solid)
    grid.setGridLineColor(QColor(90, 90, 90, 140))
    grid.setGridLineWidth(0.15)
    grid.setAnnotationEnabled(True)
    geographic = map_item.crs().isGeographic()
    grid.setAnnotationFormat(QgsLayoutItemMapGrid.AnnotationFormat.DegreeMinute if geographic
                             else QgsLayoutItemMapGrid.AnnotationFormat.Decimal)
    grid.setAnnotationPrecision(0)
    text_format = _text_format(6)
    buffer = QgsTextBufferSettings()
    buffer.setEnabled(True)
    buffer.setSize(0.6)
    buffer.setColor(QColor("white"))
    text_format.setBuffer(buffer)
    grid.setAnnotationTextFormat(text_format)
    sides = QgsLayoutItemMapGrid.BorderSide
    for side in (sides.Left, sides.Right, sides.Top, sides.Bottom):
        grid.setAnnotationPosition(QgsLayoutItemMapGrid.AnnotationPosition.InsideMapFrame, side)
        vertical = side in (sides.Left, sides.Right)
        grid.setAnnotationDirection(QgsLayoutItemMapGrid.AnnotationDirection.Vertical if vertical
                                    else QgsLayoutItemMapGrid.AnnotationDirection.Horizontal,
                                    side)
    for side in (sides.Right, sides.Top):
        grid.setAnnotationDisplay(QgsLayoutItemMapGrid.DisplayMode.HideAll, side)
    map_item.grids().addGrid(grid)
    return grid


def _add_legend(layout, project, map_item, rect) -> QgsLayoutItemLegend:
    layers = legend_layers(project)
    if not layers:
        return None
    legend = QgsLayoutItemLegend(layout)
    legend.setId("legende")
    legend.setTitle(tr("Légende"))
    legend.setLinkedMap(map_item)
    # On choisit nous-mêmes les couches : visibles et sans fond de carte.
    if hasattr(legend, "setSyncMode"):  # QGIS 4.0+
        legend.setSyncMode(Qgis.LegendSyncMode.Manual)
    else:
        legend.setAutoUpdateModel(False)
    root = legend.model().rootGroup()
    root.removeAllChildren()
    for layer in layers:
        root.addLayer(layer)
    # En portrait, le bandeau est large mais bas : deux colonnes si beaucoup de couches.
    if rect[2] > 90 and len(layers) > 4:
        legend.setColumnCount(2)
    legend.setResizeToContents(True)
    layout.addLayoutItem(legend)
    _place(legend, *rect)
    legend.adjustBoxSize()
    return legend


def _add_tools(layout, settings, map_item, rect) -> dict:
    """Flèche du nord (à gauche) et barre d'échelle (à droite) dans une rangée."""
    items = {}
    x, y, width, height = rect
    if settings.show_north_arrow:
        arrow = QgsLayoutItemPicture(layout)
        arrow.setId("nord")
        arrow.setPicturePath(NORTH_ARROW_SVG, _SVG_FORMAT)
        arrow.setLinkedMap(map_item)  # la flèche suit une éventuelle rotation de la carte
        arrow.setNorthMode(QgsLayoutItemPicture.GridNorth)
        layout.addLayoutItem(arrow)
        _place(arrow, x, y + (height - NORTH_SIZE[1]) / 2, *NORTH_SIZE)
        items["north_arrow"] = arrow
        x += NORTH_SIZE[0] + GAP
        width -= NORTH_SIZE[0] + GAP
    if settings.show_scale_bar:
        bar = QgsLayoutItemScaleBar(layout)
        bar.setId("echelle")
        bar.setStyle("Single Box")
        bar.setLinkedMap(map_item)
        bar.setNumberOfSegmentsLeft(0)
        bar.setHeight(3)
        bar.setTextFormat(_text_format(8))
        _size_scale_bar(bar, map_item.scale(), width * 0.85)
        layout.addLayoutItem(bar)
        _place(bar, x, y + height / 2 - 6, width, 12)
        bar.update()
        items["scale_bar"] = bar
        items["scale_bar_width"] = width * 0.85
    return items


def _size_scale_bar(bar, scale: float, max_width_mm: float) -> None:
    """Segments « propres » de la barre d'échelle pour l'échelle ``scale``."""
    length, unit, segments = scale_bar_segment(scale, max_width_mm)
    if unit == "km":
        bar.setUnits(Qgis.DistanceUnit.Kilometers)
    else:
        bar.setUnits(Qgis.DistanceUnit.Meters)
    bar.setUnitLabel(unit)
    bar.setUnitsPerSegment(length)
    bar.setNumberOfSegments(segments)


def _info_lines(project, settings, map_item, today) -> list:
    lines = []
    if settings.author:
        lines.append(tr("Auteur : {0}").format(settings.author))
    if settings.source:
        lines.append(tr("Source : {0}").format(settings.source))
    credits = attributions(project)
    if credits:
        lines.append(tr("Fond de carte : {0}").format(" ; ".join(credits)))
    crs = map_item.crs()
    lines.append(tr("SCR : {0} — {1}").format(crs.authid(), crs.description()))
    lines.append(tr("Échelle : {0}").format(format_scale(map_item.scale())))
    if settings.show_date:
        lines.append(tr("Date : {0}").format((today or datetime.date.today()).strftime("%d/%m/%Y")))
    lines.append(tr("Carte réalisée avec Cafoui"))
    return lines


def build_layout(project: QgsProject, settings: LayoutSettings,
                 today: datetime.date = None) -> QgsPrintLayout:
    """Construit la mise en page décrite par ``settings``.

    La mise en page n'est pas ajoutée au projet : voir ``save_layout``.
    ``today`` permet de fixer la date (tests).
    """
    original = settings
    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName(settings.name or tr("Mise en page"))
    width, height = settings.page_size()
    layout.pageCollection().page(0).setPageSize(QgsLayoutSize(width, height))

    coverage = atlas_layer(project, settings)
    if coverage is not None and not settings.subtitle and settings.atlas_field:
        # Sous-titre de chaque page : le nom de l'entité, calculé par QGIS.
        settings = LayoutSettings.from_dict(settings.to_dict())
        settings.subtitle = "[% {0} %]".format(QgsExpression.quotedColumnRef(settings.atlas_field))
    areas = _compute_areas(settings)
    if "title" in areas:
        _add_label(layout, settings.title, areas["title"], 20, bold=True,
                   align=Qt.AlignmentFlag.AlignHCenter, item_id="titre")
    if "subtitle" in areas:
        _add_label(layout, settings.subtitle, areas["subtitle"], 12,
                   align=Qt.AlignmentFlag.AlignHCenter, item_id="sous_titre")
    map_item = _add_map(layout, project, settings, areas["map"])
    if settings.show_grid:
        _add_grid(map_item)
    if "legend" in areas:
        _add_legend(layout, project, map_item, areas["legend"])
    tools = _add_tools(layout, settings, map_item, areas["tools"]) if "tools" in areas else {}
    info = None
    if "info" in areas:
        text = "\n".join(_info_lines(project, settings, map_item, today))
        info = _add_label(layout, text, areas["info"], 7, item_id="cartouche")
    else:
        credits = attributions(project)
        if credits:
            # Le crédit du fond de carte est obligatoire, même sans cartouche.
            x, y, w, h = areas["map"]
            label = _add_label(layout, " ; ".join(credits), (x + 1, y + h - 5, w - 2, 4), 6,
                               align=Qt.AlignmentFlag.AlignRight, item_id="credit")
            label.setBackgroundEnabled(True)
            label.setBackgroundColor(QColor(255, 255, 255, 200))
    if coverage is not None:
        def on_page(*_args):
            # Chaque page : échelle arrondie, barre d'échelle et cartouche mis à jour.
            map_item.setScale(nice_scale(map_item.scale()))
            if "scale_bar" in tools:
                _size_scale_bar(tools["scale_bar"], map_item.scale(), tools["scale_bar_width"])
                tools["scale_bar"].update()
            if info is not None:
                info.setText("\n".join(_info_lines(project, settings, map_item, today)))

        _setup_atlas(layout, coverage, map_item, settings, on_page)
    layout.setCustomProperty(SETTINGS_PROPERTY, json.dumps(original.to_dict()))
    return layout


def _setup_atlas(layout, coverage, map_item, settings: LayoutSettings, on_page) -> None:
    """Active l'atlas : une page par entité de ``coverage``, carte centrée sur elle."""
    atlas = layout.atlas()
    atlas.setCoverageLayer(coverage)
    atlas.setEnabled(True)
    atlas.setHideCoverage(False)
    if settings.atlas_field:
        column = QgsExpression.quotedColumnRef(settings.atlas_field)
        atlas.setPageNameExpression(column)
        atlas.setSortFeatures(True)
        atlas.setSortExpression(column)
    if settings.atlas_only_selected:
        ids = ",".join(str(i) for i in sorted(coverage.selectedFeatureIds())) or "-1"
        atlas.setFilterFeatures(True)
        atlas.setFilterExpression(f"$id IN ({ids})")
    # Nom des fichiers PNG : préfixe + numéro de page sur 3 chiffres.
    atlas.setFilenameExpression("@cafoui_prefix || lpad(to_string(@atlas_featurenumber), 3, '0')")
    map_item.setAtlasDriven(True)
    map_item.setAtlasScalingMode(QgsLayoutItemMap.AtlasScalingMode.Auto)
    map_item.setAtlasMargin(ATLAS_MARGIN)
    atlas.featureChanged.connect(on_page)
    layout._cafoui_atlas_hook = on_page     # garde la fonction en vie avec la mise en page
    # Aperçu : la mise en page montre la première page.
    atlas.updateFeatures()
    atlas.beginRender()
    atlas.first()


def is_atlas(layout) -> bool:
    atlas = layout.atlas()
    return atlas.enabled() and atlas.coverageLayer() is not None


def layout_map(layout) -> QgsLayoutItemMap:
    """Le cadre de carte d'une mise en page construite par ``build_layout``."""
    return layout.itemById("carte")


# ----------------------------------------------------------------------
# Enregistrement dans le projet
# ----------------------------------------------------------------------
def save_layout(project: QgsProject, settings: LayoutSettings) -> QgsPrintLayout:
    """Enregistre (ou remplace) la mise en page ``settings.name`` dans le projet.

    Elle est alors écrite dans le fichier du projet (.qgz) à son enregistrement,
    et visible aussi si on ouvre ce projet dans QGIS.
    """
    if not settings.name.strip():
        raise ValueError(tr("Donnez un nom à la mise en page."))
    manager = project.layoutManager()
    existing = manager.layoutByName(settings.name)
    if existing is not None:
        manager.removeLayout(existing)
    layout = build_layout(project, settings)
    manager.addLayout(layout)
    return layout


def saved_layout_names(project: QgsProject) -> list:
    """Noms des mises en page de Cafoui enregistrées dans le projet."""
    return [layout.name() for layout in project.layoutManager().printLayouts()
            if layout.customProperty(SETTINGS_PROPERTY)]


def load_layout_settings(project: QgsProject, name: str) -> LayoutSettings:
    """Réglages d'une mise en page enregistrée (``None`` si introuvable)."""
    layout = project.layoutManager().layoutByName(name)
    if layout is None or not layout.customProperty(SETTINGS_PROPERTY):
        return None
    return LayoutSettings.from_dict(json.loads(layout.customProperty(SETTINGS_PROPERTY)))


# ----------------------------------------------------------------------
# Export
# ----------------------------------------------------------------------
def _with_extension(path: str, extension: str) -> str:
    return path if path.lower().endswith(extension) else path + extension


def _check_result(result, path: str) -> None:
    if result == QgsLayoutExporter.Success:
        return
    if result == QgsLayoutExporter.FileError:
        raise LayoutExportError(tr(
            "Impossible d'écrire le fichier « {0} » : vérifiez le dossier, et que le "
            "fichier n'est pas ouvert dans un autre logiciel."
        ).format(os.path.basename(path)))
    if result == QgsLayoutExporter.MemoryError:
        raise LayoutExportError(tr(
            "Mémoire insuffisante pour cet export : choisissez une résolution plus faible."))
    raise LayoutExportError(tr("L'export a échoué (code {0}).").format(int(result)))


def export_pdf(layout, path: str, dpi: int = 300) -> str:
    """Exporte en PDF (vectoriel, géoréférencé). Retourne le chemin écrit."""
    path = _with_extension(path, ".pdf")
    settings = QgsLayoutExporter.PdfExportSettings()
    settings.dpi = dpi
    settings.rasterizeWholeImage = False
    if is_atlas(layout):
        # Atlas : toutes les pages dans un seul PDF.
        result, _error = QgsLayoutExporter.exportToPdf(layout.atlas(), path, settings)
        _check_result(result, path)
        return path
    _check_result(QgsLayoutExporter(layout).exportToPdf(path, settings), path)
    return path


def export_png(layout, path: str, dpi: int = 300) -> str:
    """Exporte en image PNG à ``dpi`` points par pouce. Retourne le chemin écrit."""
    path = _with_extension(path, ".png")
    settings = QgsLayoutExporter.ImageExportSettings()
    settings.dpi = dpi
    settings.generateWorldFile = False
    # Pas de métadonnées : GDAL ne sait pas les ajouter à un PNG déjà écrit.
    settings.exportMetadata = False
    if is_atlas(layout):
        return export_atlas_png(layout, path, settings)[0]
    _check_result(QgsLayoutExporter(layout).exportToImage(path, settings), path)
    return path


def export_atlas_png(layout, path: str, settings) -> list:
    """Atlas en PNG : un fichier par page, « nom_001.png », « nom_002.png »…

    Retourne la liste des fichiers écrits.
    """
    from qgis.core import QgsExpressionContextUtils

    folder, name = os.path.split(path)
    prefix = os.path.splitext(name)[0] + "_"
    QgsExpressionContextUtils.setLayoutVariable(layout, "cafoui_prefix", prefix)
    atlas = layout.atlas()
    result, _error = QgsLayoutExporter.exportToImage(atlas, path, "png", settings)
    _check_result(result, path)
    count = atlas.count()
    return [os.path.join(folder, f"{prefix}{i:03d}.png") for i in range(1, count + 1)]
