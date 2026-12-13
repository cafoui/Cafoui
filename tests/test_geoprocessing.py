"""Tests des géotraitements (algorithmes natifs de QGIS) et des statistiques."""

import math

import pytest
from qgis.core import QgsProcessingFeedback

from cafoui.core.geoprocessing import (
    GeoprocessingError,
    build_job,
    field_statistics,
    is_temporary_result,
    run_job,
    run_tool,
    statistics_by_category,
    tools,
    translate_error,
)
from tests import data_factory as factory
from tests.data_factory import square


@pytest.fixture
def parcels(qgis_app):
    return factory.memory_parcels()


@pytest.fixture
def zone(qgis_app):
    """Zone de découpe : couvre la moitié est de L'Akpakpa (435 000–436 000) et rien d'autre."""
    return factory.memory_polygons([(square(435_500, 703_000, 3_000), ["zone A"])], name="zone")


def total_area(layer) -> float:
    return sum(feature.geometry().area() for feature in layer.getFeatures())


def test_catalog_has_the_eight_tools(qgis_app):
    assert list(tools()) == ["buffer", "intersection", "clip", "union", "dissolve",
                             "reproject", "statistics", "by_commune"]
    assert tools()["buffer"].label == "Tampon"


# ----------------------------------------------------------------------
# Tampon
# ----------------------------------------------------------------------
def test_buffer_of_points_in_utm(qgis_app):
    points = factory.memory_points("EPSG:4326")
    utm_points = run_tool("reproject", {"input": points, "crs": "EPSG:32631"}).layer
    result = run_tool("buffer", {"input": utm_points, "distance": 100, "segments": 32})
    assert result.feature_count == 3
    assert result.layer.name() == "villes — EPSG:32631 — tampon 100 m"
    area = next(result.layer.getFeatures()).geometry().area()
    assert area == pytest.approx(math.pi * 100 ** 2, rel=0.01)
    assert is_temporary_result(result.layer)
    assert result.notes == []


def test_buffer_of_geographic_layer_is_reprojected(qgis_app):
    points = factory.memory_points("EPSG:4326")
    job = build_job("buffer", {"input": points, "distance": 500})
    assert [step.algorithm_id for step in job.steps] == ["native:reprojectlayer", "native:buffer"]
    result = run_job(job)
    assert result.layer.crs().authid() == "EPSG:32631"
    area = next(result.layer.getFeatures()).geometry().area()
    assert area == pytest.approx(math.pi * 500 ** 2, rel=0.01)
    assert any("UTM 31N" in note for note in result.notes)


def test_buffer_dissolve_and_negative(parcels):
    merged = run_tool("buffer", {"input": parcels, "distance": 5000, "dissolve": True})
    assert merged.feature_count == 1
    shrunk = run_tool("buffer", {"input": parcels, "distance": -10})
    big = next(f for f in shrunk.layer.getFeatures() if f["nom"] == "L'Akpakpa")
    assert big.geometry().area() == pytest.approx(980 * 980, rel=0.001)


def test_buffer_validation(parcels):
    with pytest.raises(GeoprocessingError, match="nulle"):
        build_job("buffer", {"input": parcels, "distance": 0})
    with pytest.raises(GeoprocessingError, match="polygones"):
        build_job("buffer", {"input": factory.memory_points(), "distance": -5})
    with pytest.raises(GeoprocessingError, match="Renseignez"):
        build_job("buffer", {"input": None, "distance": 5})


# ----------------------------------------------------------------------
# Superpositions
# ----------------------------------------------------------------------
def test_clip(parcels, zone):
    result = run_tool("clip", {"input": parcels, "overlay": zone})
    assert result.feature_count == 1
    feature = next(result.layer.getFeatures())
    assert feature["nom"] == "L'Akpakpa"
    assert feature.geometry().area() == pytest.approx(500 * 1000)
    assert result.layer.fields().names() == parcels.fields().names()
    assert result.layer.name() == "parcelles découpée par zone"


def test_intersection_keeps_both_attributes(parcels, zone):
    result = run_tool("intersection", {"input": parcels, "overlay": zone})
    feature = next(result.layer.getFeatures())
    assert feature["nom"] == "L'Akpakpa"
    assert "nom_2" in result.layer.fields().names()
    assert feature["nom_2"] == "zone A"


def test_union(parcels, zone):
    result = run_tool("union", {"input": parcels, "overlay": zone})
    # 4 parcelles, dont L'Akpakpa coupée en 2, plus le reste de la zone = 6 morceaux.
    assert result.feature_count == 6
    assert total_area(result.layer) == pytest.approx(
        total_area(parcels) + 3000 * 3000 - 500 * 1000, rel=1e-6)


def test_overlay_in_another_crs(parcels, zone):
    geographic_zone = run_tool("reproject", {"input": zone, "crs": "EPSG:4326"}).layer
    job = build_job("clip", {"input": parcels, "overlay": geographic_zone})
    assert any("même SCR" in note for note in job.notes)
    result = run_job(job)
    assert result.feature_count == 1
    assert result.layer.crs().authid() == "EPSG:32631"


def test_clip_requires_polygons(parcels):
    with pytest.raises(GeoprocessingError, match="polygones"):
        build_job("clip", {"input": parcels, "overlay": factory.memory_points()})


def test_empty_result_note(parcels):
    far = factory.memory_polygons([(square(0, 0, 10), ["loin"])])
    result = run_tool("clip", {"input": parcels, "overlay": far})
    assert result.feature_count == 0
    assert any("vide" in note for note in result.notes)


# ----------------------------------------------------------------------
# Fusion, reprojection, sélection
# ----------------------------------------------------------------------
def test_dissolve(qgis_app):
    layer = factory.memory_polygons(
        [(square(0, 0, 10), ["A"]), (square(10, 0, 10), ["A"]), (square(50, 0, 10), ["B"])])
    by_name = run_tool("dissolve", {"input": layer, "fields": ["nom"]})
    assert by_name.feature_count == 2
    assert by_name.layer.name() == "zones — fusion par nom"
    everything = run_tool("dissolve", {"input": layer})
    assert everything.feature_count == 1
    with pytest.raises(GeoprocessingError, match="inconnu"):
        build_job("dissolve", {"input": layer, "fields": ["absent"]})


def test_reproject(qgis_app):
    points = factory.memory_points("EPSG:4326")
    result = run_tool("reproject", {"input": points, "crs": "EPSG:32631"})
    cotonou = next(f for f in result.layer.getFeatures() if f["nom"] == "Cotonou")
    point = cotonou.geometry().asPoint()
    assert point.x() == pytest.approx(435_000, abs=1_000)
    assert point.y() == pytest.approx(704_000, abs=1_000)
    with pytest.raises(GeoprocessingError, match="inconnu"):
        build_job("reproject", {"input": points, "crs": "EPSG:999999"})


def test_only_selected(parcels):
    parcels.selectByExpression('"code" <= 2')
    result = run_tool("buffer", {"input": parcels, "distance": 10}, only_selected=True)
    assert result.feature_count == 2
    assert any("sélectionnées" in note for note in result.notes)
    parcels.removeSelection()
    with pytest.raises(GeoprocessingError, match="Aucune entité"):
        build_job("buffer", {"input": parcels, "distance": 10}, only_selected=True)


# ----------------------------------------------------------------------
# Géométries invalides et annulation
# ----------------------------------------------------------------------
BOWTIE = "POLYGON((0 0, 10 10, 10 0, 0 10, 0 0))"  # se recoupe : invalide


def test_invalid_geometry_is_reported_then_fixed(qgis_app):
    broken = factory.memory_polygons([(BOWTIE, ["noeud"])], name="cassée")
    overlay = factory.memory_polygons([(square(-5, -5, 30), ["tout"])])
    with pytest.raises(GeoprocessingError) as raised:
        run_tool("intersection", {"input": broken, "overlay": overlay})
    assert raised.value.invalid_geometry
    assert "géométrie invalide" in str(raised.value)

    result = run_tool("intersection", {"input": broken, "overlay": overlay}, fix_geometries=True)
    assert result.feature_count >= 1
    assert total_area(result.layer) == pytest.approx(50.0)  # deux triangles de 25 m²
    assert any("corrigées" in note for note in result.notes)


def test_invalid_overlay_is_fixed_too(parcels):
    broken_overlay = factory.memory_polygons([(
        "POLYGON((435000 704000, 436000 705000, 436000 704000, 435000 705000, 435000 704000))",
        ["noeud"])])
    result = run_tool("clip", {"input": parcels, "overlay": broken_overlay}, fix_geometries=True)
    assert total_area(result.layer) == pytest.approx(500_000, rel=1e-6)


def test_cancelled_feedback(parcels):
    feedback = QgsProcessingFeedback()
    feedback.cancel()
    with pytest.raises(GeoprocessingError, match="annulé"):
        run_tool("buffer", {"input": parcels, "distance": 10}, feedback=feedback)


# ----------------------------------------------------------------------
# Statistiques
# ----------------------------------------------------------------------
def stats_dict(rows):
    return dict(rows)


def test_numeric_field_statistics(parcels):
    stats = stats_dict(field_statistics(parcels, "valeur"))
    assert stats["Effectif"] == 4
    assert stats["Somme"] == pytest.approx(15.0)       # 1,5 + 3 + 4,5 + 6
    assert stats["Moyenne"] == pytest.approx(3.75)
    assert stats["Minimum"] == pytest.approx(1.5)
    assert stats["Maximum"] == pytest.approx(6.0)
    assert stats["Médiane"] == pytest.approx(3.75)
    assert stats["Valeurs vides"] == 0


def test_expression_statistics_and_selection(parcels):
    parcels.selectByExpression('"code" <= 2')
    stats = stats_dict(field_statistics(parcels, "$area / 10000", only_selected=True))
    assert stats["Effectif"] == 2
    assert stats["Somme"] == pytest.approx(125, rel=0.005)  # 100 ha + 25 ha


def test_text_field_statistics(qgis_app):
    layer = factory.memory_polygons([(square(0, 0, 1), ["A"]), (square(2, 0, 1), ["A"]),
                                     (square(4, 0, 1), ["B"]), (square(6, 0, 1), [None])])
    stats = stats_dict(field_statistics(layer, "nom"))
    assert stats["Effectif"] == 3
    assert stats["Valeurs distinctes"] == 2
    assert stats["Valeurs vides"] == 1
    assert stats["Valeur la plus fréquente"] == "A (2 fois)"


def test_statistics_by_category(qgis_app):
    layer = factory.memory_polygons(
        [(square(435_000, 704_000, 100), ["Abomey", 10]), (square(435_200, 704_000, 100), ["Abomey", 30]),
         (square(435_400, 704_000, 200), ["Bohicon", 5]), (square(435_800, 704_000, 100), [None, 1])],
        fields=(("commune", "text"), ("pop", "integer")))
    headers, rows = statistics_by_category(layer, "$area / 10000", "commune")
    assert headers == ["commune", "Effectif", "Somme", "Moyenne", "Minimum", "Maximum"]
    assert [row[0] for row in rows] == ["Abomey", "Bohicon", "(vide)"]
    abomey = rows[0]
    assert abomey[1] == 2
    assert abomey[2] == pytest.approx(2.0, rel=0.005)  # 2 × 1 ha
    headers, rows = statistics_by_category(layer, "pop", "commune")
    assert rows[0][2] == 40
    with pytest.raises(GeoprocessingError, match="numérique"):
        statistics_by_category(layer, "commune", "pop")


@pytest.mark.parametrize("message", [
    "Feature (1) from “x” has invalid geometry. Please fix the geometry.",
    "L'entité (1) de “x” a une géométrie non valide. Veuillez réparer la géométrie.",
    "Des géométries invalides ont été trouvées.",
])
def test_invalid_geometry_recognized_in_english_and_french(message):
    """QGIS écrit ce message dans la langue de son interface."""
    assert translate_error(message).invalid_geometry


def test_other_errors_are_not_invalid_geometry():
    assert not translate_error("Could not load source layer").invalid_geometry


def test_overlay_is_read_from_memory(qgis_app, tmp_path):
    """L'intersection relit la superposition pour chaque entité : en mémoire, 3 fois plus vite."""
    parcels = factory.make_parcels(str(tmp_path))          # GeoPackage
    job = build_job("intersection", {"input": factory.memory_parcels(), "overlay": parcels})
    assert job.steps[-1].parameters["OVERLAY"].providerType() == "memory"
