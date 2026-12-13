"""Édition des géométries, partie cœur (module 12)."""

import pytest
from qgis.core import QgsGeometry, QgsPointXY, QgsVectorLayer
from qgis.PyQt.QtCore import QDate

from cafoui.core.digitizing import (
    DigitizingError,
    add_drawn_feature,
    check_drawable,
    delete_selected,
    editable_fields,
    find_feature,
    find_vertex,
    geometry_kind,
    move_feature,
    move_vertex,
    parse_value,
    set_snapping,
    snapping_enabled,
)
from cafoui.core.new_layer import FieldSpec, create_layer
from tests import data_factory as factory

SQUARE = "POLYGON((431000 705000, 431020 705000, 431020 705020, 431000 705020, 431000 705000))"


@pytest.fixture
def plots(qgis_app, tmp_path):
    source = create_layer(str(tmp_path / "lots.gpkg"), "polygon",
                          [FieldSpec("nom"), FieldSpec("niveaux", "integer"),
                           FieldSpec("surface", "decimal"), FieldSpec("releve", "date")])
    return QgsVectorLayer(source, "lots", "ogr")


def test_fields_to_fill(plots):
    assert [f.name() for f in editable_fields(plots)] == ["nom", "niveaux", "surface", "releve"]
    assert geometry_kind(plots) == "polygon"


def test_parse_values(plots):
    fields = {f.name(): f for f in plots.fields()}
    assert parse_value(fields["nom"], "  Lot 12 ") == "Lot 12"
    assert parse_value(fields["nom"], "   ") is None
    assert parse_value(fields["niveaux"], "3") == 3
    assert parse_value(fields["surface"], "1 250,75") == pytest.approx(1250.75)
    assert parse_value(fields["releve"], "13/12/2026") == QDate(2026, 12, 13)
    assert parse_value(fields["releve"], "2026-12-13") == QDate(2026, 12, 13)
    with pytest.raises(DigitizingError, match="pas un nombre"):
        parse_value(fields["surface"], "beaucoup")
    with pytest.raises(DigitizingError, match="entier"):
        parse_value(fields["niveaux"], "2,5")
    with pytest.raises(DigitizingError, match="pas une date"):
        parse_value(fields["releve"], "hier")


def test_add_drawn_feature_then_undo_and_save(plots):
    feature = add_drawn_feature(plots, QgsGeometry.fromWkt(SQUARE),
                                {"nom": "Lot 1", "niveaux": 2})
    assert plots.isEditable() and plots.featureCount() == 1
    assert feature["nom"] == "Lot 1"
    plots.undoStack().undo()                       # une seule étape d'annulation
    assert plots.featureCount() == 0
    plots.undoStack().redo()
    assert plots.commitChanges()
    saved = list(QgsVectorLayer(plots.source(), "copie", "ogr").getFeatures())
    assert [(f["nom"], f["niveaux"], round(f.geometry().area())) for f in saved] == \
        [("Lot 1", 2, 400)]


def test_drawn_feature_checks(plots):
    with pytest.raises(DigitizingError, match="ne correspond pas"):
        add_drawn_feature(plots, QgsGeometry.fromWkt("POINT(431000 705000)"))
    with pytest.raises(DigitizingError, match="vide"):
        add_drawn_feature(plots, QgsGeometry())
    with pytest.raises(DigitizingError, match="se recoupe"):
        add_drawn_feature(plots, QgsGeometry.fromWkt(
            "POLYGON((0 0, 10 10, 10 0, 0 10, 0 0))"))        # nœud papillon
    with pytest.raises(DigitizingError, match="Champ inconnu"):
        add_drawn_feature(plots, QgsGeometry.fromWkt(SQUARE), {"absent": 1})
    assert plots.featureCount() == 0 and not plots.undoStack().canUndo()


def test_cannot_draw_in_read_only_or_non_spatial_layers(qgis_app, tmp_path):
    with pytest.raises(DigitizingError, match="couche vecteur"):
        check_drawable(None)
    table = QgsVectorLayer("None?field=nom:string", "table", "memory")
    with pytest.raises(DigitizingError, match="pas de géométrie"):
        check_drawable(table)
    csv = factory.make_csv(str(tmp_path), "p.csv", "nom;x;y\nA;2,4;6,4\n")
    from cafoui.core.csv_xy import guess_params, load_csv_xy

    layer = load_csv_xy(guess_params(csv)).layer
    assert layer.isValid()
    with pytest.raises(DigitizingError, match="ne peut pas être modifiée"):
        check_drawable(layer)


# ----------------------------------------------------------------------
# 12c : modifier (sommets, déplacement, suppression)
# ----------------------------------------------------------------------
def two_plots(plots):
    add_drawn_feature(plots, QgsGeometry.fromWkt(SQUARE), {"nom": "A"})
    far = QgsGeometry.fromWkt(SQUARE)
    far.translate(100, 0)
    add_drawn_feature(plots, far, {"nom": "B"})
    return {f["nom"]: f.id() for f in plots.getFeatures()}


def test_find_vertex_and_feature(plots):
    ids = two_plots(plots)
    fid, vertex, position = find_vertex(plots, QgsPointXY(431019, 705021), 3)
    assert fid == ids["A"] and (position.x(), position.y()) == (431020, 705020)
    assert vertex == 2
    assert find_vertex(plots, QgsPointXY(431050, 705050), 3) is None
    assert find_feature(plots, QgsPointXY(431110, 705010), 1) == ids["B"]    # à l'intérieur
    assert find_feature(plots, QgsPointXY(431022, 705010), 3) == ids["A"]    # tout près du bord
    assert find_feature(plots, QgsPointXY(431060, 705010), 3) is None


def test_move_vertex_and_feature_with_undo(plots):
    ids = two_plots(plots)
    move_vertex(plots, ids["A"], 2, QgsPointXY(431040, 705040))
    assert plots.getFeature(ids["A"]).geometry().area() == pytest.approx(800)
    move_feature(plots, ids["B"], -10, 5)
    box = plots.getFeature(ids["B"]).geometry().boundingBox()
    assert (box.xMinimum(), box.yMinimum()) == (431090, 705005)
    plots.undoStack().undo()
    plots.undoStack().undo()
    assert plots.getFeature(ids["A"]).geometry().area() == pytest.approx(400)
    assert plots.getFeature(ids["B"]).geometry().boundingBox().xMinimum() == 431100


def test_move_vertex_refuses_self_intersection(plots):
    ids = two_plots(plots)
    with pytest.raises(DigitizingError, match="recouperait"):
        # Le coin (431020, 705020) passe de l'autre côté : le carré se croise (« nœud papillon »).
        move_vertex(plots, ids["A"], 2, QgsPointXY(430990, 704990 + 40))
    assert plots.getFeature(ids["A"]).geometry().area() == pytest.approx(400)
    assert plots.undoStack().count() == 2               # aucune étape ajoutée


def test_delete_selected(plots):
    ids = two_plots(plots)
    with pytest.raises(DigitizingError, match="Aucune entité sélectionnée"):
        delete_selected(plots)
    plots.selectByIds([ids["A"]])
    assert delete_selected(plots) == 1
    assert [f["nom"] for f in plots.getFeatures()] == ["B"]
    plots.undoStack().undo()
    assert plots.featureCount() == 2


def test_snapping_setting(qgis_app):
    from qgis.core import Qgis, QgsProject

    project = QgsProject()
    set_snapping(project, True)
    config = project.snappingConfig()
    assert snapping_enabled(project) and config.mode() == Qgis.SnappingMode.AllLayers
    assert config.tolerance() == 12
    set_snapping(project, False)
    assert not snapping_enabled(project)
