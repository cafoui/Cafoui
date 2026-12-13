"""Tests du module 7a : limites communales du Bénin (données intégrées, recherche, résumé)."""

import pytest
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsFeature,
    QgsGeometry,
    QgsVectorLayer,
)

from cafoui.core import benin
from cafoui.core.benin import BoundariesError
from cafoui.core.geoprocessing import GeoprocessingError, build_job, run_tool
from tests import data_factory as factory
from tests.data_factory import square


# ----------------------------------------------------------------------
# Données
# ----------------------------------------------------------------------
def test_data_integrity(qgis_app):
    assert len(benin.communes()) == 77
    assert benin.departments() == ("Alibori", "Atacora", "Atlantique", "Borgou", "Collines",
                                   "Couffo", "Donga", "Littoral", "Mono", "Ouémé", "Plateau",
                                   "Zou")
    per_department = {}
    for commune in benin.communes():
        per_department[commune.department] = per_department.get(commune.department, 0) + 1
    assert per_department == {"Alibori": 6, "Atacora": 9, "Atlantique": 8, "Borgou": 8,
                              "Collines": 6, "Couffo": 6, "Donga": 4, "Littoral": 1, "Mono": 6,
                              "Ouémé": 9, "Plateau": 5, "Zou": 9}
    for level in benin.LEVELS:
        layer = benin.load_boundaries(level)
        assert layer.crs().authid() == "EPSG:32631"
        assert layer.readOnly()
        assert all(f.geometry().isGeosValid() for f in layer.getFeatures())


def test_departments_match_communes(qgis_app):
    """Les départements sont la fusion exacte de leurs communes."""
    communes = benin.load_boundaries(benin.COMMUNES_LAYER)
    departments = benin.load_boundaries(benin.DEPARTMENTS_LAYER)
    total_communes = sum(f.geometry().area() for f in communes.getFeatures())
    total_departments = sum(f.geometry().area() for f in departments.getFeatures())
    assert total_departments == pytest.approx(total_communes, rel=1e-6)
    # Superficie du Bénin : environ 114 760 km².
    assert total_communes / 1e6 == pytest.approx(114_760, rel=0.03)


def test_layer_title_style_and_credit(qgis_app):
    layer = benin.load_boundaries(benin.COMMUNES_LAYER)
    assert layer.name() == "Communes du Bénin"
    assert layer.labelsEnabled() and layer.labeling().settings().fieldName == "nom"
    assert layer.customProperty(benin.BOUNDARIES_PROPERTY) == "communes"
    assert "geoBoundaries" in layer.customProperty("cafoui/attribution")
    with pytest.raises(BoundariesError):
        benin.load_boundaries("arrondissements")


# ----------------------------------------------------------------------
# Recherche
# ----------------------------------------------------------------------
@pytest.mark.parametrize("text, expected", [
    ("Sèmè-Podji", "seme podji"),
    ("N'Dali", "n dali"),
    ("  SÔ-AVA ", "so ava"),
    ("", ""),
])
def test_normalize(text, expected):
    assert benin.normalize(text) == expected


def test_find_communes(qgis_app):
    names = lambda query: [c.name for c in benin.find_communes(query)]  # noqa: E731
    assert names("seme kpodji") == ["Sèmè-Podji"]       # ancien nom de la source
    assert names("abomey") == ["Abomey", "Abomey-Calavi"]   # exact d'abord
    assert names("ze") == ["Zè"]
    assert "Za-Kpota" in names("kpota")
    assert names("") == []
    assert names("xyz") == []
    assert len(benin.find_communes("a", limit=5)) == 5


def test_resolve_commune(qgis_app):
    commune = benin.resolve_commune("bembereke")
    assert (commune.name, commune.department) == ("Bembèrèkè", "Borgou")
    with pytest.raises(BoundariesError, match="Vouliez-vous dire : Djougou"):
        benin.resolve_commune("Djugou")
    with pytest.raises(BoundariesError, match="Commune inconnue"):
        benin.resolve_commune("Paris")


def test_commune_geometry_and_layer(qgis_app):
    cotonou = benin.commune_geometry("cotonou")
    assert cotonou.area() / 1e6 == pytest.approx(79, rel=0.05)  # environ 79 km²
    in_degrees = benin.commune_geometry("Cotonou", QgsCoordinateReferenceSystem("EPSG:4326"))
    center = in_degrees.centroid().asPoint()
    assert 2.3 < center.x() < 2.5 and 6.3 < center.y() < 6.45
    layer = benin.commune_layer("djougou")
    assert layer.name() == "Commune de Djougou" and layer.featureCount() == 1
    assert next(layer.getFeatures())["departement"] == "Donga"


# ----------------------------------------------------------------------
# Résumé par commune
# ----------------------------------------------------------------------
def _row(table, name):
    return next(row for row in table[1] if row[0] == name)


def test_summary_of_points(qgis_app):
    points = factory.memory_points()   # Cotonou, Porto-Novo, Parakou ; champ « rang »
    result = run_tool("by_commune", {"input": points, "field": "rang"})
    assert result.feature_count == 77
    headers, rows = result.table
    assert headers == ["Commune", "Département", "Nombre", "Somme de rang"]
    assert _row(result.table, "Parakou") == ["Parakou", "Borgou", 1, 3.0]
    assert _row(result.table, "Abomey") == ["Abomey", "Zou", 0, 0.0]   # 0, pas vide
    assert [row[2] for row in rows[:3]] == [1, 1, 1]                    # tri décroissant
    assert result.layer.fields().names() == ["nom", "departement", "nombre", "somme"]
    assert result.layer.name() == "villes — résumé par commune"


def test_summary_of_polygons_and_lines(qgis_app):
    parcels = factory.memory_parcels()   # 4 carrés dans Cotonou : 1,3 ha au total
    result = run_tool("by_commune", {"input": parcels, "field": "valeur"})
    assert result.table[0] == ["Commune", "Département", "Surface (ha)", "Nombre d'entités"]
    assert _row(result.table, "Cotonou")[2:] == [pytest.approx(130.0, abs=0.01), 4]
    assert any("n'est pas additionné" in note for note in result.notes)

    lines = QgsVectorLayer("LineString?crs=EPSG:32631", "route", "memory")
    feature = QgsFeature()
    feature.setGeometry(QgsGeometry.fromWkt("LINESTRING(430000 705000, 433000 705000)"))
    lines.dataProvider().addFeature(feature)
    result = run_tool("by_commune", {"input": lines})
    total = sum(row[2] for row in result.table[1])
    assert total == pytest.approx(3.0, abs=0.001)          # 3 km répartis entre communes


def test_summary_errors(qgis_app):
    points = factory.memory_points()
    with pytest.raises(GeoprocessingError, match="Champ inconnu"):
        build_job("by_commune", {"input": points, "field": "population"})
    with pytest.raises(GeoprocessingError, match="numérique"):
        build_job("by_commune", {"input": points, "field": "nom"})
    table = QgsVectorLayer("None", "table", "memory")
    with pytest.raises(GeoprocessingError, match="pas de géométrie"):
        build_job("by_commune", {"input": table})


def test_summary_only_selected(qgis_app):
    parcels = factory.memory_polygons([(square(434_000, 703_000, 100), ["a"]),
                                       (square(434_500, 703_000, 100), ["b"])])
    parcels.selectByIds([next(parcels.getFeatures()).id()])
    result = run_tool("by_commune", {"input": parcels}, only_selected=True)
    assert _row(result.table, "Cotonou")[2:] == [pytest.approx(1.0), 1]


def test_summary_is_a_choropleth(qgis_app):
    result = run_tool("by_commune", {"input": factory.memory_points()})
    renderer = result.layer.renderer()
    assert renderer.type() == "graduatedSymbol"
    assert renderer.classAttribute() == "nombre"
    assert renderer.ranges()


def test_summary_steps_stay_fast_on_large_layers(qgis_app):
    """Garde-fous de performance (mesures : tools/benchmark.py, 50 000 bâtiments).

    - communes copiées en mémoire : l'intersection les relit pour chaque entité
      (4,1 s depuis le fichier, 1,3 s en mémoire) ;
    - géométries retirées avant l'agrégation, qui sinon les fusionne pour rien
      (3,0 s au lieu de 0,3 s).
    """
    job = build_job("by_commune", {"input": factory.memory_parcels()})
    ids = [step.algorithm_id for step in job.steps]
    assert ids.index("native:dropgeometries") < ids.index("native:aggregate")
    intersection = job.steps[ids.index("native:intersection")]
    assert intersection.parameters["OVERLAY"].providerType() == "memory"
