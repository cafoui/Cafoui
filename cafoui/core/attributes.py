"""Données attributaires : filtres, sélection, champs, calculs et session de modification.

Toutes les fonctions agissent sur une couche vecteur (``QgsVectorLayer``) et
ne dépendent que de ``qgis.core`` : elles se testent sans affichage.

Session de modification : les changements (valeurs, champs ajoutés ou
supprimés) vont d'abord dans un « tampon » de la couche. Rien n'est écrit
dans le fichier avant ``save_edits`` ; ``discard_edits`` abandonne tout.
"""

import functools
import re
from dataclasses import dataclass, field

from qgis.core import (
    Qgis,
    QgsDistanceArea,
    QgsExpression,
    QgsExpressionContext,
    QgsExpressionContextUtils,
    QgsFeatureRequest,
    QgsField,
    QgsProject,
    QgsRectangle,
    QgsVectorDataProvider,
    QgsVectorLayer,
)

from cafoui.core.i18n import tr


class FieldEditError(Exception):
    """Erreur liée aux attributs, avec un message en français pour l'utilisateur."""


# ----------------------------------------------------------------------
# Types de champs
# ----------------------------------------------------------------------
@functools.lru_cache(maxsize=None)
def qt_field_types() -> dict:
    """Types Qt des champs ("text", "integer", "decimal", "date"), selon la version de QGIS.

    QGIS 3.38+ attend des ``QMetaType.Type`` ; les versions précédentes,
    des ``QVariant.Type``.
    """
    if Qgis.versionInt() >= 33800:
        from qgis.PyQt.QtCore import QMetaType

        return {
            "text": QMetaType.Type.QString,
            "integer": QMetaType.Type.Int,
            "decimal": QMetaType.Type.Double,
            "date": QMetaType.Type.QDate,
        }
    from qgis.PyQt.QtCore import QVariant

    return {"text": QVariant.String, "integer": QVariant.Int,
            "decimal": QVariant.Double, "date": QVariant.Date}


FIELD_TYPES = ["text", "integer", "decimal", "date"]

# Longueur et précision par défaut de chaque type.
DEFAULT_LENGTH = {"text": 254, "integer": 10, "decimal": 20, "date": 0}
DEFAULT_PRECISION = {"text": 0, "integer": 0, "decimal": 6, "date": 0}

SHAPEFILE_MAX_FIELD_NAME = 10


def field_type_label(type_key: str) -> str:
    labels = {
        "text": tr("Texte"),
        "integer": tr("Nombre entier"),
        "decimal": tr("Nombre décimal"),
        "date": tr("Date"),
    }
    return labels[type_key]


def make_field(name: str, type_key: str, length: int = None, precision: int = None) -> QgsField:
    """Crée la définition d'un champ (sans l'ajouter à une couche)."""
    if type_key not in FIELD_TYPES:
        raise FieldEditError(tr("Type de champ inconnu : {0}").format(type_key))
    length = DEFAULT_LENGTH[type_key] if length is None else length
    precision = DEFAULT_PRECISION[type_key] if precision is None else precision
    return QgsField(name, qt_field_types()[type_key], "", length, precision)


# ----------------------------------------------------------------------
# Capacités de la couche
# ----------------------------------------------------------------------
def _has_capability(layer: QgsVectorLayer, capability) -> bool:
    return bool(layer.dataProvider().capabilities() & capability)


def can_edit_values(layer: QgsVectorLayer) -> bool:
    return _has_capability(layer, QgsVectorDataProvider.Capability.ChangeAttributeValues)


def can_add_fields(layer: QgsVectorLayer) -> bool:
    return _has_capability(layer, QgsVectorDataProvider.Capability.AddAttributes)


def can_delete_fields(layer: QgsVectorLayer) -> bool:
    return _has_capability(layer, QgsVectorDataProvider.Capability.DeleteAttributes)


def is_shapefile(layer: QgsVectorLayer) -> bool:
    return layer.dataProvider().storageType() == "ESRI Shapefile"


# ----------------------------------------------------------------------
# Session de modification
# ----------------------------------------------------------------------
# Fonction appelée juste avant d'ouvrir une session de modification. La fenêtre
# principale y met « attendre la fin du dessin de la carte » : avec QGIS 4.4,
# rouvrir un GeoPackage en écriture pendant que la carte le lit échoue parfois
# en silence (aucune entité lue).
_before_editing = None


def set_before_editing(function) -> None:
    """Enregistre la fonction à appeler avant chaque ouverture de session."""
    global _before_editing
    _before_editing = function


def start_editing(layer: QgsVectorLayer) -> None:
    """Ouvre la session de modification (sans effet si elle l'est déjà)."""
    if layer.isEditable():
        return
    if _before_editing is not None:
        try:
            _before_editing()
        except RuntimeError:  # fenêtre déjà détruite
            pass
    if not can_edit_values(layer):
        raise FieldEditError(
            tr("La couche « {0} » ne peut pas être modifiée (format en lecture seule, "
               "comme un CSV). Exportez-la d'abord en GeoPackage.").format(layer.name())
        )
    if not layer.startEditing():
        raise FieldEditError(
            tr("Impossible de modifier la couche « {0} » (fichier protégé ?).").format(layer.name())
        )


def has_pending_changes(layer: QgsVectorLayer) -> bool:
    return layer.isEditable() and layer.isModified()


def save_edits(layer: QgsVectorLayer, stop_editing: bool = True) -> None:
    """Écrit les modifications dans le fichier ; lève ``FieldEditError`` en cas d'échec."""
    if not layer.isEditable():
        return
    if not layer.commitChanges(stop_editing):
        errors = "\n".join(layer.commitErrors())
        raise FieldEditError(
            tr("Les modifications de « {0} » n'ont pas pu être enregistrées :\n{1}")
            .format(layer.name(), errors)
        )


def discard_edits(layer: QgsVectorLayer, stop_editing: bool = True) -> None:
    """Abandonne toutes les modifications non enregistrées.

    ``layer.rollBack()`` seul rejoue l'historique d'annulation modification par
    modification, et chaque pas recopie toute la liste des modifications : le coût
    croît comme le carré de leur nombre (20 000 valeurs calculées : 21 s ;
    200 000 : plus d'une demi-heure). On vide d'abord l'historique, puis on jette
    le tampon de modifications d'un coup (quelques centièmes de seconde). Rien
    n'ayant été écrit dans le fichier, le résultat est le même.
    """
    if not layer.isEditable():
        return
    layer.undoStack().clear()
    # Toujours supprimer le tampon : rollBack(False) avec un historique vide
    # garderait les modifications. On rouvre la session ensuite si besoin.
    layer.rollBack(True)
    # Les champs ajoutés ou supprimés pendant la session étaient retirés par le
    # rejeu de l'historique : on rafraîchit la liste des champs nous-mêmes.
    layer.updateFields()
    # Idem pour les valeurs : la table attributaire et ses caches se rechargent.
    layer.dataChanged.emit()
    if not stop_editing:
        layer.startEditing()
    layer.triggerRepaint()


# Au-delà, défaire une étape par l'historique de QGIS devient lent : le temps
# croît comme le carré du nombre de valeurs (20 000 : 30 s).
LARGE_EDIT_STEP = 2000


def undo_last(layer: QgsVectorLayer) -> bool:
    """Défait la dernière étape (Ctrl+Z) ; ``False`` s'il n'y a rien à défaire.

    Cas fréquent : un gros calcul est la seule étape de la session. Le défaire
    revient exactement au contenu du fichier : on abandonne alors les
    modifications d'un coup (instantané), au lieu de rejouer l'historique.
    La session reste ouverte ; seul « Refaire » n'est plus possible.
    """
    stack = layer.undoStack()
    if stack is None or not stack.canUndo():
        return False
    command = stack.command(stack.index() - 1)
    if stack.index() == 1 and command is not None and command.childCount() > LARGE_EDIT_STEP:
        discard_edits(layer, stop_editing=False)
    else:
        stack.undo()
    return True


# ----------------------------------------------------------------------
# Expressions
# ----------------------------------------------------------------------
def expression_context(layer: QgsVectorLayer) -> QgsExpressionContext:
    """Contexte d'évaluation (variables globales, du projet et de la couche)."""
    return QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(layer))


def prepare_expression(layer: QgsVectorLayer, text: str):
    """Analyse une expression ; retourne ``(expression, contexte)`` ou lève une erreur."""
    if not text or not text.strip():
        raise FieldEditError(tr("L'expression est vide."))
    expression = QgsExpression(text)
    if expression.hasParserError():
        raise FieldEditError(
            tr("Expression incorrecte : {0}").format(expression.parserErrorString())
        )
    context = expression_context(layer)
    # Calculs de superficie et de longueur sur l'ellipsoïde, en m² et en m.
    project = QgsProject.instance()
    distance_area = QgsDistanceArea()
    distance_area.setSourceCrs(layer.crs(), project.transformContext())
    distance_area.setEllipsoid(project.ellipsoid() if project.ellipsoid() != "NONE" else "EPSG:7030")
    expression.setGeomCalculator(distance_area)
    expression.setDistanceUnits(Qgis.DistanceUnit.Meters)
    expression.setAreaUnits(Qgis.AreaUnit.SquareMeters)
    expression.prepare(context)
    return expression, context


def check_expression(layer: QgsVectorLayer, text: str) -> None:
    """Vérifie qu'une expression est correcte et n'utilise que des champs existants."""
    expression, _context = prepare_expression(layer, text)
    names = set(layer.fields().names())
    unknown = [name for name in expression.referencedColumns()
               if name not in names and name != QgsFeatureRequest.ALL_ATTRIBUTES]
    if unknown:
        raise FieldEditError(tr("Champ inconnu : {0}").format(", ".join(sorted(unknown))))


def preview_expression(layer: QgsVectorLayer, text: str):
    """Évalue l'expression sur la première entité (sélectionnée en priorité).

    Retourne la valeur obtenue, ou ``None`` si la couche est vide.
    """
    check_expression(layer, text)
    expression, context = prepare_expression(layer, text)
    request = QgsFeatureRequest().setLimit(1)
    if layer.selectedFeatureCount():
        request.setFilterFids(layer.selectedFeatureIds()[:1])
    feature = next(layer.getFeatures(request), None)
    if feature is None:
        return None
    context.setFeature(feature)
    value = expression.evaluate(context)
    if expression.hasEvalError():
        raise FieldEditError(tr("Erreur de calcul : {0}").format(expression.evalErrorString()))
    return value


def matching_feature_ids(layer: QgsVectorLayer, text: str) -> list:
    """Identifiants des entités qui vérifient l'expression."""
    check_expression(layer, text)
    expression, context = prepare_expression(layer, text)
    request = QgsFeatureRequest(expression, context)
    if not expression.needsGeometry():
        request.setFlags(QgsFeatureRequest.Flag.NoGeometry)
    return [feature.id() for feature in layer.getFeatures(request)]


# ----------------------------------------------------------------------
# Filtre simple : champ, opérateur, valeur
# ----------------------------------------------------------------------
OPERATORS = ["=", "!=", "<", ">", "<=", ">=", "contains", "starts_with", "is_null", "is_not_null"]
OPERATORS_WITHOUT_VALUE = {"is_null", "is_not_null"}


def operator_label(operator: str) -> str:
    labels = {
        "=": tr("est égal à"),
        "!=": tr("est différent de"),
        "<": tr("est inférieur à"),
        ">": tr("est supérieur à"),
        "<=": tr("est inférieur ou égal à"),
        ">=": tr("est supérieur ou égal à"),
        "contains": tr("contient"),
        "starts_with": tr("commence par"),
        "is_null": tr("est vide"),
        "is_not_null": tr("n'est pas vide"),
    }
    return labels[operator]


def parse_number(text: str) -> float:
    """Lit un nombre saisi à la française (virgule) ou à l'anglaise (point)."""
    cleaned = text.strip().replace(" ", "").replace(" ", "").replace(" ", "")
    try:
        return float(cleaned.replace(",", "."))
    except ValueError:
        raise FieldEditError(tr("« {0} » n'est pas un nombre.").format(text)) from None


def _escape_like(text: str) -> str:
    """Protège les caractères spéciaux de LIKE (% et _) et la barre oblique inverse."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_filter(layer_field: QgsField, operator: str, value: str = "") -> str:
    """Construit une expression QGIS à partir d'un filtre simple.

    Le nom du champ et la valeur sont toujours protégés (guillemets,
    apostrophes) : aucune saisie ne peut casser l'expression.
    """
    if operator not in OPERATORS:
        raise FieldEditError(tr("Opérateur inconnu : {0}").format(operator))
    column = QgsExpression.quotedColumnRef(layer_field.name())
    if operator == "is_null":
        return f"{column} IS NULL"
    if operator == "is_not_null":
        return f"{column} IS NOT NULL"
    if operator == "contains":
        return f"{column} ILIKE {QgsExpression.quotedString('%' + _escape_like(value) + '%')}"
    if operator == "starts_with":
        return f"{column} ILIKE {QgsExpression.quotedString(_escape_like(value) + '%')}"
    if layer_field.isNumeric():
        number = parse_number(value)
        literal = str(int(number)) if number.is_integer() else repr(number)
    else:
        literal = QgsExpression.quotedString(value)
    return f"{column} {operator} {literal}"


# ----------------------------------------------------------------------
# Sélection
# ----------------------------------------------------------------------
SELECT_MODES = {
    "new": Qgis.SelectBehavior.SetSelection,
    "add": Qgis.SelectBehavior.AddToSelection,
    "remove": Qgis.SelectBehavior.RemoveFromSelection,
    "intersect": Qgis.SelectBehavior.IntersectSelection,
}


def select_mode_label(mode: str) -> str:
    labels = {
        "new": tr("Nouvelle sélection"),
        "add": tr("Ajouter à la sélection"),
        "remove": tr("Retirer de la sélection"),
        "intersect": tr("Restreindre la sélection"),
    }
    return labels[mode]


def select_by_expression(layer: QgsVectorLayer, text: str, mode: str = "new") -> int:
    """Sélectionne les entités qui vérifient l'expression ; retourne le nombre sélectionné."""
    ids = matching_feature_ids(layer, text)
    layer.selectByIds(ids, SELECT_MODES[mode])
    return layer.selectedFeatureCount()


def select_in_rectangle(layer: QgsVectorLayer, rectangle: QgsRectangle, mode: str = "new") -> int:
    """Sélectionne les entités qui touchent un rectangle (exprimé dans le SCR de la couche)."""
    request = QgsFeatureRequest().setFilterRect(rectangle)
    request.setFlags(QgsFeatureRequest.Flag.ExactIntersect)
    request.setNoAttributes()
    ids = [feature.id() for feature in layer.getFeatures(request)]
    layer.selectByIds(ids, SELECT_MODES[mode])
    return layer.selectedFeatureCount()


def invert_selection(layer: QgsVectorLayer) -> int:
    layer.invertSelection()
    return layer.selectedFeatureCount()


# ----------------------------------------------------------------------
# Champs
# ----------------------------------------------------------------------
_FIELD_NAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


def validate_field_name(layer: QgsVectorLayer, name: str) -> None:
    """Vérifie qu'un nom de champ est utilisable ; lève ``FieldEditError`` sinon.

    Règles : commence par une lettre, puis lettres sans accent, chiffres et
    « _ » (pour rester lisible par tous les logiciels SIG) ; 10 caractères
    au plus dans un shapefile ; pas de doublon (majuscules comprises).
    """
    name = name.strip()
    if not name:
        raise FieldEditError(tr("Donnez un nom au champ."))
    if not _FIELD_NAME_PATTERN.match(name):
        raise FieldEditError(
            tr("Le nom « {0} » n'est pas valide : il doit commencer par une lettre et ne contenir "
               "que des lettres sans accent, des chiffres et « _ ».").format(name)
        )
    if is_shapefile(layer) and len(name) > SHAPEFILE_MAX_FIELD_NAME:
        raise FieldEditError(
            tr("Dans un shapefile, un nom de champ fait au plus {0} caractères "
               "(« {1} » en fait {2}).").format(SHAPEFILE_MAX_FIELD_NAME, name, len(name))
        )
    if name.lower() in (existing.lower() for existing in layer.fields().names()):
        raise FieldEditError(tr("Le champ « {0} » existe déjà.").format(name))


def add_field(layer: QgsVectorLayer, name: str, type_key: str,
              length: int = None, precision: int = None) -> int:
    """Ajoute un champ (dans la session de modification) ; retourne son indice."""
    name = name.strip()
    validate_field_name(layer, name)
    if not can_add_fields(layer):
        raise FieldEditError(
            tr("On ne peut pas ajouter de champ à la couche « {0} ».").format(layer.name())
        )
    start_editing(layer)
    if not layer.addAttribute(make_field(name, type_key, length, precision)):
        raise FieldEditError(tr("Le champ « {0} » n'a pas pu être ajouté.").format(name))
    return layer.fields().indexOf(name)


def delete_fields(layer: QgsVectorLayer, names: list) -> None:
    """Supprime des champs (dans la session de modification)."""
    if not names:
        return
    if not can_delete_fields(layer):
        raise FieldEditError(
            tr("On ne peut pas supprimer de champ de la couche « {0} ».").format(layer.name())
        )
    indexes = []
    for name in names:
        index = layer.fields().indexOf(name)
        if index < 0:
            raise FieldEditError(tr("Champ inconnu : {0}").format(name))
        indexes.append(index)
    start_editing(layer)
    if not layer.deleteAttributes(indexes):
        raise FieldEditError(tr("Les champs n'ont pas pu être supprimés."))


# ----------------------------------------------------------------------
# Calculatrice de champs
# ----------------------------------------------------------------------
@dataclass
class CalculationResult:
    """Bilan d'un calcul de champ."""

    updated: int = 0
    failed: int = 0
    first_errors: list = field(default_factory=list)


# Raccourcis géométriques proposés par la calculatrice : (clé, expression).
GEOMETRY_SHORTCUTS = {
    "area_m2": "$area",
    "area_ha": "$area / 10000",
    "area_km2": "$area / 1000000",
    "length_m": "$length",
    "length_km": "$length / 1000",
    "perimeter_m": "$perimeter",
    "x": "$x",
    "y": "$y",
}


def geometry_shortcuts(layer: QgsVectorLayer) -> list:
    """Raccourcis adaptés au type de géométrie : liste de ``(libellé, expression)``."""
    geometry_type = layer.geometryType()
    labels = {
        "area_m2": tr("Superficie (m²)"),
        "area_ha": tr("Superficie (ha)"),
        "area_km2": tr("Superficie (km²)"),
        "perimeter_m": tr("Périmètre (m)"),
        "length_m": tr("Longueur (m)"),
        "length_km": tr("Longueur (km)"),
        "x": tr("Coordonnée X"),
        "y": tr("Coordonnée Y"),
    }
    if geometry_type == Qgis.GeometryType.Polygon:
        keys = ["area_m2", "area_ha", "area_km2", "perimeter_m"]
    elif geometry_type == Qgis.GeometryType.Line:
        keys = ["length_m", "length_km"]
    elif geometry_type == Qgis.GeometryType.Point:
        keys = ["x", "y"]
    else:
        keys = []
    return [(labels[key], GEOMETRY_SHORTCUTS[key]) for key in keys]


def calculate_field(layer: QgsVectorLayer, field_name: str, text: str,
                    only_selected: bool = False) -> CalculationResult:
    """Calcule les valeurs d'un champ à partir d'une expression.

    Le calcul se fait dans la session de modification (ouverte si besoin) et
    forme une seule étape d'annulation (Ctrl+Z annule tout le calcul).
    """
    index = layer.fields().indexOf(field_name)
    if index < 0:
        raise FieldEditError(tr("Champ inconnu : {0}").format(field_name))
    check_expression(layer, text)
    start_editing(layer)
    expression, context = prepare_expression(layer, text)
    target = layer.fields().at(index)

    request = QgsFeatureRequest()
    if only_selected:
        request.setFilterFids(layer.selectedFeatureIds())
    if not expression.needsGeometry():
        request.setFlags(QgsFeatureRequest.Flag.NoGeometry)

    result = CalculationResult()
    layer.beginEditCommand(tr("Calculatrice de champs"))
    try:
        for feature in layer.getFeatures(request):
            context.setFeature(feature)
            value = expression.evaluate(context)
            if expression.hasEvalError():
                _record_error(result, feature.id(), expression.evalErrorString())
                continue
            try:
                value = target.convertCompatible(value)
            except ValueError as error:
                _record_error(result, feature.id(), str(error))
                continue
            if layer.changeAttributeValue(feature.id(), index, value):
                result.updated += 1
            else:
                _record_error(result, feature.id(), tr("valeur refusée"))
    except Exception:
        layer.destroyEditCommand()
        raise
    layer.endEditCommand()
    return result


def _record_error(result: CalculationResult, feature_id: int, message: str) -> None:
    result.failed += 1
    if len(result.first_errors) < 5:
        result.first_errors.append(tr("Entité n° {0} : {1}").format(feature_id, message))


def selection_geometry_extent(layer: QgsVectorLayer):
    """Emprise des entités sélectionnées (SCR de la couche), ou ``None``."""
    if not layer.selectedFeatureCount():
        return None
    extent = layer.boundingBoxOfSelected()
    return None if extent.isNull() else extent

