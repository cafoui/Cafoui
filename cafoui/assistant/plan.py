"""Plans de Kpanlingan : catalogue des opérations, lecture, vérification et description.

Kpanlingan ne manipule jamais les données lui-même. Il répond par un **plan** :
une suite d'étapes prises dans un catalogue fermé (``OPERATIONS``). Cafoui
vérifie chaque étape (couches, champs, expressions), la décrit en français,
puis l'exécute seulement quand l'utilisateur le demande.

Une étape désigne une couche par son nom exact, ou par ``@N`` pour « le
résultat de l'étape N » (ex. ``@1``).
"""

import json
from dataclasses import dataclass, field

from qgis.core import Qgis, QgsCoordinateReferenceSystem, QgsMapLayer
from qgis.PyQt.QtGui import QColor

from cafoui.core.attributes import FIELD_TYPES, SELECT_MODES, FieldEditError, check_expression
from cafoui.core.benin import LEVELS as BOUNDARY_LEVELS
from cafoui.core.benin import BoundariesError, resolve_commune
from cafoui.core.flood import is_flood_layer
from cafoui.core.formatting import format_number
from cafoui.core.i18n import tr
from cafoui.core.osm import DEFAULT_THEMES as OSM_DEFAULT_THEMES
from cafoui.core.osm import THEMES as OSM_THEMES
from cafoui.core.osm import theme_title
from cafoui.core.symbology import CLASS_METHODS, COLOR_RAMPS, MAX_CLASSES, MIN_CLASSES


@dataclass(frozen=True)
class Operation:
    """Une opération du catalogue."""

    key: str
    arguments: tuple          # arguments utiles
    required: tuple           # arguments obligatoires
    produces_layer: bool = False
    accepts_raster: bool = False
    formats: tuple = ()       # formats d'export admis


# Formats d'export.
LAYER_FORMATS = ("gpkg", "shp", "geojson", "gpx", "kml")
LAYOUT_FORMATS = ("pdf", "png")

OPERATIONS = {
    op.key: op for op in [
        Operation("select", ("layer", "expression", "selection_mode"), ("layer", "expression")),
        Operation("select_location", ("layer", "overlay", "method", "distance",
                                      "selection_mode"), ("layer", "overlay", "method")),
        Operation("buffer", ("layer", "distance", "merge", "only_selected"), ("layer", "distance"),
                  produces_layer=True),
        Operation("intersection", ("layer", "overlay", "only_selected"), ("layer", "overlay"),
                  produces_layer=True),
        Operation("clip", ("layer", "overlay", "only_selected"), ("layer", "overlay"),
                  produces_layer=True),
        Operation("union", ("layer", "overlay", "only_selected"), ("layer", "overlay"),
                  produces_layer=True),
        Operation("dissolve", ("layer", "fields", "only_selected"), ("layer",),
                  produces_layer=True),
        Operation("reproject", ("layer", "crs", "only_selected"), ("layer", "crs"),
                  produces_layer=True),
        Operation("statistics", ("layer", "expression", "category_field", "only_selected"),
                  ("layer", "expression")),
        Operation("calculate_field",
                  ("layer", "field", "field_type", "expression", "only_selected"),
                  ("layer", "field", "expression")),
        Operation("by_commune", ("layer", "field", "only_selected"), ("layer",),
                  produces_layer=True),
        Operation("boundaries", ("level",), ("level",), produces_layer=True),
        Operation("commune", ("commune",), ("commune",), produces_layer=True),
        Operation("overlaps", ("layer",), ("layer",)),
        Operation("check_layer", ("layer",), ("layer",)),
        Operation("repair", ("layer",), ("layer",), produces_layer=True),
        Operation("zonal_statistics", ("layer", "overlay", "only_selected"), ("layer", "overlay"),
                  produces_layer=True, accepts_raster=True),
        Operation("clip_raster", ("layer", "overlay", "commune", "only_selected"), ("layer",),
                  produces_layer=True, accepts_raster=True),
        Operation("flood_zones", ("layer", "overlay", "method"), ("layer", "overlay"),
                  produces_layer=True, accepts_raster=True),
        Operation("exposure", ("layer", "overlay"), ("layer", "overlay"),
                  produces_layer=True, accepts_raster=True),
        Operation("contours", ("layer", "distance"), ("layer", "distance"),
                  produces_layer=True, accepts_raster=True),
        Operation("slope", ("layer", "method"), ("layer",), produces_layer=True,
                  accepts_raster=True),
        Operation("hillshade", ("layer",), ("layer",), produces_layer=True, accepts_raster=True),
        Operation("aspect", ("layer",), ("layer",), produces_layer=True, accepts_raster=True),
        Operation("streams", ("layer", "distance"), ("layer",), produces_layer=True,
                  accepts_raster=True),
        Operation("watershed", ("layer", "overlay", "distance", "only_selected"), ("layer",),
                  produces_layer=True, accepts_raster=True),
        Operation("service_areas", ("layer", "roads", "thresholds", "method", "only_selected"),
                  ("layer", "roads"), produces_layer=True),
        Operation("nearest_service", ("layer", "overlay", "roads", "method", "distance", "field",
                                      "only_selected"), ("layer", "overlay", "roads"),
                  produces_layer=True),
        Operation("osm_extract", ("themes", "commune", "overlay", "only_selected"), (),
                  produces_layer=True),
        Operation("style", ("layer", "style_mode", "field", "method", "classes", "ramp", "color"),
                  ("layer", "style_mode"), accepts_raster=True),
        Operation("labels", ("layer", "field"), ("layer",)),
        Operation("zoom", ("layer",), ("layer",), accepts_raster=True),
        Operation("export_layer", ("layer", "format", "only_selected"), ("layer", "format"),
                  formats=LAYER_FORMATS),
        Operation("layout", ("title", "layer", "format", "grid"), ("format",), accepts_raster=True,
                  formats=LAYOUT_FORMATS),
    ]
}

# Opérations qui passent par les outils de géotraitement (module 4).
GEOPROCESSING_OPERATIONS = ("buffer", "intersection", "clip", "union", "dissolve", "reproject",
                            "by_commune")


# ----------------------------------------------------------------------
# Schéma JSON imposé à la réponse de l'IA
# ----------------------------------------------------------------------
def _nullable(json_type: str) -> dict:
    return {"anyOf": [{"type": json_type}, {"type": "null"}]}


_STEP_PROPERTIES = {
    "operation": {"type": "string", "enum": list(OPERATIONS)},
    "explanation": {"type": "string"},
    "layer": _nullable("string"),
    "overlay": _nullable("string"),
    "distance": _nullable("number"),
    "merge": {"type": "boolean"},
    "expression": _nullable("string"),
    "selection_mode": _nullable("string"),
    "field": _nullable("string"),
    "field_type": _nullable("string"),
    "category_field": _nullable("string"),
    "fields": {"type": "array", "items": {"type": "string"}},
    "crs": _nullable("string"),
    "title": _nullable("string"),
    "format": _nullable("string"),
    "only_selected": {"type": "boolean"},
    "commune": _nullable("string"),
    "level": _nullable("string"),
    "style_mode": _nullable("string"),
    "method": _nullable("string"),
    "classes": _nullable("integer"),
    "ramp": _nullable("string"),
    "color": _nullable("string"),
    "grid": {"type": "boolean"},
    "roads": _nullable("string"),
    "thresholds": {"type": "array", "items": {"type": "number"}},
    "themes": {"type": "array", "items": {"type": "string", "enum": list(OSM_THEMES)}},
}

# Méthodes de l'opération « flood_zones » (voir core/flood.py).
FLOOD_METHODS = ("distance", "flow")

# Coût des trajets (service_areas, nearest_service) et seuils par défaut, en km ou en minutes.
ACCESS_METHODS = ("distance", "time")
DEFAULT_ACCESS_THRESHOLDS = {"distance": (1.0, 2.0, 5.0), "time": (10.0, 20.0, 30.0)}

# Représentations possibles pour l'opération « style ».
STYLE_MODES = ("single", "categories", "classes", "raster")

RESPONSE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["kind", "message", "steps"],
    "properties": {
        "kind": {"type": "string", "enum": ["plan", "question", "impossible"]},
        "message": {"type": "string"},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": list(_STEP_PROPERTIES),
                "properties": _STEP_PROPERTIES,
            },
        },
    },
}


# ----------------------------------------------------------------------
# Plan et étapes
# ----------------------------------------------------------------------
PENDING, RUNNING, DONE, FAILED, SKIPPED = "pending", "running", "done", "failed", "skipped"


class PlanFormatError(Exception):
    """La réponse de l'IA n'est pas un plan lisible."""


@dataclass
class Step:
    number: int
    operation: str
    arguments: dict
    explanation: str = ""
    error: str = ""
    status: str = PENDING

    @property
    def spec(self) -> Operation:
        return OPERATIONS[self.operation]

    def is_valid(self) -> bool:
        return not self.error


@dataclass
class Plan:
    kind: str                 # "plan", "question" ou "impossible"
    message: str
    steps: list = field(default_factory=list)

    def errors(self) -> list:
        return [(step.number, step.error) for step in self.steps if step.error]

    def is_executable(self) -> bool:
        return self.kind == "plan" and bool(self.steps) and not self.errors()


def _clean(value):
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def parse_plan(text: str) -> Plan:
    """Lit la réponse JSON de l'IA."""
    try:
        data = json.loads(text)
        kind = data["kind"]
        message = str(data.get("message", "")).strip()
        raw_steps = data.get("steps") or []
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise PlanFormatError(tr("Réponse illisible de Kpanlingan ({0}).").format(error)) from error
    if kind not in ("plan", "question", "impossible"):
        raise PlanFormatError(tr("Réponse inattendue de Kpanlingan : « {0} ».").format(kind))
    steps = []
    for number, raw in enumerate(raw_steps if kind == "plan" else [], start=1):
        operation = raw.get("operation") if isinstance(raw, dict) else None
        if operation not in OPERATIONS:
            raise PlanFormatError(tr("Opération inconnue dans la réponse : {0}.").format(operation))
        spec = OPERATIONS[operation]
        arguments = {}
        for name in spec.arguments:
            value = _clean(raw.get(name))
            if name == "fields":
                value = [str(v).strip() for v in (value or []) if str(v).strip()]
            if name == "themes":
                value = [str(v).strip() for v in (value or []) if str(v).strip()]
            if name == "thresholds":
                value = list(value) if isinstance(value, (list, tuple)) else []
            # Attention : en Python, 0 == False ; une distance 0 doit rester visible.
            if value is not None and value is not False and value != []:
                arguments[name] = value
        steps.append(Step(number, operation, arguments, str(raw.get("explanation") or "").strip()))
    return Plan(kind, message, steps)


# ----------------------------------------------------------------------
# Références de couches
# ----------------------------------------------------------------------
def step_reference(value: str):
    """``"@3"`` → 3 ; autre chose → ``None``."""
    if isinstance(value, str) and value.startswith("@") and value[1:].isdigit():
        return int(value[1:])
    return None


def find_layer(project, name: str):
    """La couche de ce nom ; erreur en français si elle est absente ou ambiguë."""
    layers = project.mapLayersByName(name)
    if not layers:
        raise ValueError(tr("Couche inconnue : « {0} ».").format(name))
    if len(layers) > 1:
        raise ValueError(tr("Plusieurs couches s'appellent « {0} ».").format(name))
    return layers[0]


def _check_reference(plan: Plan, step: Step, value: str, project):
    """Vérifie une référence de couche ; retourne la couche du projet, ou ``None`` pour ``@N``."""
    number = step_reference(value)
    if number is not None:
        if not 1 <= number < step.number:
            raise ValueError(tr("« {0} » ne désigne pas une étape précédente.").format(value))
        if not plan.steps[number - 1].spec.produces_layer:
            raise ValueError(tr("L'étape {0} ne produit pas de couche.").format(number))
        return None
    layer = find_layer(project, value)
    if not layer.isValid():
        raise ValueError(tr("Les données de « {0} » sont introuvables.").format(value))
    if layer.type() != QgsMapLayer.LayerType.VectorLayer and not step.spec.accepts_raster:
        raise ValueError(tr("« {0} » n'est pas une couche vecteur.").format(value))
    return layer


def _check_field(layer, name: str) -> None:
    if layer is not None and layer.fields().indexOf(name) < 0:
        raise ValueError(tr("Champ inconnu dans « {0} » : {1}").format(layer.name(), name))


def _validate_step(plan: Plan, step: Step, project) -> None:
    """Lève ``ValueError`` (message en français) si l'étape est incorrecte."""
    args = step.arguments
    for name in step.spec.required:
        if args.get(name) in (None, "", []):
            raise ValueError(tr("Paramètre manquant : {0}.").format(name))
    layer = _check_reference(plan, step, args["layer"], project) if "layer" in args else None
    vector = layer if layer is not None and layer.type() == QgsMapLayer.LayerType.VectorLayer \
        else None
    if "overlay" in args:
        overlay = _check_reference(plan, step, args["overlay"], project)
        if (step.operation == "clip" and overlay is not None
                and overlay.geometryType() != Qgis.GeometryType.Polygon):
            raise ValueError(tr("La découpe demande une couche de polygones (« {0} »).")
                             .format(overlay.name()))

    operation = step.operation
    if operation == "buffer":
        try:
            distance = float(args["distance"])
        except (TypeError, ValueError):
            raise ValueError(tr("Distance invalide : {0}.").format(args["distance"])) from None
        if distance == 0:
            raise ValueError(tr("La distance du tampon ne peut pas être nulle."))
        args["distance"] = distance
    if operation == "select":
        mode = args.setdefault("selection_mode", "new")
        if mode not in SELECT_MODES:
            raise ValueError(tr("Mode de sélection inconnu : {0}.").format(mode))
    if operation in ("select", "statistics") and vector is not None:
        _check_expression(vector, args["expression"])
    if operation == "statistics" and "category_field" in args:
        _check_field(vector, args["category_field"])
    if operation == "dissolve":
        for name in args.get("fields", []):
            _check_field(vector, name)
    if operation == "flood_zones":
        if layer is not None and layer.type() != QgsMapLayer.LayerType.RasterLayer:
            raise ValueError(tr("« {0} » doit être un modèle numérique de terrain (raster).")
                             .format(layer.name()))
        water = _check_reference(plan, step, args["overlay"], project)
        if water is not None and (water.type() != QgsMapLayer.LayerType.VectorLayer
                                  or water.geometryType() not in (Qgis.GeometryType.Line,
                                                                  Qgis.GeometryType.Polygon)):
            raise ValueError(tr("« {0} » doit contenir des cours d'eau (lignes) ou des plans "
                                "d'eau (polygones).").format(water.name()))
        method = args.setdefault("method", "distance")
        if method not in FLOOD_METHODS:
            raise ValueError(tr("Méthode d'inondation inconnue : {0} (possibles : {1}).")
                             .format(method, ", ".join(FLOOD_METHODS)))
    if operation == "select_location":
        _validate_location(step)
    if operation in ("contours", "slope", "hillshade", "aspect", "streams", "watershed"):
        _validate_relief(step, layer)
    if operation in ("streams", "watershed"):
        _validate_hydrology(plan, step, project)
    if operation in ("zonal_statistics", "clip_raster"):
        _validate_raster(plan, step, layer, project)
    if operation in ("service_areas", "nearest_service"):
        _validate_access(plan, step, vector, project)
    if operation == "osm_extract":
        _validate_osm(plan, step, project)
    if operation == "exposure":
        if layer is not None and layer.type() != QgsMapLayer.LayerType.VectorLayer:
            raise ValueError(tr("« {0} » n'est pas une couche vecteur.").format(layer.name()))
        zones = _check_reference(plan, step, args["overlay"], project)
        if zones is not None and not is_flood_layer(zones):
            raise ValueError(tr("« {0} » n'est pas une couche de zones inondables de CGIS.")
                             .format(zones.name()))
    if operation == "overlaps" and vector is not None \
            and vector.geometryType() != Qgis.GeometryType.Polygon:
        raise ValueError(tr("« {0} » ne contient pas de polygones.").format(vector.name()))
    if operation == "by_commune" and "field" in args:
        _check_field(vector, args["field"])
    if operation == "boundaries" and args["level"] not in BOUNDARY_LEVELS:
        raise ValueError(tr("Niveau inconnu : {0} (possibles : communes, departements).")
                         .format(args["level"]))
    if operation == "commune":
        try:
            args["commune"] = resolve_commune(args["commune"]).name
        except BoundariesError as error:
            raise ValueError(str(error)) from None
    if operation == "reproject":
        if not QgsCoordinateReferenceSystem(args["crs"]).isValid():
            raise ValueError(tr("Système de coordonnées inconnu : {0}.").format(args["crs"]))
    if operation == "calculate_field":
        exists = vector is not None and vector.fields().indexOf(args["field"]) >= 0
        if not exists:
            args.setdefault("field_type", "decimal")
        if "field_type" in args and args["field_type"] not in FIELD_TYPES:
            raise ValueError(tr("Type de champ inconnu : {0}.").format(args["field_type"]))
        if vector is not None:
            # Le nouveau champ n'existe pas encore : on vérifie l'expression seule.
            _check_expression(vector, args["expression"])
    if operation == "style":
        _validate_style(step, layer)
    if operation == "labels" and "field" in args:
        _check_field(vector, args["field"])
    if step.spec.formats:
        fmt = str(args.get("format", "")).lower().lstrip(".")
        if fmt not in step.spec.formats:
            raise ValueError(tr("Format non pris en charge : {0} (possibles : {1}).")
                             .format(args.get("format"), ", ".join(step.spec.formats)))
        args["format"] = fmt


def _validate_style(step: Step, layer) -> None:
    """Vérifie et complète les paramètres de l'opération « style »."""
    args = step.arguments
    mode = args["style_mode"]
    if mode not in STYLE_MODES:
        raise ValueError(tr("Représentation inconnue : {0} (possibles : {1}).")
                         .format(mode, ", ".join(STYLE_MODES)))
    if layer is not None:
        is_raster = layer.type() == QgsMapLayer.LayerType.RasterLayer
        if is_raster != (mode == "raster"):
            raise ValueError(tr("« raster » s'emploie pour un raster, et seulement pour lui "
                                "(« {0} »).").format(layer.name()))
    if mode in ("categories", "classes"):
        if not args.get("field"):
            raise ValueError(tr("Paramètre manquant : {0}.").format("field"))
        vector = layer if layer is not None and layer.type() == \
            QgsMapLayer.LayerType.VectorLayer else None
        _check_field(vector, args["field"])
        if mode == "classes" and vector is not None \
                and not vector.fields().field(args["field"]).isNumeric():
            raise ValueError(tr("« {0} » n'est pas un champ numérique : utilisez plutôt les "
                                "catégories.").format(args["field"]))
    if mode == "classes":
        method = args.setdefault("method", "jenks")
        if method not in CLASS_METHODS:
            raise ValueError(tr("Méthode de classement inconnue : {0}.").format(method))
        try:
            classes = int(args.setdefault("classes", 5))
        except (TypeError, ValueError):
            raise ValueError(tr("Nombre de classes invalide : {0}.")
                             .format(args["classes"])) from None
        if not MIN_CLASSES <= classes <= MAX_CLASSES:
            raise ValueError(tr("Choisissez entre {0} et {1} classes.")
                             .format(MIN_CLASSES, MAX_CLASSES))
        args["classes"] = classes
    if mode in ("classes", "raster"):
        ramp = args.setdefault("ramp", "relief" if mode == "raster" else "oranges")
        if ramp not in COLOR_RAMPS:
            raise ValueError(tr("Dégradé inconnu : {0} (possibles : {1}).")
                             .format(ramp, ", ".join(COLOR_RAMPS)))
    if "color" in args and not QColor(args["color"]).isValid():
        raise ValueError(tr("Couleur invalide : {0} (ex. « #2f7fc1 »).").format(args["color"]))


def _check_expression(layer, expression: str) -> None:
    try:
        check_expression(layer, expression)
    except FieldEditError as error:
        raise ValueError(tr("Expression incorrecte « {0} » : {1}").format(expression, error)) \
            from None


def validate_plan(plan: Plan, project) -> list:
    """Vérifie chaque étape et renseigne ``step.error`` ; retourne les erreurs ``(n°, message)``."""
    for step in plan.steps:
        step.error = ""
        try:
            _validate_step(plan, step, project)
        except ValueError as error:
            step.error = str(error)
    # Une étape qui dépend d'une étape fausse est fausse aussi.
    for step in plan.steps:
        if step.error:
            continue
        for name in ("layer", "overlay"):
            number = step_reference(step.arguments.get(name))
            if number is not None and plan.steps[number - 1].error:
                step.error = tr("Dépend de l'étape {0}, qui est incorrecte.").format(number)
    return plan.errors()


# ----------------------------------------------------------------------
# Description en français
# ----------------------------------------------------------------------
def layer_label(value: str) -> str:
    number = step_reference(value)
    if number is not None:
        return tr("le résultat de l'étape {0}").format(number)
    return f"« {value} »"


def _validate_location(step: Step) -> None:
    """Sélection par localisation : relation connue ; distance positive pour « near »."""
    from cafoui.core.location import RELATIONS

    args = step.arguments
    if args["method"] not in RELATIONS:
        raise ValueError(tr("Relation inconnue : {0} (possibles : {1}).")
                         .format(args["method"], ", ".join(RELATIONS)))
    mode = args.setdefault("selection_mode", "new")
    if mode not in SELECT_MODES:
        raise ValueError(tr("Mode de sélection inconnu : {0}.").format(mode))
    if args["method"] == "near":
        try:
            distance = float(args.get("distance"))
        except (TypeError, ValueError):
            raise ValueError(tr("Distance invalide : {0}.").format(args.get("distance"))) from None
        if distance <= 0:
            raise ValueError(tr("La distance doit être positive."))
        args["distance"] = distance


def _validate_raster(plan: Plan, step: Step, layer, project) -> None:
    """Statistiques zonales (zones + raster) et découpe d'un raster (raster + polygones
    ou commune)."""
    args = step.arguments
    zones, source = (layer, None) if step.operation == "zonal_statistics" else (None, layer)
    overlay = _check_reference(plan, step, args["overlay"], project) if "overlay" in args \
        else None
    if step.operation == "zonal_statistics":
        source = overlay
    else:
        zones = overlay
        if "overlay" not in args and "commune" not in args:
            raise ValueError(tr("Indiquez overlay (polygones) ou commune pour la découpe."))
        if "commune" in args:
            try:
                args["commune"] = resolve_commune(args["commune"]).name
            except BoundariesError as error:
                raise ValueError(str(error)) from None
    if zones is not None and (zones.type() != QgsMapLayer.LayerType.VectorLayer
                              or zones.geometryType() != Qgis.GeometryType.Polygon):
        raise ValueError(tr("« {0} » ne contient pas de polygones.").format(zones.name()))
    if source is not None and source.type() != QgsMapLayer.LayerType.RasterLayer:
        raise ValueError(tr("« {0} » n'est pas un raster.").format(source.name()))


def _validate_hydrology(plan: Plan, step: Step, project) -> None:
    """Cours d'eau et bassins : seuil de surface positif (km²), exutoires en points."""
    args = step.arguments
    if "distance" in args:
        try:
            threshold = float(args["distance"])
        except (TypeError, ValueError):
            raise ValueError(tr("Seuil de surface invalide : {0}.").format(args["distance"])) \
                from None
        if threshold <= 0:
            raise ValueError(tr("Le seuil de surface drainée doit être positif (en km²)."))
        args["distance"] = threshold
    if step.operation == "watershed" and "overlay" in args:
        outlets = _check_reference(plan, step, args["overlay"], project)
        if outlets is not None and (outlets.type() != QgsMapLayer.LayerType.VectorLayer
                                    or outlets.geometryType() != Qgis.GeometryType.Point):
            raise ValueError(tr("« {0} » doit contenir des points (les exutoires).")
                             .format(outlets.name()))


def _validate_osm(plan: Plan, step: Step, project) -> None:
    """Extrait OpenStreetMap : thèmes connus ; zone = commune ou polygones, pas les deux."""
    args = step.arguments
    themes = args.get("themes") or list(OSM_DEFAULT_THEMES)
    unknown = [key for key in themes if key not in OSM_THEMES]
    if unknown:
        raise ValueError(tr("Thème OpenStreetMap inconnu : {0} (possibles : {1}).")
                         .format(", ".join(unknown), ", ".join(OSM_THEMES)))
    args["themes"] = list(dict.fromkeys(themes))
    if "commune" in args and "overlay" in args:
        raise ValueError(tr("Indiquez commune ou overlay pour la zone, pas les deux."))
    if "commune" in args:
        try:
            args["commune"] = resolve_commune(args["commune"]).name
        except BoundariesError as error:
            raise ValueError(str(error)) from None
    if "overlay" in args:
        zone = _check_reference(plan, step, args["overlay"], project)
        if zone is not None and zone.geometryType() != Qgis.GeometryType.Polygon:
            raise ValueError(tr("« {0} » ne contient pas de polygones.").format(zone.name()))


def _not_lines(layer, role: str) -> None:
    if layer is not None and layer.geometryType() == Qgis.GeometryType.Line:
        raise ValueError(tr("« {0} » contient des lignes : il faut des points ou des polygones "
                            "pour {1}.").format(layer.name(), role))


def _validate_access(plan: Plan, step: Step, layer, project) -> None:
    """Accessibilité (module 22) : routes en lignes, lieux et services en points ou
    polygones, seuils positifs en km (distance) ou en minutes (time)."""
    args = step.arguments
    roads = _check_reference(plan, step, args["roads"], project)
    if roads is not None and (roads.type() != QgsMapLayer.LayerType.VectorLayer
                              or roads.geometryType() != Qgis.GeometryType.Line):
        raise ValueError(tr("« {0} » doit contenir des routes (lignes).").format(roads.name()))
    method = args.setdefault("method", "distance")
    if method not in ACCESS_METHODS:
        raise ValueError(tr("Coût inconnu : {0} (possibles : {1}).")
                         .format(method, ", ".join(ACCESS_METHODS)))
    if step.operation == "service_areas":
        _not_lines(layer, tr("les services"))
        try:
            values = sorted({float(value) for value in
                             args.get("thresholds") or DEFAULT_ACCESS_THRESHOLDS[method]})
        except (TypeError, ValueError):
            raise ValueError(tr("Seuils invalides : {0}.").format(args.get("thresholds"))) \
                from None
        if values[0] <= 0:
            raise ValueError(tr("Les seuils doivent être positifs."))
        args["thresholds"] = values
        return
    _not_lines(layer, tr("les lieux"))
    services = _check_reference(plan, step, args["overlay"], project)
    _not_lines(services, tr("les services"))
    if "field" in args:
        _check_field(services, args["field"])
    if "distance" in args:
        try:
            threshold = float(args["distance"])
        except (TypeError, ValueError):
            raise ValueError(tr("Seuil invalide : {0}.").format(args["distance"])) from None
        if threshold <= 0:
            raise ValueError(tr("Le seuil des lieux isolés doit être positif."))
        args["distance"] = threshold


def _access_values(values, method: str) -> str:
    """« 1, 2, 5 km » ou « 10, 20, 30 min »."""
    numbers = ", ".join(format_number(float(value), 1).removesuffix(",0") for value in values)
    return (tr("{0} min") if method == "time" else tr("{0} km")).format(numbers)


def _validate_relief(step: Step, layer) -> None:
    """Courbes, pentes, ombrage : un MNT, un intervalle positif, une unité connue."""
    from cafoui.core.relief import SLOPE_UNITS, is_dem_candidate

    args = step.arguments
    if layer is not None and not is_dem_candidate(layer):
        raise ValueError(tr("« {0} » doit être un modèle numérique de terrain (raster).")
                         .format(layer.name()))
    if step.operation == "contours":
        try:
            interval = float(args["distance"])
        except (TypeError, ValueError):
            raise ValueError(tr("Intervalle invalide : {0}.").format(args["distance"])) from None
        if interval <= 0:
            raise ValueError(tr("L'intervalle des courbes doit être positif."))
        args["distance"] = interval
    if step.operation == "slope":
        unit = args.setdefault("method", "percent")
        if unit not in SLOPE_UNITS:
            raise ValueError(tr("Unité de pente inconnue : {0} (possibles : {1}).")
                             .format(unit, ", ".join(SLOPE_UNITS)))


def _km2(value) -> str:
    """Seuil de surface pour les phrases (1 km² par défaut)."""
    from cafoui.core.hydrology import DEFAULT_THRESHOLD_KM2

    try:
        return format_number(float(value if value is not None else DEFAULT_THRESHOLD_KM2), 3) \
            .rstrip("0").rstrip(",")
    except (TypeError, ValueError):
        return str(value)


def describe_step(step: Step) -> str:
    """Phrase courte décrivant l'étape, pour l'utilisateur."""
    a = step.arguments
    op = step.operation
    layer = layer_label(a["layer"]) if "layer" in a else ""
    overlay = layer_label(a["overlay"]) if "overlay" in a else ""
    if op == "select":
        modes = {"new": tr("Sélectionner"), "add": tr("Ajouter à la sélection"),
                 "remove": tr("Retirer de la sélection"),
                 "intersect": tr("Garder dans la sélection")}
        text = tr("{0} les entités de {1} où {2}").format(
            modes.get(a.get("selection_mode", "new"), tr("Sélectionner")), layer, a.get("expression"))
    elif op == "select_location":
        modes = {"new": tr("Sélectionner"), "add": tr("Ajouter à la sélection"),
                 "remove": tr("Retirer de la sélection"),
                 "intersect": tr("Garder dans la sélection")}
        verb = modes.get(a.get("selection_mode", "new"), tr("Sélectionner"))
        relation = a.get("method")
        if relation == "near":
            try:
                distance = format_number(float(a.get("distance")), 0)
            except (TypeError, ValueError):
                distance = str(a.get("distance"))
            text = tr("{0} les entités de {1} à moins de {2} m de {3}").format(
                verb, layer, distance, overlay)
        elif relation == "within":
            text = tr("{0} les entités de {1} entièrement dans {2}").format(verb, layer, overlay)
        elif relation == "outside":
            text = tr("{0} les entités de {1} qui ne touchent pas {2}").format(
                verb, layer, overlay)
        else:
            text = tr("{0} les entités de {1} qui touchent {2}").format(verb, layer, overlay)
    elif op == "buffer":
        distance = a.get("distance", 0)
        try:
            distance_text = format_number(float(distance), 0 if float(distance).is_integer() else 1)
        except (TypeError, ValueError):
            distance_text = str(distance)
        text = tr("Tampon de {0} m autour de {1}").format(distance_text, layer)
        if a.get("merge"):
            text += tr(", tampons fusionnés")
    elif op == "intersection":
        text = tr("Intersection de {0} avec {1}").format(layer, overlay)
    elif op == "clip":
        text = tr("Découper {0} par {1}").format(layer, overlay)
    elif op == "union":
        text = tr("Union de {0} et {1}").format(layer, overlay)
    elif op == "dissolve":
        if a.get("fields"):
            text = tr("Fusionner les entités de {0} par {1}").format(layer, ", ".join(a["fields"]))
        else:
            text = tr("Fusionner toutes les entités de {0}").format(layer)
    elif op == "reproject":
        text = tr("Reprojeter {0} en {1}").format(layer, a.get("crs"))
    elif op == "statistics":
        text = tr("Statistiques de {0} pour {1}").format(a.get("expression"), layer)
        if a.get("category_field"):
            text += tr(", par {0}").format(a["category_field"])
    elif op == "calculate_field":
        text = tr("Calculer le champ « {0} » de {1} : {2}").format(
            a.get("field"), layer, a.get("expression"))
    elif op == "by_commune":
        text = tr("Résumer {0} par commune").format(layer)
        if a.get("field"):
            text += tr(" (somme de « {0} »)").format(a["field"])
    elif op == "boundaries":
        text = (tr("Ajouter les communes du Bénin") if a.get("level") == "communes"
                else tr("Ajouter les départements du Bénin"))
    elif op == "commune":
        text = tr("Extraire la commune de {0}").format(a.get("commune"))
    elif op == "flood_zones":
        text = tr("Zones inondables d'après le MNT {0} et les eaux de {1}").format(
            layer, overlay)
        if a.get("method") == "flow":
            text += tr(" (en suivant l'écoulement)")
    elif op == "exposure":
        text = tr("Exposition de {0} aux inondations ({1})").format(layer, overlay)
    elif op == "contours":
        try:
            interval = format_number(float(a.get("distance")), 1).removesuffix(",0")
        except (TypeError, ValueError):
            interval = str(a.get("distance"))
        text = tr("Courbes de niveau tous les {0} m d'après le MNT {1}").format(interval, layer)
    elif op == "slope":
        text = (tr("Carte des pentes en degrés d'après le MNT {0}") if a.get("method") == "degrees"
                else tr("Carte des pentes en % d'après le MNT {0}")).format(layer)
    elif op == "hillshade":
        text = tr("Relief ombré d'après le MNT {0}").format(layer)
    elif op == "aspect":
        text = tr("Exposition des versants d'après le MNT {0}").format(layer)
    elif op == "streams":
        text = tr("Cours d'eau d'après le MNT {0} (à partir de {1} km² drainés)").format(
            layer, _km2(a.get("distance")))
    elif op == "watershed":
        if a.get("overlay"):
            text = tr("Bassins versants des exutoires de {0}, d'après le MNT {1}").format(
                overlay, layer)
        else:
            text = tr("Grands bassins versants du MNT {0} (plus de {1} km²)").format(
                layer, _km2(a.get("distance")))
    elif op == "osm_extract":
        themes = ", ".join(theme_title(key).lower() for key in
                           a.get("themes") or OSM_DEFAULT_THEMES if key in OSM_THEMES)
        if a.get("commune"):
            text = tr("Extraire d'OpenStreetMap ({0}) sur la commune de {1}").format(
                themes, a["commune"])
        elif a.get("overlay"):
            text = tr("Extraire d'OpenStreetMap ({0}) dans les polygones de {1}").format(
                themes, overlay)
        else:
            text = tr("Extraire d'OpenStreetMap ({0}), tout l'extrait").format(themes)
    elif op == "service_areas":
        method = a.get("method") or "distance"
        values = a.get("thresholds") or DEFAULT_ACCESS_THRESHOLDS.get(method, ())
        try:
            limits = _access_values(values, method)
        except (TypeError, ValueError):
            limits = str(values)
        text = tr("Zones desservies à moins de {0} par les routes de {1}, autour de {2}").format(
            limits, layer_label(a.get("roads", "")), layer)
    elif op == "nearest_service":
        method = a.get("method") or "distance"
        text = (tr("Service de {0} le plus proche de chaque lieu de {1}, en temps de trajet par "
                   "les routes de {2}") if method == "time" else
                tr("Service de {0} le plus proche de chaque lieu de {1}, par les routes de {2}")) \
            .format(overlay, layer, layer_label(a.get("roads", "")))
        if a.get("distance") is not None:
            try:
                text += tr(" ; lieux isolés au-delà de {0}").format(
                    _access_values([a["distance"]], method))
            except (TypeError, ValueError):
                pass
    elif op == "overlaps":
        text = tr("Chercher les chevauchements entre les polygones de {0}").format(layer)
    elif op == "check_layer":
        text = tr("Vérifier les géométries de {0} (invalides, vides, doublons, chevauchements, "
                  "trous)").format(layer)
    elif op == "repair":
        text = tr("Réparer les géométries de {0} dans une copie").format(layer)
    elif op == "zonal_statistics":
        text = tr("Statistiques du raster {0} dans chaque polygone de {1}").format(overlay, layer)
    elif op == "clip_raster":
        if a.get("commune"):
            text = tr("Découper le raster {0} sur la commune de {1}").format(layer, a["commune"])
        else:
            text = tr("Découper le raster {0} selon {1}").format(layer, overlay)
    elif op == "style":
        mode = a.get("style_mode")
        if mode == "categories":
            text = tr("Colorer {0} par catégories de « {1} »").format(layer, a.get("field"))
        elif mode == "classes":
            text = tr("Colorer {0} en {1} classes de « {2} » ({3}, dégradé {4})").format(
                layer, a.get("classes"), a.get("field"),
                tr(CLASS_METHODS.get(a.get("method"), ("?",))[0]).lower(),
                tr(COLOR_RAMPS.get(a.get("ramp"), ("?",))[0]).lower())
        elif mode == "raster":
            text = tr("Dégradé {0} pour le raster {1}").format(
                tr(COLOR_RAMPS.get(a.get("ramp"), ("?",))[0]).lower(), layer)
        else:
            text = tr("Dessiner {0} d'une seule couleur").format(layer)
            if a.get("color"):
                text += f" ({a['color']})"
    elif op == "labels":
        text = (tr("Étiqueter {0} avec « {1} »").format(layer, a["field"]) if a.get("field")
                else tr("Retirer les étiquettes de {0}").format(layer))
    elif op == "zoom":
        text = tr("Zoomer sur {0}").format(layer)
    elif op == "export_layer":
        text = tr("Exporter {0} en {1}").format(layer, str(a.get("format", "")).upper())
    elif op == "layout":
        title = a.get("title") or tr("sans titre")
        text = tr("Mise en page « {0} », exportée en {1}").format(
            title, str(a.get("format", "")).upper())
        if layer:
            text += tr(", centrée sur {0}").format(layer)
        if a.get("grid"):
            text += tr(", avec carroyage")
    else:
        text = op
    if a.get("only_selected"):
        text += tr(" (entités sélectionnées seulement)")
    return text
