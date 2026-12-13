"""Fiche parcellaire : plan d'une parcelle, tableau des bornes et des côtés (A4 portrait).

La fiche réutilise les briques du module 5 (cadre de carte, flèche du nord,
barre d'échelle, export) et les calculs de ``core.land``.
"""

import datetime

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsLayoutFrame,
    QgsLayoutItemTextTable,
    QgsLayoutMultiFrame,
    QgsLayoutSize,
    QgsLayoutTableColumn,
    QgsPrintLayout,
    QgsProject,
)
from qgis.PyQt.QtCore import Qt

from cafoui.core.formatting import format_number
from cafoui.core.i18n import tr
from cafoui.core.land import LAND_CRS, LandError, format_area_haca, parcel_markers, parcel_report
from cafoui.layout.composer import (
    LayoutSettings,
    _add_label,
    _add_map,
    _add_tools,
    _place,
    _text_format,
    format_scale,
)

PAGE = (210.0, 297.0)
MAP_RECT = (10.0, 32.0, 190.0, 140.0)
TOOLS_RECT = (10.0, 174.0, 190.0, 22.0)
TABLES_Y = 199.0
TABLE_HEIGHT = 62.0
INFO_RECT = (10.0, 264.0, 190.0, 24.0)


def sheet_name(number: str) -> str:
    return tr("Fiche parcelle {0}").format(number)


def _parcel(parcels, number: str):
    for feature in parcels.getFeatures():
        if feature["numero"] == number:
            return feature
    raise LandError(tr("Parcelle introuvable : n° {0}.").format(number))


def _table(layout, headings: list, rows: list, rect: tuple) -> QgsLayoutItemTextTable:
    table = QgsLayoutItemTextTable(layout)
    columns = []
    width = rect[2] / len(headings) - 2.5  # colonnes égales sur toute la largeur
    for heading in headings:
        column = QgsLayoutTableColumn(heading)
        column.setHAlignment(Qt.AlignmentFlag.AlignHCenter)
        column.setWidth(width)
        columns.append(column)
    table.setColumns(columns)
    table.setContents(rows)
    table.setHeaderTextFormat(_text_format(7.5, bold=True))
    table.setContentTextFormat(_text_format(7.5))
    table.setCellMargin(0.8)
    # Beaucoup de bornes : le tableau continue sur une page suivante.
    table.setResizeMode(QgsLayoutMultiFrame.RepeatUntilFinished)
    layout.addMultiFrame(table)
    frame = QgsLayoutFrame(layout, table)
    _place(frame, *rect)
    table.addFrame(frame)
    return table


def _coordinate(value: float) -> str:
    return format_number(value, 2)


def build_parcel_sheet(project: QgsProject, parcels, markers_layer, number: str,
                       today: datetime.date = None) -> QgsPrintLayout:
    """Construit la fiche de la parcelle ``number`` (non ajoutée au projet)."""
    feature = _parcel(parcels, number)
    markers = parcel_markers(markers_layer, number)
    report = parcel_report(markers)

    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName(sheet_name(number))
    layout.pageCollection().page(0).setPageSize(QgsLayoutSize(*PAGE))

    _add_label(layout, tr("Plan parcellaire"), (10, 10, 190, 11), 20, bold=True,
               align=Qt.AlignmentFlag.AlignHCenter, item_id="titre")
    subtitle = tr("Parcelle n° {0}").format(number)
    if feature["proprietaire"]:
        subtitle += tr(" — {0}").format(feature["proprietaire"])
    _add_label(layout, subtitle, (10, 22, 190, 7), 12,
               align=Qt.AlignmentFlag.AlignHCenter, item_id="sous_titre")

    # Carte centrée sur la parcelle, avec une marge pour lire les bornes.
    extent = feature.geometry().boundingBox()
    extent.grow(max(extent.width(), extent.height()) * 0.12 + 3)
    settings = LayoutSettings(name=sheet_name(number), extent=(
        extent.xMinimum(), extent.yMinimum(), extent.xMaximum(), extent.yMaximum()),
        crs_authid=LAND_CRS, orientation="portrait")
    map_item = _add_map(layout, project, settings, MAP_RECT)
    _add_tools(layout, settings, map_item, TOOLS_RECT)

    half = (190.0 - 5.0) / 2
    _table(layout, [tr("Borne"), tr("X (m)"), tr("Y (m)")],
           [[m.name, _coordinate(m.x), _coordinate(m.y)] for m in markers],
           (10.0, TABLES_Y, half, TABLE_HEIGHT))
    _table(layout, [tr("Côté"), tr("Distance (m)"), tr("Gisement (gr)")],
           [[f"{s.start}–{s.end}", format_number(s.length, 2), format_number(s.bearing_gr, 4)]
            for s in report.sides],
           (10.0 + half + 5.0, TABLES_Y, half, TABLE_HEIGHT))

    place = report.commune and tr("{0} ({1})").format(report.commune, report.department)
    crs = QgsCoordinateReferenceSystem(LAND_CRS)
    lines = [
        tr("Surface : {0} ({1} m²) — Périmètre : {2} m").format(
            format_area_haca(report.area), format_number(report.area, 2),
            format_number(report.perimeter, 2)),
        tr("Commune : {0}").format(place or tr("hors des limites communales connues")),
        tr("Système de coordonnées : {0} — {1} ; échelle {2}").format(
            crs.authid(), crs.description(), format_scale(map_item.scale())),
        tr("Date : {0}").format((today or datetime.date.today()).strftime("%d/%m/%Y")),
    ]
    if feature["observations"]:
        lines.append(tr("Observations : {0}").format(feature["observations"]))
    lines.append(tr("Document établi avec Cafoui ; il ne remplace pas un plan visé par un "
                    "géomètre expert."))
    _add_label(layout, "\n".join(lines), INFO_RECT, 8, item_id="cartouche")
    return layout


def export_parcel_sheets(project: QgsProject, parcels, markers_layer, numbers: list, path: str,
                         dpi: int = 300, today: datetime.date = None) -> str:
    """Toutes les fiches ``numbers`` dans un seul PDF (une page A4 par parcelle).

    Chaque fiche est construite comme pour l'export d'une seule, puis dessinée sur
    sa page d'un ``QPdfWriter`` (le dessin reste vectoriel).
    """
    from qgis.core import QgsLayoutExporter
    from qgis.PyQt.QtCore import QMarginsF
    from qgis.PyQt.QtGui import QPageLayout, QPageSize, QPainter, QPdfWriter

    from cafoui.layout.composer import LayoutExportError

    if not numbers:
        raise LandError(tr("Aucune parcelle à imprimer."))
    path = path if path.lower().endswith(".pdf") else path + ".pdf"
    layouts = [build_parcel_sheet(project, parcels, markers_layer, number, today)
               for number in numbers]
    writer = QPdfWriter(path)
    writer.setResolution(dpi)
    writer.setPageLayout(QPageLayout(QPageSize(QPageSize.PageSizeId.A4),
                                     QPageLayout.Orientation.Portrait, QMarginsF(0, 0, 0, 0)))
    writer.setTitle(tr("Fiches parcellaires"))
    writer.setCreator("Cafoui")
    painter = QPainter()
    if not painter.begin(writer):
        raise LayoutExportError(tr(
            "Impossible d'écrire le fichier « {0} » : vérifiez le dossier, et que le "
            "fichier n'est pas ouvert dans un autre logiciel.").format(path))
    try:
        for index, layout in enumerate(layouts):
            if index:
                writer.newPage()
            QgsLayoutExporter(layout).renderPage(painter, 0)
    finally:
        painter.end()
    return path
