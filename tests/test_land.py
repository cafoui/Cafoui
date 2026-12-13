"""Tests du module 7b : foncier (bornes, parcelles, chevauchements, fiche parcellaire)."""

import datetime
import os

import pytest
from qgis.core import QgsProject
from qgis.PyQt import sip

from cafoui.core import land
from cafoui.core.land import LandError, Marker
from cafoui.core.layers import add_layer
from cafoui.layout.composer import export_pdf
from cafoui.layout.parcel_sheet import build_parcel_sheet, sheet_name

# Rectangle de 30 m × 40 m à Cotonou (UTM 31N).
RECTANGLE = [Marker("B1", 431250.5, 705120.3), Marker("B2", 431280.5, 705120.3),
             Marker("B3", 431280.5, 705160.3), Marker("B4", 431250.5, 705160.3)]


@pytest.mark.parametrize("area, expected", [
    (12345.6, "1 ha 23 a 46 ca"),
    (20000.4, "2 ha 00 a 00 ca"),
    (1234, "12 a 34 ca"),
    (512, "5 a 12 ca"),
    (7.4, "7 ca"),
])
def test_format_area_haca(area, expected):
    assert land.format_area_haca(area) == expected


def test_bearings_in_grades():
    assert land.bearing_grades(0, 0, 0, 10) == 0          # nord
    assert land.bearing_grades(0, 0, 10, 0) == 100        # est
    assert land.bearing_grades(0, 0, 0, -10) == 200       # sud
    assert land.bearing_grades(0, 0, -10, 0) == 300       # ouest
    assert land.bearing_grades(0, 0, 10, 10) == pytest.approx(50)


@pytest.mark.parametrize("text", [
    "Borne\tX\tY\nB1\t431 250,50\t705 120,30\nB2\t431280,5\t705120,3",   # Excel, en-têtes
    "B1;431250.5;705120.3\nB2;431280.5;705120.3",                         # CSV point-virgule
    "B1,431250.5,705120.3\nB2,431280.5,705120.3",                         # CSV virgule
    "B1 431250.5 705120.3\n\nB2 431280.5 705120.3\n",                     # espaces
])
def test_parse_markers_formats(text):
    markers = land.parse_markers(text)
    assert markers == [Marker("B1", 431250.5, 705120.3), Marker("B2", 431280.5, 705120.3)]


def test_parse_markers_without_names_and_errors():
    assert [m.name for m in land.parse_markers("431250 705120\n431280 705120")] == ["B1", "B2"]
    with pytest.raises(LandError, match="Ligne 2 illisible"):
        land.parse_markers("B1 431250 705120\nB2 abc 705120")


def test_check_markers(qgis_app):
    closed = RECTANGLE + [Marker("B1", 431250.5, 705120.3)]
    assert land.check_markers(closed) == RECTANGLE          # borne de fermeture retirée
    with pytest.raises(LandError, match="au moins 3 bornes"):
        land.check_markers(RECTANGLE[:2])
    with pytest.raises(LandError, match="Borne en double : B1"):
        land.check_markers(RECTANGLE + [Marker("B1", 431260, 705170)])
    with pytest.raises(LandError, match="mêmes coordonnées"):
        land.check_markers(RECTANGLE + [Marker("B5", 431250.5, 705160.3)])
    swapped = [Marker(m.name, m.y, m.x) for m in RECTANGLE]
    with pytest.raises(LandError, match="X et Y semblent inversés"):
        land.check_markers(swapped)
    with pytest.raises(LandError, match="UTM 31N"):
        land.check_markers([Marker("A", 2.4, 6.4), Marker("B", 2.5, 6.4), Marker("C", 2.5, 6.5)])


def test_parcel_report(qgis_app):
    report = land.parcel_report(RECTANGLE)
    assert report.area == pytest.approx(1200)
    assert report.perimeter == pytest.approx(140)
    assert [(s.start, s.end, round(s.length, 2), round(s.bearing_gr, 4)) for s in report.sides] \
        == [("B1", "B2", 30.0, 100.0), ("B2", "B3", 40.0, 0.0),
            ("B3", "B4", 30.0, 300.0), ("B4", "B1", 40.0, 200.0)]
    assert (report.commune, report.department) == ("Cotonou", "Littoral")


def test_crossing_outline_is_refused(qgis_app):
    bow_tie = [RECTANGLE[0], RECTANGLE[2], RECTANGLE[1], RECTANGLE[3]]
    with pytest.raises(LandError, match="se recoupe"):
        land.parcel_geometry(bow_tie)


# ----------------------------------------------------------------------
@pytest.fixture
def layers(qgis_app):
    parcels, markers = land.new_parcels_layer(), land.new_markers_layer()
    land.add_parcel(parcels, markers, RECTANGLE, "P-001", "Famille Test", "Clôturée")
    shifted = [Marker(m.name, m.x + 20, m.y + 20) for m in RECTANGLE]
    land.add_parcel(parcels, markers, shifted, "P-002")
    return parcels, markers


def test_add_parcel(layers):
    parcels, markers = layers
    first = next(parcels.getFeatures())
    assert first["numero"] == "P-001" and first["surface"] == "12 a 00 ca"
    assert first["surface_m2"] == 1200 and first["commune"] == "Cotonou"
    assert parcels.crs().authid() == "EPSG:32631"
    assert markers.featureCount() == 8
    assert land.parcel_markers(markers, "P-001") == RECTANGLE
    with pytest.raises(LandError, match="existe déjà"):
        land.add_parcel(parcels, markers, RECTANGLE, "P-001")
    with pytest.raises(LandError, match="numéro"):
        land.add_parcel(parcels, markers, RECTANGLE, " ")


def test_find_overlaps(layers):
    parcels, _markers = layers
    overlaps = land.find_overlaps(parcels, "numero")
    assert [(o.first, o.second) for o in overlaps] == [("P-001", "P-002")]
    assert overlaps[0].area == pytest.approx(10 * 20)       # 10 m × 20 m en commun
    layer = land.overlaps_layer(overlaps, "EPSG:32631", "conflits")
    assert layer.featureCount() == 1 and next(layer.getFeatures())["surface_m2"] == 200
    # Sans champ de numéro : identifiants des entités.
    assert land.find_overlaps(parcels)[0].first.startswith("#")


def test_overlaps_need_meters(qgis_app):
    from tests import data_factory as factory

    with pytest.raises(LandError, match="pas en mètres"):
        land.find_overlaps(factory.memory_polygons([], crs_authid="EPSG:4326"))
    with pytest.raises(LandError, match="pas de polygones"):
        land.find_overlaps(factory.memory_points())


# ----------------------------------------------------------------------
def test_parcel_sheet(layers, tmp_path):
    parcels, markers = layers
    project = QgsProject()
    add_layer(project, parcels)
    add_layer(project, markers)
    layout = build_parcel_sheet(project, parcels, markers, "P-001",
                                today=datetime.date(2026, 12, 13))
    assert layout.name() == sheet_name("P-001") == "Fiche parcelle P-001"
    assert layout.itemById("titre").text() == "Plan parcellaire"
    assert layout.itemById("sous_titre").text() == "Parcelle n° P-001 — Famille Test"
    info = layout.itemById("cartouche").text()
    assert "Surface : 12 a 00 ca" in info and "Cotonou (Littoral)" in info
    assert "13/12/2026" in info and "Observations : Clôturée" in info
    tables = [frame for frame in layout.multiFrames()]
    assert [len(t.contents()) for t in tables] == [4, 4]
    assert tables[1].contents()[0] == ["B1–B2", "30,00", "100,0000"]
    path = export_pdf(layout, str(tmp_path / "fiche"))
    assert os.path.getsize(path) > 1000
    with pytest.raises(LandError, match="introuvable"):
        build_parcel_sheet(project, parcels, markers, "P-999")
    del layout
    project.clear()
    sip.delete(project)


def test_parcel_register_and_export(qgis_app, tmp_path):
    from osgeo import ogr

    from cafoui.core.land import (
        Marker,
        add_parcel,
        export_register,
        new_markers_layer,
        new_parcels_layer,
        parcel_register,
    )

    parcels, markers = new_parcels_layer(), new_markers_layer()
    for number, x0 in (("P-10", 431000), ("P-2", 431200), ("A", 431400)):
        add_parcel(parcels, markers, [Marker("B1", x0, 705000), Marker("B2", x0 + 40, 705000),
                                      Marker("B3", x0 + 40, 705030)], number, "Koffi")
    rows = parcel_register(parcels, markers)
    assert [row[0] for row in rows] == ["A", "P-2", "P-10"]       # ordre naturel
    assert rows[1][1:5] == ["Koffi", "Cotonou", "Littoral", 600.0]
    assert rows[1][5] == "6 a 00 ca" and rows[1][7] == 3

    csv_path = export_register(rows, str(tmp_path / "registre"))
    assert csv_path.endswith(".csv")
    with open(csv_path, encoding="utf-8-sig") as handle:
        assert handle.read().splitlines()[2] == "P-2;Koffi;Cotonou;Littoral;600,0;6 a 00 ca;120,0;3;"

    xlsx = export_register(rows, str(tmp_path / "registre.xlsx"))
    dataset = ogr.Open(xlsx)
    layer = dataset.GetLayer(0)
    assert layer.GetName() == "Registre" and layer.GetFeatureCount() == 3
    feature = layer.GetNextFeature()
    assert feature.GetField("N°") == "A" and feature.GetFieldAsDouble("Surface (m²)") == 600.0
