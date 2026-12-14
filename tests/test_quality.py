"""Tests de la vérification des données (module 19)."""

import pytest
from qgis.core import QgsFeature, QgsField, QgsGeometry, QgsVectorLayer

from cafoui.core.attributes import qt_field_types
from cafoui.core.geoprocessing import TEMPORARY_RESULT_PROPERTY
from cafoui.core.quality import (
    QualityError,
    check_layer,
    geos_reason,
    guess_label_field,
    issues_layer,
    repair_layer,
    summary,
)

# Bloc de 4 parcelles de 100 m × 100 m, avec :
# - P-2 décalée de 1 m vers la gauche : chevauchement de 100 m² avec P-1 ;
# - un vide de 2 m × 50 m entre P-4 et P-4b, fermé en haut par P-8 ;
# - P-5 en « nœud papillon » (invalide), P-6 doublon de P-1, P-7 sans géométrie.
PARCELS = [
    ("P-1", "POLYGON((0 0,100 0,100 100,0 100,0 0))"),
    ("P-2", "POLYGON((99 0,199 0,199 100,99 100,99 0))"),
    ("P-3", "POLYGON((0 100,100 100,100 200,0 200,0 100))"),
    ("P-4", "POLYGON((100 100,200 100,200 150,102 150,102 200,100 200,100 100))"),
    ("P-4b", "POLYGON((104 150,200 150,200 200,104 200,104 150))"),
    ("P-5", "POLYGON((300 0,400 100,400 0,300 100,300 0))"),
    ("P-6", "POLYGON((0 0,0 100,100 100,100 0,0 0))"),
    ("P-7", None),
    ("P-8", "POLYGON((0 200,200 200,200 210,0 210,0 200))"),   # ferme le vide par le haut
]


def make_layer(rows=PARCELS, crs="EPSG:32631"):
    types = qt_field_types()
    layer = QgsVectorLayer(f"Polygon?crs={crs}", "parcelles", "memory")
    layer.dataProvider().addAttributes([QgsField("numero", types["text"])])
    layer.updateFields()
    features = []
    for number, wkt in rows:
        feature = QgsFeature(layer.fields())
        feature.setAttributes([number])
        if wkt:
            feature.setGeometry(QgsGeometry.fromWkt(wkt))
        features.append(feature)
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()
    return layer


def by_kind(issues, kind):
    return [issue for issue in issues if issue.kind == kind]


def test_geos_reason():
    assert geos_reason("Self-intersection") == "le contour se croise lui-même"
    assert geos_reason("Ring Self-intersection") == "un anneau se recoupe lui-même"
    assert geos_reason("Auto-intersection") == "le contour se croise lui-même"   # QGIS en français
    assert geos_reason("Anneau non fermé, pas fermé") == "un anneau n'est pas fermé"
    assert geos_reason("Something new") == "Something new"


def test_check_layer(qgis_app):
    layer = make_layer()
    assert guess_label_field(layer) == "numero"
    issues = check_layer(layer)
    assert [i.kind for i in issues][:3] == ["invalid", "empty", "duplicate"]

    invalid = by_kind(issues, "invalid")
    assert len(invalid) == 1 and invalid[0].features == ["P-5"]
    assert invalid[0].detail == "le contour se croise lui-même"
    assert invalid[0].point.x() == pytest.approx(350) and invalid[0].point.y() == pytest.approx(50)
    assert by_kind(issues, "empty")[0].features == ["P-7"]
    duplicate = by_kind(issues, "duplicate")
    assert len(duplicate) == 1 and duplicate[0].features == ["P-1", "P-6"]

    overlaps = by_kind(issues, "overlap")
    # P-1/P-2 et P-6/P-2 (P-6 est le doublon de P-1) ; jamais P-1/P-6.
    assert sorted(tuple(o.features) for o in overlaps) == [("P-1", "P-2"), ("P-2", "P-6")]
    assert overlaps[0].geometry.area() == pytest.approx(100)
    assert overlaps[0].detail == "Surface commune : 100,00 m²"

    gaps = by_kind(issues, "gap")
    assert len(gaps) == 1 and gaps[0].geometry.area() == pytest.approx(100)
    assert gaps[0].geometry.boundingBox().xMinimum() == pytest.approx(102)
    # Un seuil plus petit que le trou : il passe pour voulu.
    assert not by_kind(check_layer(layer, ("gap",), max_gap_area=50), "gap")
    assert summary(issues).startswith("6 anomalie(s) : 1 × géométrie invalide, 1 × géométrie vide")
    assert summary([]) == "Aucune anomalie."


def test_check_layer_in_degrees(qgis_app):
    """En EPSG:4326, les surfaces sont calculées en mètres (UTM 31N)."""
    from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsProject

    transform = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:32631"),
                                       QgsCoordinateReferenceSystem("EPSG:4326"),
                                       QgsProject.instance())
    rows = []
    for number, wkt in PARCELS[:2]:
        geometry = QgsGeometry.fromWkt(wkt)
        geometry.translate(430_000, 705_000)
        geometry.transform(transform)
        rows.append((number, geometry.asWkt(9)))
    issues = check_layer(make_layer(rows, "EPSG:4326"), ("overlap",))
    assert len(issues) == 1
    assert issues[0].detail in ("Surface commune : 99,99 m²", "Surface commune : 100,00 m²")
    assert issues[0].point.x() < 10       # lieu rendu en degrés


def test_check_errors_and_points_layer(qgis_app):
    with pytest.raises(QualityError):
        check_layer(None)
    with pytest.raises(QualityError, match="inconnue"):
        check_layer(make_layer(), ("bidon",))
    layer = make_layer()
    issues = check_layer(layer, ("invalid", "empty", "duplicate"))
    points = issues_layer(issues, layer.crs(), "Anomalies")
    assert points.featureCount() == 2          # la géométrie vide n'a pas de lieu
    assert {f["type"] for f in points.getFeatures()} == {"Géométrie invalide", "Doublon"}


def test_points_and_lines_skip_polygon_checks(qgis_app):
    layer = QgsVectorLayer("Point?crs=EPSG:32631", "forages", "memory")
    for wkt in ("POINT(1 1)", "POINT(1 1)", "POINT(5 5)"):
        feature = QgsFeature()
        feature.setGeometry(QgsGeometry.fromWkt(wkt))
        layer.dataProvider().addFeature(feature)
    issues = check_layer(layer)
    assert [i.kind for i in issues] == ["duplicate"]
    assert issues[0].features == ["#1", "#2"]


def test_repair_layer(qgis_app):
    layer = make_layer()
    repaired, report = repair_layer(layer)
    assert report.total == 9 and report.repaired == 1
    assert report.removed_empty == 1 and report.removed_duplicates == 1
    assert repaired.featureCount() == 7
    assert repaired.customProperty(TEMPORARY_RESULT_PROPERTY)
    assert repaired.name() == "parcelles (réparée)"
    assert not check_layer(repaired, ("invalid", "empty", "duplicate"))
    bow_tie = next(f for f in repaired.getFeatures() if f["numero"] == "P-5")
    assert bow_tie.geometry().area() == pytest.approx(5000)    # deux triangles gardés
    assert layer.featureCount() == 9                            # l'original n'a pas bougé
    assert "1 réparée(s)" in report.text()
