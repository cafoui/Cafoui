"""Tests du cœur attributaire : filtres, sélection, champs, calculs, session de modification."""

import pytest
from qgis.core import QgsFeature, QgsGeometry, QgsRectangle, QgsVectorLayer

from cafoui.core.attributes import (
    FieldEditError,
    add_field,
    build_filter,
    calculate_field,
    check_expression,
    delete_fields,
    discard_edits,
    geometry_shortcuts,
    has_pending_changes,
    invert_selection,
    matching_feature_ids,
    parse_number,
    preview_expression,
    save_edits,
    select_by_expression,
    select_in_rectangle,
    set_before_editing,
    start_editing,
    undo_last,
    validate_field_name,
)
from cafoui.core.csv_xy import guess_params, load_csv_xy
from tests import data_factory as factory


@pytest.fixture
def parcels(qgis_app, tmp_path):
    """Parcelles dans un GeoPackage temporaire (modifiable)."""
    return factory.make_parcels(str(tmp_path))


def names_matching(layer, expression):
    ids = set(matching_feature_ids(layer, expression))
    return sorted(f["nom"] for f in layer.getFeatures() if f.id() in ids)


# ----------------------------------------------------------------------
# Filtres
# ----------------------------------------------------------------------
def field(layer, name):
    return layer.fields().field(name)


def test_build_filter_text_with_apostrophe(parcels):
    expression = build_filter(field(parcels, "nom"), "=", "L'Akpakpa")
    assert expression == "\"nom\" = 'L''Akpakpa'"
    assert names_matching(parcels, expression) == ["L'Akpakpa"]


def test_build_filter_numeric_accepts_french_decimal(parcels):
    expression = build_filter(field(parcels, "valeur"), ">=", "3,0")
    assert names_matching(parcels, expression) == ["100%_bio", "Fidjrossè", "Ganhi"]
    assert build_filter(field(parcels, "code"), "<", "3") == '"code" < 3'
    with pytest.raises(FieldEditError, match="n'est pas un nombre"):
        build_filter(field(parcels, "code"), "<", "trois")


def test_build_filter_contains_escapes_wildcards(parcels):
    # « % » et « _ » sont cherchés tels quels, pas comme jokers.
    assert names_matching(parcels, build_filter(field(parcels, "nom"), "contains", "%_")) == ["100%_bio"]
    # La recherche ignore les majuscules.
    assert names_matching(parcels, build_filter(field(parcels, "nom"), "contains", "AKP")) == ["L'Akpakpa"]
    assert names_matching(parcels, build_filter(field(parcels, "nom"), "starts_with", "fid")) == ["Fidjrossè"]


def test_build_filter_null(parcels):
    start_editing(parcels)
    first = next(parcels.getFeatures())
    parcels.changeAttributeValue(first.id(), parcels.fields().indexOf("nom"), None)
    assert len(matching_feature_ids(parcels, build_filter(field(parcels, "nom"), "is_null"))) == 1
    assert len(matching_feature_ids(parcels, build_filter(field(parcels, "nom"), "is_not_null"))) == 3


def test_parse_number():
    assert parse_number("1 234,5") == 1234.5
    assert parse_number(" 12.25 ") == 12.25


def test_check_expression_errors(parcels):
    check_expression(parcels, '"code" * 2')
    with pytest.raises(FieldEditError, match="incorrecte"):
        check_expression(parcels, '"code" * ')
    with pytest.raises(FieldEditError, match="inconnu"):
        check_expression(parcels, '"absent" + 1')
    with pytest.raises(FieldEditError, match="vide"):
        check_expression(parcels, "   ")


# ----------------------------------------------------------------------
# Sélection
# ----------------------------------------------------------------------
def test_select_by_expression_modes(parcels):
    assert select_by_expression(parcels, '"code" <= 2') == 2
    assert select_by_expression(parcels, '"code" = 4', "add") == 3
    assert select_by_expression(parcels, '"code" = 1', "remove") == 2
    assert select_by_expression(parcels, '"code" >= 3', "intersect") == 1
    assert invert_selection(parcels) == 3


def test_select_in_rectangle(parcels):
    # Rectangle qui touche L'Akpakpa et Ganhi seulement.
    count = select_in_rectangle(parcels, QgsRectangle(435_500, 704_500, 436_050, 706_050))
    assert count == 2
    assert select_in_rectangle(parcels, QgsRectangle(0, 0, 10, 10), "add") == 2


# ----------------------------------------------------------------------
# Champs et session de modification
# ----------------------------------------------------------------------
def test_validate_field_name(parcels, tmp_path):
    validate_field_name(parcels, "surface_ha")
    for bad in ["", "1champ", "superficie é", "nom-commune"]:
        with pytest.raises(FieldEditError):
            validate_field_name(parcels, bad)
    with pytest.raises(FieldEditError, match="existe déjà"):
        validate_field_name(parcels, "NOM")

    shapefile = factory.make_parcels(str(tmp_path), "ESRI Shapefile")
    validate_field_name(shapefile, "surface_ha")  # 10 caractères : accepté
    with pytest.raises(FieldEditError, match="10 caractères"):
        validate_field_name(shapefile, "superficie_ha")


def test_add_field_save_and_reopen(parcels):
    add_field(parcels, "surface", "decimal")
    assert parcels.isEditable() and has_pending_changes(parcels)
    calculate_field(parcels, "surface", "$area / 10000")
    save_edits(parcels)
    assert not parcels.isEditable()

    reopened = QgsVectorLayer(parcels.source(), "copie", "ogr")
    values = {f["nom"]: f["surface"] for f in reopened.getFeatures()}
    # 1 km × 1 km = 100 ha (calcul ellipsoïdal : quelques pour mille d'écart).
    assert values["L'Akpakpa"] == pytest.approx(100, rel=0.005)
    assert values["Ganhi"] == pytest.approx(1, rel=0.005)


def test_discard_edits_restores_file(parcels):
    add_field(parcels, "temp", "integer")
    calculate_field(parcels, "code", '"code" * 100')
    discard_edits(parcels)
    assert not parcels.isEditable()
    assert "temp" not in parcels.fields().names()
    assert sorted(f["code"] for f in parcels.getFeatures()) == [1, 2, 3, 4]


def test_delete_fields(parcels):
    delete_fields(parcels, ["valeur"])
    save_edits(parcels)
    assert parcels.fields().names() == ["fid", "nom", "code"]
    with pytest.raises(FieldEditError, match="inconnu"):
        delete_fields(parcels, ["absent"])


def test_calculate_only_selected_and_undo(parcels):
    select_by_expression(parcels, '"code" = 2')
    result = calculate_field(parcels, "nom", "upper(\"nom\")", only_selected=True)
    assert (result.updated, result.failed) == (1, 0)
    assert sorted(f["nom"] for f in parcels.getFeatures()) == ["100%_bio", "FIDJROSSÈ", "Ganhi", "L'Akpakpa"]
    # Tout le calcul s'annule en une seule étape.
    parcels.undoStack().undo()
    assert "Fidjrossè" in [f["nom"] for f in parcels.getFeatures()]


def test_calculate_reports_conversion_errors(parcels):
    # Du texte dans un champ entier : chaque entité est refusée, sans plantage.
    result = calculate_field(parcels, "code", "'abc'")
    assert result.updated == 0 and result.failed == 4
    assert len(result.first_errors) == 4


def test_preview_and_shortcuts(parcels):
    assert preview_expression(parcels, '"code" * 10') == 10
    select_by_expression(parcels, '"code" = 3')
    assert preview_expression(parcels, '"code" * 10') == 30
    labels = [label for label, _expr in geometry_shortcuts(parcels)]
    assert labels == ["Superficie (m²)", "Superficie (ha)", "Superficie (km²)", "Périmètre (m)"]
    assert [label for label, _ in geometry_shortcuts(factory.memory_points())] == ["Coordonnée X", "Coordonnée Y"]


def test_area_of_geographic_layer_is_in_square_meters(qgis_app):
    # Même pour une couche en degrés (EPSG:4326), $area donne des m².
    layer = QgsVectorLayer("Polygon?crs=EPSG:4326", "carre", "memory")
    feature = QgsFeature()
    feature.setGeometry(QgsGeometry.fromWkt("POLYGON((2 6, 2.01 6, 2.01 6.01, 2 6.01, 2 6))"))
    layer.dataProvider().addFeatures([feature])
    # 0,01° × 0,01° à 6° N ≈ 1 107 m × 1 106 m ≈ 122 ha.
    assert preview_expression(layer, "$area / 10000") == pytest.approx(122.4, rel=0.01)


def test_read_only_layer(qgis_app, tmp_path):
    path = factory.make_csv(str(tmp_path), "p.csv", "nom;x;y\nA;2,4;6,4\n")
    layer = load_csv_xy(guess_params(path)).layer
    with pytest.raises(FieldEditError, match="ne peut pas être modifiée"):
        start_editing(layer)


def test_before_editing_hook_runs_once_per_session(parcels):
    """La fenêtre y met « attendre la fin du dessin de la carte » (QGIS 4.4)."""
    calls = []
    set_before_editing(lambda: calls.append(1))
    try:
        start_editing(parcels)
        start_editing(parcels)          # déjà en modification : pas de second appel
        assert parcels.isEditable() and calls == [1]
        set_before_editing(lambda: (_ for _ in ()).throw(RuntimeError("fenêtre détruite")))
        parcels.rollBack()
        start_editing(parcels)          # une fenêtre détruite n'empêche pas la modification
        assert parcels.isEditable()
    finally:
        set_before_editing(None)
        parcels.rollBack()


def test_discard_edits_after_every_kind_of_change(parcels):
    """Ajouts, suppressions, géométries, champs : tout revient comme dans le fichier."""
    from qgis.core import QgsFeature, QgsGeometry

    before = {f["nom"]: f.geometry().asWkt() for f in parcels.getFeatures()}
    start_editing(parcels)
    first = next(parcels.getFeatures())
    parcels.deleteFeature(first.id())
    second = next(parcels.getFeatures())
    parcels.changeGeometry(second.id(), QgsGeometry.fromWkt("POLYGON((0 0, 1 0, 1 1, 0 0))"))
    new = QgsFeature(parcels.fields())
    new.setAttributes([None, "nouvelle", 9, 0.0])
    parcels.addFeature(new)
    add_field(parcels, "temp", "text")
    delete_fields(parcels, ["valeur"])
    discard_edits(parcels, stop_editing=False)
    assert parcels.isEditable() and not parcels.isModified()
    assert parcels.fields().names() == ["fid", "nom", "code", "valeur"]
    assert {f["nom"]: f.geometry().asWkt() for f in parcels.getFeatures()} == before
    discard_edits(parcels)
    assert not parcels.isEditable()


def test_discard_many_edits_is_fast(qgis_app, tmp_path):
    """Abandonner 20 000 valeurs calculées : instantané (21 s avec rollBack seul)."""
    import time

    from qgis.core import QgsVectorLayer

    from tools.benchmark import make_buildings

    path = make_buildings(str(tmp_path / "b.gpkg"), 20_000)
    layer = QgsVectorLayer(path, "b", "ogr")
    calculate_field(layer, "nom", "'x'")
    start = time.perf_counter()
    discard_edits(layer)
    assert time.perf_counter() - start < 2
    assert "x" not in {f["nom"] for f in layer.getFeatures()}


def test_undo_large_single_step_is_fast(qgis_app, tmp_path):
    """Défaire un gros calcul, seule étape de la session : instantané (30 s sinon)."""
    import time

    from qgis.core import QgsVectorLayer

    from tools.benchmark import make_buildings

    layer = QgsVectorLayer(make_buildings(str(tmp_path / "b.gpkg"), 20_000), "b", "ogr")
    calculate_field(layer, "nom", "'x'")
    start = time.perf_counter()
    assert undo_last(layer)
    assert time.perf_counter() - start < 2
    assert layer.isEditable() and not layer.isModified()
    assert "x" not in {f["nom"] for f in layer.getFeatures()}
    assert not undo_last(layer)            # plus rien à défaire


def test_undo_small_or_later_steps_use_history(parcels):
    calculate_field(parcels, "code", '"code" * 10')
    calculate_field(parcels, "code", '"code" + 1')
    assert undo_last(parcels)               # 2e étape : historique normal
    assert sorted(f["code"] for f in parcels.getFeatures()) == [10, 20, 30, 40]
    assert parcels.undoStack().canRedo()
    assert undo_last(parcels)               # petite étape : historique normal aussi
    assert sorted(f["code"] for f in parcels.getFeatures()) == [1, 2, 3, 4]
    assert parcels.undoStack().canRedo()
