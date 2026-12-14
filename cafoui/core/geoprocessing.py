"""Géotraitements : tampon, intersection, découpe, union, fusion, reprojection, statistiques.

Moteur : les algorithmes natifs de QGIS (``QgsNativeAlgorithms``, écrits en
C++). On n'utilise pas le module Python « processing » complet de QGIS : il
charge des centaines d'algorithmes et ralentit le démarrage. Les algorithmes
natifs sont enregistrés au premier usage seulement.

Organisation :
- ``TOOLS`` : catalogue des outils (nom français, description, paramètres).
  L'interface construit ses formulaires à partir de ce catalogue ; l'assistant
  Kpanlingan (module 6) appellera les outils par leur clé.
- ``build_job`` : traduit un outil et ses valeurs en une suite d'étapes
  (algorithme QGIS + paramètres). Exemple : un tampon sur une couche en degrés
  devient « reprojection en UTM 31N » puis « tampon ».
- ``run_job`` : exécute les étapes (mode synchrone, sans affichage). L'interface
  exécute les mêmes étapes en arrière-plan avec ``ui/geoprocessing_runner.py``.
- ``field_statistics`` et ``statistics_by_category`` : statistiques calculées
  avec les classes de statistiques de QGIS (rapides, sans algorithme).
"""

import time
from collections import Counter
from dataclasses import dataclass, field

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsFeatureRequest,
    QgsProcessing,
    QgsProcessingContext,
    QgsProcessingException,
    QgsProcessingFeedback,
    QgsProject,
    QgsStatisticalSummary,
    QgsStringStatisticalSummary,
    QgsVectorLayer,
)

from cafoui.core.attributes import FieldEditError, prepare_expression
from cafoui.core.formatting import format_number
from cafoui.core.i18n import tr, tr_noop
from cafoui.core.project import DEFAULT_CRS_AUTHID

# Propriété posée sur les couches résultats temporaires (perdues à la fermeture).
TEMPORARY_RESULT_PROPERTY = "cafoui/temporary_result"

# Étiquette remplacée, dans les paramètres d'une étape, par la sortie de l'étape précédente.
PREVIOUS_OUTPUT = "@previous_output"


class GeoprocessingError(Exception):
    """Erreur de géotraitement, avec un message en français.

    ``invalid_geometry`` est vrai quand l'échec vient de géométries invalides :
    l'interface propose alors de les corriger et de relancer.
    """

    def __init__(self, message: str, invalid_geometry: bool = False):
        super().__init__(message)
        self.invalid_geometry = invalid_geometry


# ----------------------------------------------------------------------
# Algorithmes natifs
# ----------------------------------------------------------------------
_native_provider = None


def ensure_native_algorithms() -> None:
    """Enregistre les algorithmes natifs de QGIS (une seule fois, au premier usage)."""
    global _native_provider
    registry = QgsApplication.processingRegistry()
    if registry.providerById("native") is not None:
        return
    from qgis.analysis import QgsNativeAlgorithms

    _native_provider = QgsNativeAlgorithms()
    registry.addProvider(_native_provider)


def create_algorithm(algorithm_id: str):
    ensure_native_algorithms()
    algorithm = QgsApplication.processingRegistry().createAlgorithmById(algorithm_id)
    if algorithm is None:
        raise GeoprocessingError(tr("Algorithme introuvable : {0}").format(algorithm_id))
    return algorithm


# ----------------------------------------------------------------------
# Catalogue des outils
# ----------------------------------------------------------------------
@dataclass
class ToolParameter:
    """Un paramètre d'outil, tel que le formulaire le présente.

    Types (``kind``) : ``vector`` (couche vecteur), ``distance`` (mètres),
    ``integer``, ``bool``, ``crs``, ``field`` / ``fields`` (champs de la
    couche nommée par ``parent``), ``expression``.
    """

    name: str
    kind: str
    label: str
    default: object = None
    required: bool = True
    geometry: str = ""      # pour ``vector`` : "polygon" pour exiger des polygones
    parent: str = ""        # pour ``field`` / ``fields`` : paramètre de la couche
    numeric_only: bool = False


@dataclass
class Tool:
    key: str
    label: str
    description: str
    parameters: list
    icon: str = "toolbox"
    # Faux pour les statistiques : le résultat est un tableau, pas une couche.
    produces_layer: bool = True


def _tools() -> dict:
    """Construit le catalogue (les textes sont traduits au moment de l'appel)."""
    return {
        "buffer": Tool(
            "buffer", tr("Tampon"),
            tr("Crée une zone autour de chaque entité, à une distance donnée en mètres. "
               "Une distance négative rétrécit les polygones."),
            [
                ToolParameter("input", "vector", tr("Couche")),
                ToolParameter("distance", "distance", tr("Distance (m)"), 100.0),
                ToolParameter("segments", "integer", tr("Segments par quart de cercle"), 8),
                ToolParameter("dissolve", "bool", tr("Fusionner les tampons qui se touchent"), False),
            ],
            icon="buffer",
        ),
        "intersection": Tool(
            "intersection", tr("Intersection"),
            tr("Garde les parties communes aux deux couches, avec les attributs des deux."),
            [
                ToolParameter("input", "vector", tr("Couche")),
                ToolParameter("overlay", "vector", tr("Couche de superposition")),
            ],
            icon="intersection",
        ),
        "clip": Tool(
            "clip", tr("Découpe"),
            tr("Découpe la couche selon les polygones d'une autre couche (comme un emporte-pièce). "
               "Seuls les attributs de la première couche sont gardés."),
            [
                ToolParameter("input", "vector", tr("Couche à découper")),
                ToolParameter("overlay", "vector", tr("Polygones de découpe"), geometry="polygon"),
            ],
            icon="clip",
        ),
        "union": Tool(
            "union", tr("Union"),
            tr("Superpose les deux couches et garde toutes les parties, découpées "
               "là où elles se recoupent, avec les attributs des deux."),
            [
                ToolParameter("input", "vector", tr("Couche")),
                ToolParameter("overlay", "vector", tr("Couche de superposition")),
            ],
            icon="union",
        ),
        "dissolve": Tool(
            "dissolve", tr("Fusion"),
            tr("Regroupe les entités qui ont la même valeur dans les champs choisis "
               "(toutes, si aucun champ n'est choisi)."),
            [
                ToolParameter("input", "vector", tr("Couche")),
                ToolParameter("fields", "fields", tr("Champs de regroupement"), [], required=False,
                              parent="input"),
            ],
            icon="dissolve",
        ),
        "reproject": Tool(
            "reproject", tr("Reprojection"),
            tr("Crée une copie de la couche dans un autre système de coordonnées."),
            [
                ToolParameter("input", "vector", tr("Couche")),
                ToolParameter("crs", "crs", tr("Nouveau système de coordonnées"), DEFAULT_CRS_AUTHID),
            ],
            icon="reproject",
        ),
        "statistics": Tool(
            "statistics", tr("Statistiques"),
            tr("Résume les valeurs d'un champ : effectif, somme, moyenne, minimum, maximum… "
               "Avec un champ de regroupement, donne ces résumés par catégorie "
               "(ex. superficie totale par commune)."),
            [
                ToolParameter("input", "vector", tr("Couche")),
                ToolParameter("field", "field", tr("Champ ou mesure à résumer"), parent="input"),
                ToolParameter("category", "field", tr("Regrouper par (facultatif)"), "",
                              required=False, parent="input"),
            ],
            produces_layer=False,
            icon="statistics",
        ),
        "by_commune": Tool(
            "by_commune", tr("Résumer par commune"),
            tr("Totalise une couche pour chacune des 77 communes du Bénin : nombre de points "
               "(et somme d'un champ), longueur des lignes en km ou surface des polygones en "
               "hectares. Donne une couche des communes et un tableau."),
            [
                ToolParameter("input", "vector", tr("Couche à résumer")),
                ToolParameter("field", "field", tr("Champ à additionner (points, facultatif)"),
                              "", required=False, parent="input", numeric_only=True),
            ],
            icon="by_commune",
        ),
    }


def tools() -> dict:
    """Catalogue des outils, par clé."""
    return _tools()


def tool(key: str) -> Tool:
    catalog = _tools()
    if key not in catalog:
        raise GeoprocessingError(tr("Outil inconnu : {0}").format(key))
    return catalog[key]


# ----------------------------------------------------------------------
# Préparation des travaux
# ----------------------------------------------------------------------
@dataclass
class Step:
    """Une étape : un algorithme QGIS et ses paramètres."""

    algorithm_id: str
    parameters: dict


@dataclass
class Job:
    """Un géotraitement prêt à exécuter."""

    tool_key: str
    steps: list
    output_name: str
    notes: list = field(default_factory=list)  # informations à montrer à l'utilisateur
    # Couches créées pour la préparation (ex. copie des entités sélectionnées) :
    # on les garde en vie jusqu'à la fin du traitement.
    keep_alive: list = field(default_factory=list)
    # Champs à présenter en tableau à la fin (résumé par commune) : [(nom, libellé)].
    table_fields: list = field(default_factory=list)


@dataclass
class JobResult:
    layer: QgsVectorLayer
    feature_count: int
    duration: float
    notes: list
    table: tuple = None   # (en-têtes, lignes), pour les outils qui résument


def _source(layer: QgsVectorLayer, only_selected: bool, job: Job):
    """Valeur à donner au paramètre d'entrée d'un algorithme.

    Avec ``only_selected``, on copie les entités sélectionnées dans une couche
    en mémoire : cela marche quel que soit le projet de la couche.
    """
    if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
        raise GeoprocessingError(tr("Choisissez une couche vecteur valide."))
    if not only_selected:
        return layer
    ids = layer.selectedFeatureIds()
    if not ids:
        raise GeoprocessingError(
            tr("Aucune entité n'est sélectionnée dans « {0} ».").format(layer.name())
        )
    copy = layer.materialize(QgsFeatureRequest().setFilterFids(ids))
    job.keep_alive.append(copy)
    return copy


# Au-delà, la couche de superposition reste lue dans son fichier (mémoire limitée).
OVERLAY_MEMORY_LIMIT = 100_000


def overlay_in_memory(layer: QgsVectorLayer, job: Job) -> QgsVectorLayer:
    """Copie en mémoire une couche de superposition de taille raisonnable.

    L'intersection et l'union relisent la couche de superposition pour chaque
    entité d'entrée : depuis un fichier, c'est environ 3 fois plus lent
    (50 000 bâtiments × communes : 4,1 s au lieu de 1,3 s).
    """
    if layer.providerType() == "memory" or layer.featureCount() > OVERLAY_MEMORY_LIMIT:
        return layer
    copy = layer.materialize(QgsFeatureRequest())
    job.keep_alive.append(copy)
    return copy


def _uses_meters(crs: QgsCoordinateReferenceSystem) -> bool:
    return crs.isValid() and not crs.isGeographic() and crs.mapUnits() == Qgis.DistanceUnit.Meters


def _fix_step(source) -> Step:
    return Step("native:fixgeometries", {"INPUT": source, "OUTPUT": QgsProcessing.TEMPORARY_OUTPUT})


def build_job(tool_key: str, values: dict, only_selected: bool = False,
              fix_geometries: bool = False) -> Job:
    """Construit le travail correspondant à un outil et aux valeurs du formulaire.

    ``values`` associe le nom de chaque paramètre (voir ``TOOLS``) à sa valeur ;
    les couches sont des objets ``QgsVectorLayer``. ``only_selected`` porte sur
    la couche d'entrée. ``fix_geometries`` ajoute une correction des géométries
    avant le traitement.
    """
    definition = tool(tool_key)
    if not definition.produces_layer:
        raise GeoprocessingError(tr("L'outil « {0} » ne produit pas de couche.").format(definition.label))
    # Les paramètres non fournis prennent leur valeur par défaut.
    values = {**{p.name: p.default for p in definition.parameters}, **values}
    for parameter in definition.parameters:
        if parameter.required and values.get(parameter.name) in (None, ""):
            raise GeoprocessingError(tr("Renseignez « {0} ».").format(parameter.label))

    job = Job(tool_key, [], "")
    layer = values["input"]
    source = _source(layer, only_selected, job)
    overlay = values.get("overlay")
    overlay_source = None
    if overlay is not None:
        if not isinstance(overlay, QgsVectorLayer) or not overlay.isValid():
            raise GeoprocessingError(tr("Choisissez une couche de superposition valide."))
        overlay_source = overlay
        if overlay.crs() != layer.crs():
            job.notes.append(
                tr("« {0} » et « {1} » n'ont pas le même SCR : la seconde a été reprojetée "
                   "à la volée.").format(layer.name(), overlay.name())
            )

    # Correction des géométries : une étape par couche d'entrée. Le résumé par
    # commune réutilise la couche d'entrée à plusieurs étapes : on la corrige d'avance.
    if fix_geometries and tool_key == "by_commune":
        source = create_and_run_fix(source, job)
        job.notes.append(tr("Les géométries invalides ont été corrigées avant le traitement."))
    elif fix_geometries:
        job.steps.append(_fix_step(source))
        source = PREVIOUS_OUTPUT
        job.notes.append(tr("Les géométries invalides ont été corrigées avant le traitement."))
        if overlay_source is not None:
            fix_overlay = create_and_run_fix(overlay_source, job)
            overlay_source = fix_overlay

    temporary = QgsProcessing.TEMPORARY_OUTPUT
    name = layer.name()
    if tool_key == "buffer":
        distance = float(values["distance"])
        if distance == 0:
            raise GeoprocessingError(tr("La distance du tampon ne peut pas être nulle."))
        if layer.geometryType() != Qgis.GeometryType.Polygon and distance < 0:
            raise GeoprocessingError(
                tr("Une distance négative n'est possible que pour des polygones.")
            )
        if not _uses_meters(layer.crs()):
            # Couche en degrés : un tampon de 500 « degrés » n'aurait pas de sens.
            job.steps.append(Step("native:reprojectlayer", {
                "INPUT": source, "TARGET_CRS": QgsCoordinateReferenceSystem(DEFAULT_CRS_AUTHID),
                "OUTPUT": temporary,
            }))
            source = PREVIOUS_OUTPUT
            job.notes.append(
                tr("« {0} » n'est pas en mètres ({1}) : elle a été reprojetée en UTM 31N "
                   "(EPSG:32631) pour calculer le tampon en mètres.")
                .format(name, layer.crs().authid() or tr("SCR inconnu"))
            )
        job.steps.append(Step("native:buffer", {
            "INPUT": source, "DISTANCE": distance, "SEGMENTS": int(values.get("segments") or 8),
            "END_CAP_STYLE": 0, "JOIN_STYLE": 0, "MITER_LIMIT": 2,
            "DISSOLVE": bool(values.get("dissolve")), "OUTPUT": temporary,
        }))
        job.output_name = tr("{0} — tampon {1} m").format(name, format_number(distance, 0 if distance.is_integer() else 1))

    elif tool_key in ("intersection", "clip", "union"):
        if tool_key == "clip" and overlay.geometryType() != Qgis.GeometryType.Polygon:
            raise GeoprocessingError(tr("La couche de découpe doit contenir des polygones."))
        algorithm = {"intersection": "native:intersection", "clip": "native:clip",
                     "union": "native:union"}[tool_key]
        parameters = {"INPUT": source, "OVERLAY": overlay_source, "OUTPUT": temporary}
        if tool_key in ("intersection", "union"):
            parameters["OVERLAY"] = overlay_in_memory(overlay_source, job)
            parameters["OVERLAY_FIELDS_PREFIX"] = ""
        job.steps.append(Step(algorithm, parameters))
        pattern = {
            "intersection": tr("{0} ∩ {1}"),
            "clip": tr("{0} découpée par {1}"),
            "union": tr("{0} ∪ {1}"),
        }[tool_key]
        job.output_name = pattern.format(name, overlay.name())

    elif tool_key == "dissolve":
        fields = list(values.get("fields") or [])
        unknown = [f for f in fields if layer.fields().indexOf(f) < 0]
        if unknown:
            raise GeoprocessingError(tr("Champ inconnu : {0}").format(", ".join(unknown)))
        job.steps.append(Step("native:dissolve", {
            "INPUT": source, "FIELD": fields, "SEPARATE_DISJOINT": False, "OUTPUT": temporary,
        }))
        job.output_name = (tr("{0} — fusion par {1}").format(name, ", ".join(fields)) if fields
                           else tr("{0} — fusion").format(name))

    elif tool_key == "reproject":
        crs = QgsCoordinateReferenceSystem(values["crs"])
        if not crs.isValid():
            raise GeoprocessingError(tr("Système de coordonnées inconnu : {0}").format(values["crs"]))
        job.steps.append(Step("native:reprojectlayer", {
            "INPUT": source, "TARGET_CRS": crs, "OUTPUT": temporary,
        }))
        job.output_name = tr("{0} — {1}").format(name, crs.authid())

    elif tool_key == "by_commune":
        from cafoui.core.benin import BoundariesError, summary_steps

        try:
            summary_steps(layer, source, values.get("field") or "", job)
        except BoundariesError as error:
            raise GeoprocessingError(str(error)) from None

    if only_selected:
        job.notes.append(tr("Seules les entités sélectionnées de « {0} » ont été traitées.").format(name))
    return job


def create_and_run_fix(layer: QgsVectorLayer, job: Job) -> QgsVectorLayer:
    """Corrige tout de suite les géométries d'une couche secondaire (superposition).

    La couche d'entrée est corrigée comme une étape du travail ; la couche de
    superposition, elle, est corrigée dès la préparation (c'est rapide) pour
    garder une suite d'étapes linéaire.
    """
    context = new_context()
    feedback = QgsProcessingFeedback()
    results = _run_step(_fix_step(layer), context, feedback)
    fixed = context.takeResultLayer(results["OUTPUT"])
    job.keep_alive.append(fixed)
    return fixed


# ----------------------------------------------------------------------
# Exécution
# ----------------------------------------------------------------------
def new_context(project: QgsProject = None) -> QgsProcessingContext:
    context = QgsProcessingContext()
    context.setProject(project or QgsProject.instance())
    # Une géométrie invalide arrête le traitement (rien n'est ignoré en silence).
    context.setInvalidGeometryCheck(QgsFeatureRequest.InvalidGeometryCheck.GeometryAbortOnInvalid)
    return context


def step_parameters(step: Step, previous_output) -> dict:
    """Paramètres de l'étape, avec la sortie de l'étape précédente mise en place."""
    return {key: (previous_output if value == PREVIOUS_OUTPUT else value)
            for key, value in step.parameters.items()}


# QGIS traduit ses messages dans la langue de son interface : on reconnaît
# l'anglais et le français (ex. QGIS 3.40 : « … a une géométrie non valide »).
INVALID_GEOMETRY_MARKERS = ("invalid geometr", "geometry is invalid",
                            "géométrie non valide", "géométries non valides",
                            "géométrie invalide", "géométries invalides")


def translate_error(message: str) -> GeoprocessingError:
    """Traduit en français les erreurs de QGIS les plus fréquentes."""
    lowered = message.lower()
    if any(marker in lowered for marker in INVALID_GEOMETRY_MARKERS):
        return GeoprocessingError(
            tr("Certaines entités ont une géométrie invalide (polygone qui se recoupe, "
               "par exemple). Corrigez les géométries puis relancez.\nDétail : {0}").format(message),
            invalid_geometry=True,
        )
    if "cancel" in lowered:
        return GeoprocessingError(tr("Traitement annulé."))
    return GeoprocessingError(tr("Le traitement a échoué : {0}").format(message))


class ErrorCollector(QgsProcessingFeedback):
    """Retient les messages d'erreur de QGIS pour les traduire ensuite."""

    def __init__(self, parent_feedback: QgsProcessingFeedback = None):
        super().__init__()
        self.errors = []
        self._parent = parent_feedback
        if parent_feedback is not None:
            parent_feedback.canceled.connect(self.cancel)

    def reportError(self, error, fatalError=False):  # noqa: N802 (nom imposé par QGIS)
        self.errors.append(error)


def _run_step(step: Step, context: QgsProcessingContext, feedback: QgsProcessingFeedback,
              previous_output=None) -> dict:
    algorithm = create_algorithm(step.algorithm_id)
    collector = ErrorCollector(feedback)
    if feedback is not None:
        collector.progressChanged.connect(feedback.setProgress)
    try:
        results, ok = algorithm.run(step_parameters(step, previous_output), context, collector)
    except QgsProcessingException as error:
        raise translate_error(str(error)) from None
    if collector.isCanceled() or (feedback is not None and feedback.isCanceled()):
        raise GeoprocessingError(tr("Traitement annulé."))
    if not ok:
        raise translate_error(" ".join(collector.errors) or tr("erreur inconnue"))
    return results


def intermediate_output(job: Job, context: QgsProcessingContext, results: dict):
    """Sortie d'une étape intermédiaire, à passer à l'étape suivante.

    On sort la couche du contexte et on passe l'objet lui-même : en arrière-plan,
    l'étape suivante ne retrouverait pas la couche par son seul identifiant.
    """
    layer = context.takeResultLayer(results.get("OUTPUT", ""))
    if layer is None:
        raise GeoprocessingError(tr("Une étape intermédiaire n'a produit aucune couche."))
    job.keep_alive.append(layer)
    return layer


def finalize(job: Job, context: QgsProcessingContext, last_results: dict, duration: float) -> JobResult:
    """Récupère la couche produite par la dernière étape et la prépare pour la carte."""
    layer = context.takeResultLayer(last_results["OUTPUT"])
    if layer is None:
        raise GeoprocessingError(tr("Le traitement n'a produit aucune couche."))
    layer.setName(job.output_name)
    layer.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
    notes = list(job.notes)
    count = layer.featureCount()
    if count == 0:
        notes.append(tr("Le résultat est vide : les couches ne se superposent peut-être pas."))
    table = None
    if job.table_fields:
        from cafoui.core.benin import style_summary, summary_table

        table = summary_table(layer, job.table_fields)
        style_summary(layer, job.table_fields[2][0])
    return JobResult(layer, count, duration, notes, table)


def run_job(job: Job, feedback: QgsProcessingFeedback = None, project: QgsProject = None) -> JobResult:
    """Exécute un travail étape par étape (synchrone) et retourne la couche résultat."""
    context = new_context(project)
    started = time.monotonic()
    previous = None
    results = {}
    for index, step in enumerate(job.steps):
        results = _run_step(step, context, feedback, previous)
        if index < len(job.steps) - 1:
            previous = intermediate_output(job, context, results)
    return finalize(job, context, results, time.monotonic() - started)


def run_tool(tool_key: str, values: dict, only_selected: bool = False,
             fix_geometries: bool = False, feedback: QgsProcessingFeedback = None) -> JobResult:
    """Raccourci : prépare puis exécute un outil (utile aux tests et à Kpanlingan)."""
    return run_job(build_job(tool_key, values, only_selected, fix_geometries), feedback)


def is_temporary_result(layer) -> bool:
    return bool(layer.customProperty(TEMPORARY_RESULT_PROPERTY, False))


# ----------------------------------------------------------------------
# Statistiques
# ----------------------------------------------------------------------
NUMERIC_STATISTICS = [
    ("Count", tr_noop("Effectif")), ("Sum", tr_noop("Somme")),
    ("Mean", tr_noop("Moyenne")), ("Median", tr_noop("Médiane")),
    ("Min", tr_noop("Minimum")), ("Max", tr_noop("Maximum")),
    ("StDevSample", tr_noop("Écart-type")), ("Range", tr_noop("Étendue")),
    ("Variety", tr_noop("Valeurs distinctes")), ("CountMissing", tr_noop("Valeurs vides")),
]


def _value_expression(layer: QgsVectorLayer, field_or_expression: str):
    """Champ ou expression à résumer : un nom de champ, ou une expression comme « $area »."""
    index = layer.fields().indexOf(field_or_expression)
    if index >= 0:
        return index, None, layer.fields().at(index).isNumeric()
    try:
        expression, context = prepare_expression(layer, field_or_expression)
    except FieldEditError as error:
        raise GeoprocessingError(str(error)) from None
    return -1, (expression, context), True


def _values(layer: QgsVectorLayer, field_or_expression: str, only_selected: bool,
            category_field: str = ""):
    """Itère sur (catégorie, valeur) pour chaque entité."""
    index, prepared, numeric = _value_expression(layer, field_or_expression)
    category_index = -1
    if category_field:
        category_index = layer.fields().indexOf(category_field)
        if category_index < 0:
            raise GeoprocessingError(tr("Champ inconnu : {0}").format(category_field))
    request = QgsFeatureRequest()
    if only_selected:
        ids = layer.selectedFeatureIds()
        if not ids:
            raise GeoprocessingError(
                tr("Aucune entité n'est sélectionnée dans « {0} ».").format(layer.name())
            )
        request.setFilterFids(ids)
    if prepared is None or not prepared[0].needsGeometry():
        request.setFlags(QgsFeatureRequest.Flag.NoGeometry)

    def generator():
        for feature in layer.getFeatures(request):
            if prepared is None:
                value = feature.attribute(index)
            else:
                expression, context = prepared
                context.setFeature(feature)
                value = expression.evaluate(context)
            if value is not None and hasattr(value, "isNull") and value.isNull():
                value = None
            category = feature.attribute(category_index) if category_index >= 0 else None
            if category is not None and hasattr(category, "isNull") and category.isNull():
                category = None
            yield category, value

    return generator(), numeric


def _numeric_summary(values: list) -> dict:
    statistics = QgsStatisticalSummary.Statistic.All
    summary = QgsStatisticalSummary(statistics)
    missing = 0
    numbers = []
    for value in values:
        if value is None:
            missing += 1
            continue
        try:
            numbers.append(float(value))
        except (TypeError, ValueError):
            missing += 1
    summary.calculate(numbers)
    result = {}
    for key, _label in NUMERIC_STATISTICS:
        if key == "CountMissing":
            result[key] = missing
        else:
            result[key] = summary.statistic(getattr(QgsStatisticalSummary.Statistic, key))
    if not numbers:
        for key in ("Sum", "Mean", "Median", "Min", "Max", "StDevSample", "Range"):
            result[key] = None
    return result


def field_statistics(layer: QgsVectorLayer, field_or_expression: str,
                     only_selected: bool = False) -> list:
    """Résumé d'un champ (ou d'une expression) : liste de ``(libellé, valeur)``.

    Champ numérique : effectif, somme, moyenne, médiane, minimum, maximum,
    écart-type, étendue, valeurs distinctes, valeurs vides.
    Champ texte : effectif, valeurs distinctes, valeurs vides, valeur la plus
    fréquente, valeur la plus rare.
    """
    pairs, numeric = _values(layer, field_or_expression, only_selected)
    values = [value for _category, value in pairs]
    if numeric:
        summary = _numeric_summary(values)
        return [(tr(label), summary[key]) for key, label in NUMERIC_STATISTICS]

    texts = [str(value) for value in values if value is not None]
    counts = Counter(texts)
    string_summary = QgsStringStatisticalSummary()
    string_summary.calculate(texts)
    most = counts.most_common()
    return [
        (tr("Effectif"), len(texts)),
        (tr("Valeurs distinctes"), len(counts)),
        (tr("Valeurs vides"), len(values) - len(texts)),
        (tr("Valeur la plus fréquente"),
         tr("{0} ({1} fois)").format(most[0][0], most[0][1]) if most else None),
        (tr("Valeur la plus rare"),
         tr("{0} ({1} fois)").format(most[-1][0], most[-1][1]) if most else None),
    ]


CATEGORY_COLUMNS = [("Count", tr_noop("Effectif")), ("Sum", tr_noop("Somme")),
                    ("Mean", tr_noop("Moyenne")), ("Min", tr_noop("Minimum")),
                    ("Max", tr_noop("Maximum"))]


def statistics_by_category(layer: QgsVectorLayer, field_or_expression: str, category_field: str,
                           only_selected: bool = False):
    """Résumés par catégorie : retourne ``(en-têtes, lignes)``.

    Exemple : superficie totale par commune avec ``field_or_expression="$area / 10000"``
    et ``category_field="commune"``. Les catégories sont triées par ordre alphabétique ;
    les entités sans catégorie sont regroupées sous « (vide) ».
    """
    pairs, numeric = _values(layer, field_or_expression, only_selected, category_field)
    if not numeric:
        raise GeoprocessingError(
            tr("Pour un regroupement, la valeur à résumer doit être numérique.")
        )
    groups = {}
    for category, value in pairs:
        groups.setdefault(category, []).append(value)
    headers = [category_field] + [tr(label) for _key, label in CATEGORY_COLUMNS]
    rows = []
    for category in sorted(groups, key=lambda c: (c is None, str(c))):
        summary = _numeric_summary(groups[category])
        label = tr("(vide)") if category is None else category
        rows.append([label] + [summary[key] for key, _label in CATEGORY_COLUMNS])
    return headers, rows
