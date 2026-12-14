"""Génère les icônes originales de Cafoui (cafoui/resources/icons/*.svg).

Chaque icône est un petit dessin SVG de 24 × 24 unités, tracé ici à la main
avec une palette commune : un seul fichier à modifier pour changer le style
de toutes les icônes. Dessins originaux, sous GPL v3 (projet Cafoui).

Usage : python tools/build_icons.py
"""

import math
import os
import re

OUTPUT = os.path.join(os.path.dirname(__file__), "..", "cafoui", "resources", "icons")

# Palette de Cafoui.
D = "#24302a"     # traits
G = "#2e7d4f"     # vert Cafoui
LG = "#d4ecdc"    # vert clair
O = "#e3a23b"     # ocre (sélection, mise en valeur)
B = "#3b82c4"     # eau, information
LB = "#d6e8f7"    # bleu clair
R = "#c0392b"     # suppression, alerte
W = "#ffffff"

# Style de trait commun ; ``extra`` (ex. 'stroke="#c0392b"') remplace une valeur.
STROKE = {"stroke": D, "stroke-width": "1.5", "stroke-linejoin": "round",
          "stroke-linecap": "round"}


def _style(extra: str) -> str:
    attributes = dict(STROKE)
    attributes.update(re.findall(r'([\w-]+)="([^"]*)"', extra))
    return " ".join(f'{key}="{value}"' for key, value in attributes.items())


def path(d, fill="none", extra=""):
    return f'<path d="{d}" fill="{fill}" {_style(extra)}/>'


def rect(x, y, w, h, fill="none", rx=0, extra=""):
    return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" '
            f'{_style(extra)}/>')


def circle(cx, cy, r, fill="none", extra=""):
    return f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{fill}" {_style(extra)}/>'


# --- Éléments réutilisés -------------------------------------------------
def badge_plus():
    return (circle(18, 18, 5, G) +
            f'<path d="M18 15.5v5M15.5 18h5" stroke="{W}" stroke-width="1.8" '
            f'stroke-linecap="round"/>')


def badge_minus():
    return (circle(18, 18, 5, R) +
            f'<path d="M15.5 18h5" stroke="{W}" stroke-width="1.8" stroke-linecap="round"/>')


def badge_cross():
    return (circle(18, 18, 5, R) +
            f'<path d="M16.2 16.2l3.6 3.6M19.8 16.2l-3.6 3.6" stroke="{W}" '
            f'stroke-width="1.7" stroke-linecap="round"/>')


def badge_check():
    return (circle(18, 18, 5, G) +
            f'<path d="M15.6 18.2l1.7 1.7 3.2-3.4" fill="none" stroke="{W}" '
            f'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>')


def document(fill=W):
    return path("M5 2.5h9l4.5 4.5v14.5H5z", fill) + path("M14 2.5V7h4.5")


def magnifier(inner=""):
    return circle(10, 10, 6.5, W) + inner + path("M14.8 14.8l6 6", extra='stroke-width="2.6"')


def layers():
    return (path("M3 16.5l9 4.5 9-4.5", W) + path("M3 12.5l9 4.5 9-4.5", W) +
            path("M12 4l9 4.5-9 4.5-9-4.5z", LG))


def floppy():
    return (rect(3.5, 3.5, 17, 17, G, 2) + rect(7.5, 3.5, 8.5, 5.5, W) +
            rect(6.5, 12.5, 11, 8, W) + path("M8.5 15.5h7M8.5 18h5"))


def pencil():
    return (path("M4 20l1-4.6L15.6 4.8l3.6 3.6L8.6 19z", O) + path("M13.6 6.8l3.6 3.6") +
            path("M5 15.4l3.6 3.6"))


def table(fill_header=G):
    return (rect(2.5, 4, 19, 16, W, 1) + rect(2.5, 4, 19, 4.5, fill_header, 1) +
            path("M2.5 12.5h19M2.5 16.5h19M9 8.5v11.5M15 8.5v11.5"))


def region(fill=LG):
    return path("M3.5 5.5l6.5-2.5 7 2 4 5.5-2 7-6.5 3.5-6-2-3.5-6z", fill)


def pin(x, y, fill=R):
    # Pointe en (x, y).
    return (path(f"M{x} {y}c-2.6-3-4-5.2-4-7a4 4 0 0 1 8 0c0 1.8-1.4 4-4 7z", fill) +
            f'<circle cx="{x}" cy="{y - 7}" r="1.4" fill="{W}"/>')


def gear(cx=12, cy=12, outer=9.5, inner=7, teeth=8, hole=3):
    points = []
    for i in range(teeth * 2):
        angle_a = math.pi * 2 * i / (teeth * 2) - math.pi / (teeth * 4)
        angle_b = angle_a + math.pi / (teeth * 2)
        radius = outer if i % 2 == 0 else inner
        for angle in (angle_a, angle_b):
            points.append(f"{cx + radius * math.cos(angle):.2f} {cy + radius * math.sin(angle):.2f}")
    return path("M" + "L".join(points) + "z", O) + circle(cx, cy, hole, W)


def arrow_left(color=B):
    return (f'<path d="M20 12H5M10.5 6.5 5 12l5.5 5.5" fill="none" stroke="{color}" '
            f'stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>')


def mirror(content):
    return f'<g transform="matrix(-1 0 0 1 24 0)">{content}</g>'


ICONS = {
    # Projet
    "file_new": document() + badge_plus(),
    "file_open": (path("M2.5 19.5V5h6l2 2h8.5v3", "#f6dfb4") +
                  path("M2.5 19.5l3-9H22l-3 9z", O)),
    "file_save": floppy(),
    "file_save_as": floppy() + path("M13.5 22l.7-3 5.8-5.8 2.3 2.3-5.8 5.8z", O),
    # Navigation
    "pan": (path("M12 2.5v19M2.5 12h19") +
            path("M9 5.5 12 2.5l3 3M9 18.5l3 3 3-3M5.5 9 2.5 12l3 3M18.5 9l3 3-3 3")),
    "zoom_in": magnifier(path("M10 7v6M7 10h6", extra=f'stroke="{G}" stroke-width="2"')),
    "zoom_out": magnifier(path("M7 10h6", extra=f'stroke="{R}" stroke-width="2"')),
    "zoom_full": (rect(7, 7, 10, 10, LG) + path("M3 8V3h5M16 3h5v5M21 16v5h-5M8 21H3v-5",
                                                extra='stroke-width="2"')),
    "zoom_previous": arrow_left(),
    "zoom_next": mirror(arrow_left()),
    "zoom_layer": magnifier(path("M10 6.5l3.5 2-3.5 2-3.5-2z", LG) +
                            path("M6.5 11l3.5 2 3.5-2")),
    "zoom_selection": magnifier(rect(7.5, 7.5, 5, 5, O)),
    "go_to_commune": region() + pin(14, 16),
    # Jointure : un tableau relié à une couche ; localisation : points dans une zone
    "join": (table() + path("M17 13.5h4.5", extra=f'stroke="{G}" stroke-width="2"') +
             circle(18.5, 18.5, 3.2, O)),
    "select_location": (region(LB) + circle(9, 11, 1.8, O) + circle(14, 9, 1.8, O) +
                        circle(19.5, 19.5, 1.8, W)),
    # Relief : courbes emboîtées, flanc incliné, colline ombrée, profil
    "contours": (path("M3 19c2-6 5-9 9-9s7 3 9 9", LG) + path("M7 19c1.5-3.5 3-5 5-5s3.5 1.5 5 5") +
                 path("M3 21.5h18", extra=f'stroke="{G}"')),
    "slope": (path("M3 20.5h18V5z", "#f3e27a") + path("M3 20.5L21 5", extra=f'stroke="{R}"') +
              path("M15 20.5a6 6 0 0 0-1.4-4", extra='stroke-width="1.2"')),
    # Rasters (module 20)
    "zonal_stats": (rect(2.5, 2.5, 19, 19, W) +
                    "".join(rect(2.5 + 4.75 * i, 2.5 + 4.75 * j, 4.75, 4.75,
                                 ("#d4ecdc", "#7cc06a", "#2e7d4f")[(i + j) % 3], 0,
                                 'stroke-width="0.5"') for i in range(4) for j in range(4)) +
                    path("M6 7l9-2 4 8-6 7-8-4z", "none", f'stroke="{O}" stroke-width="2"')),
    "raster_calc": (rect(2.5, 2.5, 13, 13, LG, 1.5) +
                    path("M5.5 6.5h7M5.5 11.5h7", extra=f'stroke="{G}"') +
                    rect(11, 11, 10.5, 10.5, W, 1.5) +
                    path("M13.5 16.25h5.5M16.25 13.5v5.5", extra=f'stroke="{D}" stroke-width="1.8"')),
    "reclassify": ("".join(rect(2.5 + 4.75 * i, 2.5 + 4.75 * j, 4.75, 4.75,
                                ("#eef7e8", "#c9e3b8", "#7cc06a", "#3a9e5a")[(i * 3 + j) % 4],
                                0, 'stroke-width="0.5"') for i in range(2) for j in range(4)) +
                   "".join(rect(13 + 4.25 * i, 2.5 + 4.75 * j, 4.25, 4.75,
                                ("#2e8b57", "#f3e27a", "#e8743b", "#c0392b")[j], 0,
                                'stroke-width="0.5"') for i in range(2) for j in range(4)) +
                   path("M10 12h3.5M12 10l2 2-2 2", extra='stroke-width="1.6"')),
    "ndvi": (rect(2.5, 2.5, 19, 19, "#f3e27a", 2) +
             path("M12 21c0-6 0-9 0-12M12 13c-4 0-6-2-6.5-6 4 0 6.5 2 6.5 6zM12 11c0-4 2-6 6.5-6.5"
                  " 0 4.5-2.5 6.5-6.5 6.5z", "#3a9e5a", f'stroke="{G}"')),
    "clip_raster": ("".join(rect(2.5 + 4.75 * i, 2.5 + 4.75 * j, 4.75, 4.75,
                                 ("#d6e8f7", "#6aa8d8")[(i + j) % 2], 0, 'stroke-width="0.5"')
                            for i in range(4) for j in range(4)) +
                    path("M7 5l11 3-2 11-10-3z", "none", f'stroke="{R}" stroke-width="2"')),
    "hillshade": (path("M2.5 20l7-11 4 5 3-3.5 5 9.5z", "#c8c8c8") +
                  path("M9.5 9l-3 11h-4z", "#7a7a7a", 'stroke="none"') +
                  path("M2.5 20l7-11 4 5 3-3.5 5 9.5z") + circle(19, 5, 2.4, O)),
    "profile": (path("M3 18l4-6 3 3 5-9 6 8v4H3z", "#e9d3b5") +
                path("M3 18l4-6 3 3 5-9 6 8", extra='stroke="#8a5a2b" stroke-width="1.8"') +
                path("M3 21h18M3 21V3", extra='stroke="#606060"')),
    # Coordonnées : un réticule ; mesures : une règle et une surface jalonnée
    "go_to_xy": (circle(12, 12, 6.5, W) + path("M12 2.5v6M12 15.5v6M2.5 12h6M15.5 12h6") +
                 circle(12, 12, 1.8, R, f'stroke="{R}"')),
    "measure_distance": (path("M2.5 15.5l13-13 6 6-13 13z", O) +
                         path("M5 13l2 2M8 10l3 3M11 7l2 2M14 4l3 3")),
    "measure_area": (path("M4 6.5l9-3 7 5.5-2.5 10.5-11 1.5z", LG, 'stroke-dasharray="2.5 2"') +
                     "".join(circle(x, y, 1.7, O) for x, y in
                             ((4, 6.5), (13, 3.5), (20, 9), (17.5, 19.5), (6.5, 21)))),
    "contents": layers(),
    "identify": (circle(12, 12, 9.5, B) +
                 f'<path d="M12 10.5v6.5" stroke="{W}" stroke-width="2.4" stroke-linecap="round"/>'
                 f'<circle cx="12" cy="7.2" r="1.5" fill="{W}"/>'),
    # Sélection
    "select_rectangle": (rect(3, 3, 14, 12, LB, 0, 'stroke-dasharray="2.5 2"') +
                         path("M12.5 10.5l8.5 3.6-3.6 1.3 2.8 3.6-1.7 1.4-2.8-3.6-2.2 3z", W)),
    "select_expression": (path("M8 3.5C6 3.5 6 4.5 6 6.5v2.5c0 1.6-1 3-2.5 3 1.5 0 2.5 1.4 "
                               "2.5 3v2.5c0 2 0 3 2 3") +
                          path("M16 3.5c2 0 2 1 2 3v2.5c0 1.6 1 3 2.5 3-1.5 0-2.5 1.4-2.5 "
                               "3v2.5c0 2 0 3-2 3") + rect(9.5, 9.5, 5, 5, O)),
    "select_clear": rect(2.5, 3, 14, 12, O, 0, 'stroke-dasharray="2.5 2"') + badge_cross(),
    "select_invert": (rect(3, 3, 11, 11, O) +
                      rect(10, 10, 11, 11, W, 0, 'stroke-dasharray="2.5 2"')),
    # Table attributaire
    "table": table(),
    "field_calculator": (rect(5, 2.5, 14, 19, W, 2) + rect(7.5, 5, 9, 4, LG) +
                         "".join(f'<circle cx="{x}" cy="{y}" r="1.1" fill="{D}"/>'
                                 for y in (12.5, 15.5, 18.5) for x in (8.5, 12, 15.5))),
    "field_add": table() + badge_plus(),
    "field_delete": table() + badge_minus(),
    "edit_toggle": pencil(),
    "edit_save": pencil() + badge_check(),
    "edit_cancel": pencil() + badge_cross(),
    "undo": path("M9 4.5 4 9.5l5 5M4 9.5h10.5a5.5 5.5 0 0 1 0 11H11",
                 extra=f'stroke="{B}" stroke-width="2.2"'),
    "redo": mirror(path("M9 4.5 4 9.5l5 5M4 9.5h10.5a5.5 5.5 0 0 1 0 11H11",
                        extra=f'stroke="{B}" stroke-width="2.2"')),
    # Données
    "data_add": layers() + badge_plus(),
    "remove_layer": layers() + badge_minus(),
    "csv_xy": (document() + "".join(f'<circle cx="{x}" cy="{y}" r="0.9" fill="{D}"/>'
                                    for y in (11, 14, 17) for x in (8, 11)) + pin(16.5, 22)),
    "basemap": (circle(12, 12, 9.5, LB) + path("M2.5 12h19M12 2.5c-5 5-5 14 0 19M12 2.5c5 5 5 14 0 19") +
                path("M5 7.5c2 1 4 0 5 2s-1 4 1 5", extra=f'stroke="{G}"')),
    # Extrait OpenStreetMap (module 23) : un carré de carte avec route, rivière et point,
    # et une flèche d'extraction ; dessin original (pas le logo d'OpenStreetMap).
    "osm": (rect(2.5, 2.5, 14, 14, "#f3efe4", 1.5) +
            path("M2.5 12c3-1 5-4 8-4s4 2 6 1", extra=f'stroke="{B}" stroke-width="1.6"') +
            path("M6 2.5l3.5 14", extra='stroke="#c0392b" stroke-width="1.6"') +
            circle(12.5, 6, 1.4, G) +
            path("M18.5 12.5v8M15.5 17.5l3 3 3-3", extra=f'stroke="{G}" stroke-width="2"')),
    "boundaries": region() + path("M10 3l1.5 8.5-8 1.5M11.5 11.5l6.5 2.5M11.5 11.5l2 9",
                                  extra='stroke-dasharray="2 1.6"'),
    # Géotraitements
    "toolbox": (path("M8.5 9V6h7v3") + rect(2.5, 9, 19, 11, O, 1.5) + path("M2.5 13.5h19") +
                rect(10.5, 12, 3, 3, W)),
    "buffer": (rect(2.5, 7, 19, 10, LG, 5, 'stroke-dasharray="2.5 1.8"') +
               path("M7.5 12h9", extra=f'stroke="{G}" stroke-width="2.4"')),
    "intersection": (circle(9, 12, 6) + circle(15, 12, 6) +
                     path("M12 6.8A6 6 0 0 1 12 17.2 6 6 0 0 1 12 6.8z", O)),
    "clip": (path("M2.5 6 9 2.5l12 3.5-1 12-8 3.5-9-4z", "none",
                  f'stroke-dasharray="2 1.6" stroke="{G}"') + rect(6.5, 6.5, 11, 11, G)),
    "union": (path("M12 6.8A6 6 0 1 0 12 17.2 6 6 0 1 0 12 6.8z", O)),
    "dissolve": (rect(3, 5, 18, 14, G) +
                 path("M9 5v14M15 5v14", extra=f'stroke="{W}" stroke-dasharray="1.6 1.6"')),
    "reproject": (circle(8, 8.5, 5.5, LB) + path("M2.5 8.5h11M8 3c-2.4 2.8-2.4 8.2 0 11") +
                  rect(13.5, 13.5, 8, 8, LG) + path("M17.5 13.5v8M13.5 17.5h8") +
                  path("M13 4.5c4 0 6.5 2.5 6.5 6.5M17.5 9.2l2 1.8 1.8-2",
                       extra=f'stroke="{G}" stroke-width="1.8"')),
    "statistics": (path("M3 3v18h18") + rect(6, 12, 3, 9, G) + rect(11, 7, 3, 14, O) +
                   rect(16, 10, 3, 11, G)),
    "by_commune": (path("M3.5 5.5l6.5-2.5 1.5 9-8 1.5z", G) + path("M10 3l7 2 4 5.5-9.5 1.5z", LG) +
                   path("M11.5 12l9.5-1.5-2 7-6.5 3.5z", O) +
                   path("M3.5 13.5l8-1.5 1 9.5-6-2z", "#8cc79f")),
    "run": path("M7 4.5v15l12-7.5z", G),
    "copy": rect(8, 7, 12, 14.5, W, 1) + path("M5 17V3.5h11", extra=""),
    # Mise en page
    "layout_new": (rect(4, 2.5, 16, 19, W, 1) + rect(6.5, 6.5, 11, 8, LG) +
                   path("M6.5 4.5h7") + badge_plus()),
    "layout_manager": (rect(7, 2.5, 14, 17, W, 1) + rect(3, 5.5, 14, 16, W, 1) +
                       rect(5, 9, 10, 7, LG)),
    "export_pdf": (document() + rect(3, 13, 14, 7, R, 1) +
                   f'<text x="10" y="18.6" font-family="sans-serif" font-size="5.6" '
                   f'font-weight="bold" fill="{W}" text-anchor="middle">PDF</text>'),
    "export_png": (rect(2.5, 4, 19, 16, LB, 1.5) + path("M2.5 18l6-7 4.5 5 3-3 5.5 5", G) +
                   circle(16.5, 8.5, 2, O)),
    # Métiers
    # Hydrologie (module 21) : réseau ramifié, bassin et son exutoire, rose d'exposition
    "streams": (path("M4 3c1.5 3 3 4.5 5.5 6.5M20 3c-1 3.5-3.5 5.5-6 7M9.5 9.5c1.5 1.4 2.6 2.4 "
                     "4 .5M13.5 10c-1.5 3-1.5 6.5-1 11", extra=f'stroke="{B}" stroke-width="2"') +
                path("M3 13c2 .5 4 1.5 5.5 3.5", extra=f'stroke="{B}" stroke-width="1.3"')),
    "watershed": (path("M12 21.5c-4-1-9.5-5-9.5-10 0-5 4-9 9.5-9s9.5 4 9.5 9c0 5-5.5 9-9.5 10z",
                       LG, 'stroke="#7a4b1e"') +
                  path("M7 6c2 2.5 3.5 4 5 6M17.5 6.5c-2 2-3.5 3.5-5.5 5.5M12 12v9",
                       extra=f'stroke="{B}" stroke-width="1.8"') +
                  circle(12, 20.5, 1.8, R)),
    "aspect": (circle(12, 12, 9.5, W) +
               path("M12 12V2.5A9.5 9.5 0 0 1 18.7 5.3z", "#3b6fb6", 'stroke="none"') +
               path("M12 12l6.7-6.7A9.5 9.5 0 0 1 21.5 12z", "#4fb3bf", 'stroke="none"') +
               path("M12 12h9.5a9.5 9.5 0 0 1-2.8 6.7z", "#8cc152", 'stroke="none"') +
               path("M12 12l6.7 6.7A9.5 9.5 0 0 1 12 21.5z", "#f6d55c", 'stroke="none"') +
               path("M12 12v9.5a9.5 9.5 0 0 1-6.7-2.8z", "#ed8a3f", 'stroke="none"') +
               path("M12 12l-6.7 6.7A9.5 9.5 0 0 1 2.5 12z", "#d9534f", 'stroke="none"') +
               path("M12 12H2.5a9.5 9.5 0 0 1 2.8-6.7z", "#b05aa8", 'stroke="none"') +
               path("M12 12L5.3 5.3A9.5 9.5 0 0 1 12 2.5z", "#6a5acd", 'stroke="none"') +
               circle(12, 12, 9.5) + path("M12 7l2 5h-4z", W)),
    # Accessibilité (module 22) : itinéraire, zones desservies, service le plus proche
    "route": (path("M5 19c0-4 3-5 7-6s7-3 7-7", extra='stroke="#7a7a7a" stroke-width="3"') +
              path("M5 19c0-4 3-5 7-6s7-3 7-7", extra=f'stroke="{R}" stroke-width="1.4" '
                   'stroke-dasharray="2 1.5"') +
              circle(5, 19, 2.3, G) + circle(19, 6, 2.3, R)),
    "service_area": (circle(12, 12, 9.5, "#fde0a8") + circle(12, 12, 6.3, "#a6d96a") +
                     circle(12, 12, 3.2, G) + path("M12 10v4M10 12h4", extra=f'stroke="{W}"')),
    "nearest": (rect(13, 4, 8.5, 8.5, W, 1) +
                path("M17.25 5.8v4.9M14.8 8.25h4.9", extra=f'stroke="{R}" stroke-width="1.8"') +
                path("M3 20.5v-4.5l3.5-3 3.5 3v4.5z", LG) +
                path("M8 12.5c1-3.5 3-5 5-5.5", extra=f'stroke="{B}" stroke-width="1.6"') +
                path("M11.2 5.6l2 1.4-1.3 2", extra=f'stroke="{B}" stroke-width="1.6"')),
    "flood": (path("M5 13V8.5l6-5 6 5V13", W) + rect(9.5, 9, 3, 4, B) +
              path("M2 15.5c2-1.6 3.5 1.6 5 0s3.5 1.6 5 0 3.5 1.6 5 0 3.5 1.6 5 0",
                   extra=f'stroke="{B}" stroke-width="2"') +
              path("M2 19.5c2-1.6 3.5 1.6 5 0s3.5 1.6 5 0 3.5 1.6 5 0 3.5 1.6 5 0",
                   extra=f'stroke="{B}" stroke-width="2"')),
    "parcel_new": (path("M3 8l7-5 7 4-2 9-9 1z", LG) +
                   "".join(circle(x, y, 1.4, W) for x, y in ((3, 8), (10, 3), (17, 7), (15, 16), (6, 17)))
                   + badge_plus()),
    "parcel_sheet": (document() + path("M7.5 11l4-2.5 4 2-1 6-5.5 1z", LG)),
    # Registre : tableau des parcelles ; toutes les fiches : pages empilées
    "parcel_register": table(O),
    "parcel_sheets": (rect(7, 2, 14, 17, W, 1.2) + rect(4.5, 4, 14, 17, W, 1.2) +
                      path("M8 13l4-2.5 4 2-1 6-5.5 1z", LG)),
    # Vérifier la couche : un polygone et une coche verte
    "quality": (path("M3 9l7-5.5 8 3.5-1.5 8-9 2z", LG) +
                path("M12.5 17.5l3 3 6-7", extra=f'stroke="{G}" stroke-width="2.4"')),
    # Paquet du projet : un carton fermé
    "package": (path("M3 7.5l9-4.5 9 4.5v10l-9 4.5-9-4.5z", O) +
                path("M3 7.5l9 4.5 9-4.5M12 12v10") +
                path("M7.5 5.3l9 4.5", extra=f'stroke="{W}" stroke-width="1.8"')),
    "overlaps": (path("M2.5 5h11v11h-11z", LG) + path("M9 9h12.5v11H9z", LG) +
                 path("M9 9h4.5v7H9z", R)),
    # Édition des géométries
    "layer_new": (rect(2.5, 3.5, 16, 16, W, 1.5) +
                  path("M5.5 15.5l3.5-6 4 2.5 3-5", G) +
                  "".join(circle(x, y, 1.2, W) for x, y in ((5.5, 15.5), (9, 9.5), (13, 12), (16, 7)))
                  + badge_plus()),
    "draw": (path("M3 17l3-11 9 1.5 2 8z", LG, 'stroke-dasharray="2.5 1.8"') +
             "".join(circle(x, y, 1.3, W) for x, y in ((3, 17), (6, 6), (15, 7.5))) +
             path("M14 21.5l.8-3.2 6-6 2.4 2.4-6 6z", O)),
    "vertex_edit": (path("M3 18l5-11 7 4 6-7", "none") +
                    "".join(circle(x, y, 1.3, W) for x, y in ((3, 18), (8, 7), (21, 4))) +
                    circle(15, 11, 2.2, O) +
                    path("M15 15.5v6M12.5 19l2.5 2.5 2.5-2.5", extra=f'stroke="{G}"')),
    "move_feature": (path("M7 8.5l6-2 4.5 4-2 6.5-7.5-1z", LG) +
                     path("M12 1.5v4M12 18.5v4M1.5 12h4M18.5 12h4M10.5 3l1.5-1.5L13.5 3M10.5 21l1.5 "
                          "1.5 1.5-1.5M3 10.5L1.5 12 3 13.5M21 10.5l1.5 1.5-1.5 1.5",
                          extra=f'stroke="{G}"')),
    "delete_feature": (path("M3 15l3-10 9 2 1.5 8z", LG) + badge_cross()),
    "snapping": (path("M6 3v9a6 6 0 0 0 12 0V3h-4v9a2 2 0 0 1-4 0V3z", R) +
                 rect(6, 3, 4, 3, W) + rect(14, 3, 4, 3, W)),
    # Symbologie : une palette de peintre et trois touches de couleur
    "symbology": (path("M12 3a9 9 0 1 0 0 18c1.4 0 2-.8 2-1.8 0-.6-.3-1-.6-1.4-.3-.4-.5-.8"
                       "-.5-1.3 0-1 .8-1.8 1.8-1.8H17a4 4 0 0 0 4-4C21 6.6 17 3 12 3z", W) +
                  circle(7.5, 11, 1.6, R) + circle(9.5, 7, 1.6, O) + circle(14.5, 7, 1.6, B) +
                  circle(17, 10.6, 1.4, G)),
    # Kpanlingan et réglages
    "assistant": (path("M4 4h16a1.5 1.5 0 0 1 1.5 1.5v10A1.5 1.5 0 0 1 20 17h-9l-5 4.5V17H4a1.5 "
                       "1.5 0 0 1-1.5-1.5v-10A1.5 1.5 0 0 1 4 4z", G) +
                  f'<path d="M12 6.5l1.1 2.9 2.9 1.1-2.9 1.1L12 14.5l-1.1-2.9-2.9-1.1 2.9-1.1z" '
                  f'fill="{W}"/>'),
    "settings": gear(),
    "microphone": (rect(8.5, 2.5, 7, 12, LG, 3.5) +
                   path("M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5v4M8.5 21.5h7") +
                   path("M10.5 6.5h3M10.5 9.5h3", extra=f'stroke="{G}"')),
    # Aide
    "help": (circle(12, 12, 9.5, G) +
             f'<path d="M9.2 9.4a2.9 2.9 0 1 1 4.3 2.5c-.9.5-1.5 1.1-1.5 2.1v.6" fill="none" '
             f'stroke="{W}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
             f'<circle cx="12" cy="17.6" r="1.4" fill="{W}"/>'),
    "diagnostic": (rect(4.5, 4, 15, 17.5, W, 1.5) + rect(8.5, 2.5, 7, 3.5, LG, 1) +
                   path("M7.5 10.5l1.3 1.3 2.2-2.4M7.5 15.5l1.3 1.3 2.2-2.4",
                        extra=f'stroke="{G}" stroke-width="1.8"') +
                   path("M13 11h4M13 16h4")),
    # Logo de l'application
    "cafoui": (f'<rect x="1" y="1" width="22" height="22" rx="5" fill="{G}"/>'
               f'<path d="M12 20.5c-3.6-4.2-5.6-7.2-5.6-9.8a5.6 5.6 0 0 1 11.2 0c0 2.6-2 5.6-5.6 9.8z" '
               f'fill="{W}"/>'
               f'<circle cx="12" cy="10.6" r="2.4" fill="{O}"/>'),
}


def build(output: str = OUTPUT) -> list:
    """Écrit toutes les icônes ; renvoie la liste des fichiers."""
    os.makedirs(output, exist_ok=True)
    written = []
    for name, body in sorted(ICONS.items()):
        svg = ('<?xml version="1.0" encoding="UTF-8"?>\n'
               '<!-- Icône de Cafoui — dessin original, GPL v3 (tools/build_icons.py). -->\n'
               '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
               f'viewBox="0 0 24 24">{body}</svg>\n')
        target = os.path.join(output, f"{name}.svg")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write(svg)
        written.append(target)
    return written


if __name__ == "__main__":
    print(f"{len(build())} icônes écrites dans {os.path.abspath(OUTPUT)}")
