"""Exécution des étapes d'un plan de Kpanlingan.

Chaque étape appelle le code déjà testé des modules précédents :
sélection et calculatrice (module 3), géotraitements et statistiques
(module 4), export de couche et mise en page (modules 4 et 5).

Les couches produites sont ajoutées au projet comme résultats temporaires,
et retenues dans ``outputs`` (n° d'étape → couche) pour les références ``@N``.
"""

import os
from dataclasses import dataclass

from qgis.PyQt import sip

from cafoui.assistant.plan import (
    DEFAULT_ACCESS_THRESHOLDS,
    GEOPROCESSING_OPERATIONS,
    Step,
    find_layer,
    step_reference,
)
from cafoui.core.attributes import (
    FieldEditError,
    add_field,
    calculate_field,
    select_by_expression,
)
from cafoui.core.benin import (
    BOUNDARIES_PROPERTY,
    BoundariesError,
    commune_layer,
    load_boundaries,
)
from cafoui.core.flood import FloodError, FloodSettings, exposure, flood_zones, load_result
from cafoui.core.location import LocationError, select_by_location
from cafoui.core.relief import ReliefError, aspect, contours, hillshade, slope
from cafoui.core.geoprocessing import (
    TEMPORARY_RESULT_PROPERTY,
    GeoprocessingError,
    build_job,
    field_statistics,
    run_job,
    statistics_by_category,
)
from cafoui.core.formatting import format_number
from cafoui.core.i18n import tr
from cafoui.core.land import LandError, find_overlaps, overlaps_layer, style_overlaps
from cafoui.core.quality import QualityError, check_layer, issues_layer, repair_layer, summary
from cafoui.core.layers import add_layer, export_layer, layer_extent_in_crs
from cafoui.core.symbology import (
    StyleError,
    apply_categories,
    apply_classes,
    apply_labels,
    apply_raster_ramp,
    apply_single,
    current_style,
)
from cafoui.layout.composer import (
    LayoutExportError,
    LayoutSettings,
    export_pdf,
    export_png,
    save_layout,
    unique_layout_name,
)


class StepError(Exception):
    """Échec d'une étape, avec un message en français."""


class StepCancelled(Exception):
    """L'utilisateur a annulé l'étape (ex. aucun fichier choisi)."""


@dataclass
class StepResult:
    message: str = ""
    layer: object = None        # couche produite (déjà ajoutée au projet)
    table: tuple = None         # (en-têtes, lignes) pour les statistiques
    zoom_layer: object = None   # couche sur laquelle zoomer
    path: str = ""              # fichier écrit


def resolve_layer(value: str, project, outputs: dict):
    """Couche désignée par son nom ou par ``@N`` (résultat d'une étape déjà exécutée)."""
    number = step_reference(value)
    if number is None:
        try:
            return find_layer(project, value)
        except ValueError as error:
            raise StepError(str(error)) from None
    layer = outputs.get(number)
    if layer is None:
        raise StepError(tr("Exécutez d'abord l'étape {0}.").format(number))
    if sip.isdeleted(layer) or project.mapLayer(layer.id()) is None:
        raise StepError(tr("Le résultat de l'étape {0} a été retiré de la carte.").format(number))
    return layer


# ----------------------------------------------------------------------
# Géotraitements
# ----------------------------------------------------------------------
def tool_values(step: Step, project, outputs: dict) -> dict:
    """Valeurs du formulaire de l'outil de géotraitement correspondant à l'étape."""
    a = step.arguments
    values = {"input": resolve_layer(a["layer"], project, outputs)}
    if "overlay" in a:
        values["overlay"] = resolve_layer(a["overlay"], project, outputs)
    if step.operation == "buffer":
        values["distance"] = float(a["distance"])
        values["dissolve"] = bool(a.get("merge"))
    elif step.operation == "dissolve":
        values["fields"] = list(a.get("fields", []))
    elif step.operation == "reproject":
        values["crs"] = a["crs"]
    elif step.operation == "by_commune":
        values["field"] = a.get("field", "")
    return values


def step_job(step: Step, project, outputs: dict):
    """Travail de géotraitement de l'étape (``None`` si ce n'est pas un géotraitement)."""
    if step.operation not in GEOPROCESSING_OPERATIONS:
        return None
    values = tool_values(step, project, outputs)
    try:
        return build_job(step.operation, values, bool(step.arguments.get("only_selected")))
    except GeoprocessingError as error:
        raise StepError(str(error)) from None


def finish_job(step: Step, job_result, project, outputs: dict) -> StepResult:
    """Ajoute la couche produite au projet et la retient pour les étapes suivantes."""
    layer = job_result.layer
    add_layer(project, layer)
    outputs[step.number] = layer
    message = tr("« {0} » ajoutée à la carte ({1} entité(s)).").format(
        layer.name(), job_result.feature_count)
    notes = " ".join(job_result.notes)
    return StepResult(message + (" " + notes if notes else ""), layer=layer,
                      table=job_result.table)


# ----------------------------------------------------------------------
# Exécution
# ----------------------------------------------------------------------
def execute_step(step: Step, project, outputs: dict, ask_path=None) -> StepResult:
    """Exécute une étape (les géotraitements de façon synchrone).

    ``ask_path(kind, suggested_name)`` demande où enregistrer un fichier
    (``kind`` : extension sans point) et retourne un chemin, ou ``""`` pour annuler.
    """
    try:
        return _execute(step, project, outputs, ask_path)
    except (GeoprocessingError, FieldEditError, LayoutExportError, ValueError) as error:
        raise StepError(str(error)) from None


def _execute(step: Step, project, outputs: dict, ask_path) -> StepResult:
    a = step.arguments
    op = step.operation
    if op in GEOPROCESSING_OPERATIONS:
        job = step_job(step, project, outputs)
        return finish_job(step, run_job(job, project=project), project, outputs)

    layer = resolve_layer(a["layer"], project, outputs) if "layer" in a else None
    only_selected = bool(a.get("only_selected"))

    if op == "select":
        count = select_by_expression(layer, a["expression"], a.get("selection_mode", "new"))
        return StepResult(tr("{0} entité(s) sélectionnée(s) dans « {1} ».").format(
            count, layer.name()))

    if op == "select_location":
        reference = resolve_layer(a["overlay"], project, outputs)
        try:
            count = select_by_location(layer, reference, a["method"],
                                       float(a.get("distance") or 0),
                                       a.get("selection_mode", "new"), project=project)
        except LocationError as error:
            raise StepError(str(error)) from None
        return StepResult(tr("{0} entité(s) sélectionnée(s) dans « {1} ».").format(
            count, layer.name()))

    if op == "statistics":
        if a.get("category_field"):
            headers, rows = statistics_by_category(layer, a["expression"], a["category_field"],
                                                   only_selected)
        else:
            headers = [tr("Statistique"), tr("Valeur")]
            rows = [list(pair) for pair in field_statistics(layer, a["expression"], only_selected)]
        return StepResult(tr("Statistiques de « {0} » calculées.").format(layer.name()),
                          table=(headers, rows))

    if op == "calculate_field":
        name = a["field"]
        created = layer.fields().indexOf(name) < 0
        if created:
            add_field(layer, name, a.get("field_type", "decimal"))
        result = calculate_field(layer, name, a["expression"], only_selected)
        message = tr("{0} valeur(s) calculée(s) dans le champ « {1} » de « {2} ».").format(
            result.updated, name, layer.name())
        if created:
            message += tr(" Champ créé.")
        if result.failed:
            message += tr(" {0} échec(s).").format(result.failed)
        message += tr(" Les modifications ne sont pas encore enregistrées "
                      "(onglet Édition → Enregistrer).")
        return StepResult(message)

    if op == "boundaries":
        return _boundaries(step, project, outputs)

    if op == "commune":
        try:
            layer = commune_layer(a["commune"])
        except BoundariesError as error:
            raise StepError(str(error)) from None
        add_layer(project, layer)
        outputs[step.number] = layer
        return StepResult(tr("« {0} » ajoutée à la carte.").format(layer.name()), layer=layer)

    if op == "flood_zones":
        water = resolve_layer(a["overlay"], project, outputs)
        path = _ask(ask_path, "tif", tr("zones_inondables"))
        try:
            result = flood_zones(layer, water, path,
                                 FloodSettings(method=a.get("method") or "distance"),
                                 project=project)
            flood_layer = load_result(result, tr("Zones inondables — {0}").format(layer.name()))
        except FloodError as error:
            raise StepError(str(error)) from None
        add_layer(project, flood_layer)
        outputs[step.number] = flood_layer
        notes = " ".join(result.notes)
        return StepResult(tr("Zones inondables enregistrées : {0}").format(result.path)
                          + (" " + notes if notes else ""), layer=flood_layer,
                          table=result.table(), path=result.path)

    if op in ("contours", "slope", "hillshade", "aspect"):
        return _relief(step, layer, project, outputs, ask_path)

    if op in ("streams", "watershed"):
        return _hydrology(step, layer, project, outputs, ask_path)

    if op in ("service_areas", "nearest_service"):
        return _access(step, layer, project, outputs)

    if op == "osm_extract":
        return _osm(step, project, outputs, ask_path)

    if op == "exposure":
        zones = resolve_layer(a["overlay"], project, outputs)
        try:
            exposed, table = exposure(layer, zones, project)
        except FloodError as error:
            raise StepError(str(error)) from None
        exposed.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
        add_layer(project, exposed)
        outputs[step.number] = exposed
        return StepResult(tr("« {0} » ajoutée à la carte.").format(exposed.name()),
                          layer=exposed, table=table)

    if op == "overlaps":
        label = "numero" if layer.fields().indexOf("numero") >= 0 else ""
        try:
            overlaps = find_overlaps(layer, label)
        except LandError as error:
            raise StepError(str(error)) from None
        if not overlaps:
            return StepResult(tr("Aucun chevauchement dans « {0} ».").format(layer.name()))
        result = overlaps_layer(overlaps, layer.crs().authid(),
                                tr("Chevauchements — {0}").format(layer.name()))
        style_overlaps(result)
        add_layer(project, result)
        headers = [tr("Parcelle A"), tr("Parcelle B"), tr("Surface (m²)")]
        rows = [[o.first, o.second, round(o.area, 2)] for o in overlaps]
        return StepResult(tr("{0} chevauchement(s) dans « {1} ».").format(
            len(overlaps), layer.name()), layer=result, table=(headers, rows),
            zoom_layer=result)

    if op == "check_layer":
        try:
            issues = check_layer(layer, project=project)
        except QualityError as error:
            raise StepError(str(error)) from None
        headers = [tr("Anomalie"), tr("Entités"), tr("Détail")]
        rows = [[i.label, ", ".join(i.features), i.detail] for i in issues]
        if not any(issue.point is not None for issue in issues):
            return StepResult(tr("« {0} » : {1}").format(layer.name(), summary(issues)),
                              table=(headers, rows) if rows else None)
        result = issues_layer(issues, layer.crs(), tr("Anomalies — {0}").format(layer.name()))
        result.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
        add_layer(project, result)
        return StepResult(tr("« {0} » : {1}").format(layer.name(), summary(issues)),
                          layer=result, table=(headers, rows), zoom_layer=result)

    if op == "repair":
        try:
            result, report = repair_layer(layer)
        except QualityError as error:
            raise StepError(str(error)) from None
        add_layer(project, result)
        outputs[step.number] = result
        return StepResult(tr("« {0} » ajoutée à la carte. {1}").format(
            result.name(), report.text()), layer=result)

    if op in ("zonal_statistics", "clip_raster"):
        return _raster_step(step, layer, project, outputs, ask_path)

    if op == "style":
        return _style(step, layer)

    if op == "labels":
        try:
            apply_labels(layer, a.get("field"))
        except StyleError as error:
            raise StepError(str(error)) from None
        if a.get("field"):
            return StepResult(tr("Étiquettes « {0} » affichées sur « {1} ».")
                              .format(a["field"], layer.name()))
        return StepResult(tr("Étiquettes retirées de « {0} ».").format(layer.name()))

    if op == "zoom":
        return StepResult(tr("Carte centrée sur « {0} ».").format(layer.name()), zoom_layer=layer)

    if op == "export_layer":
        path = _ask(ask_path, a["format"], layer.name())
        source = export_layer(layer, path, only_selected)
        written = source.split("|")[0]
        return StepResult(tr("« {0} » exportée : {1}").format(layer.name(), written), path=written)

    if op == "layout":
        crs = project.crs()
        settings = LayoutSettings(name=unique_layout_name(project), title=a.get("title") or "",
                                  crs_authid=crs.authid(), show_grid=bool(a.get("grid")))
        if layer is not None:
            extent = layer_extent_in_crs(layer, crs, project)
            if extent is not None:
                extent.scale(1.05)
                settings.extent = (extent.xMinimum(), extent.yMinimum(),
                                   extent.xMaximum(), extent.yMaximum())
        layout = save_layout(project, settings)
        path = _ask(ask_path, a["format"], settings.title or settings.name)
        written = export_pdf(layout, path) if a["format"] == "pdf" else export_png(layout, path)
        return StepResult(tr("Mise en page « {0} » enregistrée dans le projet et exportée : {1}")
                          .format(settings.name, written), path=written)

    raise StepError(tr("Opération non prise en charge : {0}.").format(op))


def _style(step: Step, layer) -> StepResult:
    """Symbologie demandée à Kpanlingan (module 13)."""
    a = step.arguments
    mode = a["style_mode"]
    try:
        if mode == "raster":
            low, high = apply_raster_ramp(layer, a.get("ramp", "relief"))
            return StepResult(tr("Dégradé appliqué à « {0} » ({1} à {2}).").format(
                layer.name(), format_number(low, 1), format_number(high, 1)))
        style = current_style(layer)
        if a.get("color"):
            style.color = a["color"]
        if mode == "categories":
            count = apply_categories(layer, a["field"], style)
            return StepResult(tr("« {0} » colorée en {1} catégorie(s) de « {2} ».")
                              .format(layer.name(), count, a["field"]))
        if mode == "classes":
            bounds = apply_classes(layer, a["field"], a.get("method", "jenks"),
                                   int(a.get("classes", 5)), a.get("ramp", "oranges"), style)
            return StepResult(tr("« {0} » colorée en {1} classe(s) de « {2} ».")
                              .format(layer.name(), len(bounds), a["field"]))
        apply_single(layer, style)
        return StepResult(tr("« {0} » dessinée d'une seule couleur.").format(layer.name()))
    except StyleError as error:
        raise StepError(str(error)) from None


def _boundaries(step: Step, project, outputs: dict) -> StepResult:
    """Limites du Bénin : réutilise la couche si elle est déjà dans le projet."""
    level = step.arguments["level"]
    for layer in project.mapLayers().values():
        if layer.customProperty(BOUNDARIES_PROPERTY, "") == level:
            outputs[step.number] = layer
            return StepResult(tr("« {0} » est déjà dans la carte.").format(layer.name()),
                              layer=layer)
    try:
        layer = load_boundaries(level)
    except BoundariesError as error:
        raise StepError(str(error)) from None
    add_layer(project, layer)
    outputs[step.number] = layer
    return StepResult(tr("« {0} » ajoutée à la carte.").format(layer.name()), layer=layer)


def _relief(step: Step, dem, project, outputs: dict, ask_path) -> StepResult:
    """Courbes de niveau (GeoPackage), pentes ou ombrage (GeoTIFF)."""
    a = step.arguments
    op = step.operation
    names = {"contours": tr("courbes_niveau"), "slope": tr("pentes"), "hillshade": tr("ombrage"),
             "aspect": tr("exposition")}
    path = _ask(ask_path, "gpkg" if op == "contours" else "tif",
                f"{names[op]}_{dem.name()}")
    try:
        if op == "contours":
            layer = contours(dem, path, float(a["distance"]))
        elif op == "slope":
            layer = slope(dem, path, a.get("method", "percent"))
        elif op == "aspect":
            layer = aspect(dem, path)
        else:
            layer = hillshade(dem, path)
    except ReliefError as error:
        raise StepError(str(error)) from None
    add_layer(project, layer)
    outputs[step.number] = layer
    return StepResult(tr("« {0} » ajoutée à la carte ({1}).").format(
        layer.name(), layer.source().split("|")[0]), layer=layer,
        path=layer.source().split("|")[0])


def _hydrology(step: Step, dem, project, outputs: dict, ask_path) -> StepResult:
    """Module 21 : cours d'eau ou bassins versants (GeoPackage)."""
    from cafoui.core import hydrology
    from cafoui.core.layers import name_field

    a = step.arguments
    threshold = float(a.get("distance") or hydrology.DEFAULT_THRESHOLD_KM2)
    try:
        if step.operation == "streams":
            path = _ask(ask_path, "gpkg", f"{tr('cours_eau')}_{dem.name()}")
            layers, result = hydrology.run(dem, path, "streams", threshold_km2=threshold)
        else:
            outlets = []
            if a.get("overlay"):
                points = resolve_layer(a["overlay"], project, outputs)
                outlets = hydrology.outlets_from_layer(points, dem, name_field(points),
                                                       bool(a.get("only_selected")), project)
            path = _ask(ask_path, "gpkg", f"{tr('bassins_versants')}_{dem.name()}")
            layers, result = hydrology.run(dem, path, "basins", threshold_km2=threshold,
                                           outlets=outlets)
    except hydrology.HydrologyError as error:
        raise StepError(str(error)) from None
    for layer in layers:
        add_layer(project, layer)
    layer = layers[-1]
    outputs[step.number] = layer
    table = None
    if result.task == "basins":
        table = ([tr("Bassin"), tr("Surface (km²)")],
                 [[name, round(area, 3)] for name, area in result.areas_km2])
    return StepResult(tr("« {0} » ajoutée à la carte. {1}").format(layer.name(), result.message()),
                      layer=layer, table=table, path=result.path, zoom_layer=layer)


def _osm(step: Step, project, outputs: dict, ask_path) -> StepResult:
    """Module 23 : couches tirées du dernier extrait OpenStreetMap choisi. ``@N``
    désigne la couche du premier thème demandé."""
    from cafoui.core import osm
    from cafoui.core.benin import normalize

    a = step.arguments
    source = osm.last_source()
    if not source or not os.path.isfile(source):
        raise StepError(tr("Choisissez d'abord l'extrait OpenStreetMap (.osm.pbf) : "
                           "Insérer → OpenStreetMap."))
    themes = a.get("themes") or list(osm.DEFAULT_THEMES)
    try:
        if a.get("commune"):
            zone = osm.zone_from_commune(a["commune"])
            name = "osm_" + normalize(a["commune"]).replace(" ", "_")
        elif a.get("overlay"):
            zone_layer = resolve_layer(a["overlay"], project, outputs)
            zone = osm.zone_from_layer(zone_layer, bool(a.get("only_selected")), project)
            name = "osm_" + normalize(zone_layer.name()).replace(" ", "_")
        else:
            zone, name = None, "osm"
        path = _ask(ask_path, "gpkg", name)
        layers, result = osm.run(source, path, themes, zone)
    except osm.OsmError as error:
        raise StepError(str(error)) from None
    by_theme = {layer.customProperty(osm.OSM_PROPERTY): layer for layer in layers}
    for layer in layers:
        add_layer(project, layer)
    first = next((by_theme[key] for key in themes if key in by_theme), None)
    if first is not None:
        outputs[step.number] = first
    table = ([tr("Thème"), tr("Objets")],
             [[osm.theme_title(key), count] for key, count in result.counts.items()])
    return StepResult(result.message(), layer=first, table=table, path=result.path,
                      zoom_layer=first)


def _access(step: Step, layer, project, outputs: dict) -> StepResult:
    """Module 22 : zones desservies ou service le plus proche, par la route (couches
    temporaires)."""
    from cafoui.core import network
    from cafoui.core.layers import name_field

    a = step.arguments
    roads = resolve_layer(a["roads"], project, outputs)
    method = a.get("method") or "distance"
    scale = 1000 if method == "distance" else 1          # km → m ; minutes telles quelles
    settings = network.NetworkSettings(method, network.guess_speed_field(roads))
    only_selected = bool(a.get("only_selected"))
    try:
        if step.operation == "service_areas":
            thresholds = [value * scale for value in a.get("thresholds") or
                          DEFAULT_ACCESS_THRESHOLDS[method]]
            lines, zones, report = network.service_areas(roads, layer, thresholds, settings,
                                                         only_selected, project=project)
            add_layer(project, zones)
            add_layer(project, lines)
            outputs[step.number] = zones
            return StepResult(report.message(), layer=zones, zoom_layer=zones)
        services = resolve_layer(a["overlay"], project, outputs)
        threshold = a.get("distance")
        result, report = network.nearest_service(
            roads, layer, services, settings,
            threshold * scale if threshold is not None else None,
            a.get("field") or name_field(services), only_selected, project)
    except network.NetworkError as error:
        raise StepError(str(error)) from None
    add_layer(project, result)
    outputs[step.number] = result
    return StepResult(report.message(), layer=result, table=report.table())


def _raster_step(step: Step, layer, project, outputs: dict, ask_path) -> StepResult:
    """Module 20 : statistiques zonales et découpe d'un raster."""
    from cafoui.core.layers import name_field
    from cafoui.core.raster import (
        RasterError,
        clip_raster,
        clip_raster_to_commune,
        zonal_statistics,
    )

    a = step.arguments
    overlay = resolve_layer(a["overlay"], project, outputs) if a.get("overlay") else None
    only_selected = bool(a.get("only_selected"))
    try:
        if step.operation == "zonal_statistics":
            stats = ("mean", "min", "max", "count")
            result, report = zonal_statistics(layer, overlay, stats=stats,
                                              only_selected=only_selected, project=project)
            result.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
            add_layer(project, result)
            outputs[step.number] = result
            label = name_field(result) or ""
            names = report.fields
            headers = ([label] if label else []) + [tr("Moyenne"), tr("Minimum"), tr("Maximum"),
                                                    tr("Nombre de cellules")]
            rows = []
            for feature in result.getFeatures():
                row = [feature[label]] if label else []
                for name, stat in zip(names, stats):
                    value = feature[name]
                    row.append(None if value is None else
                               (value if stat == "count" else round(float(value), 2)))
                rows.append(row)
            return StepResult(tr("« {0} » ajoutée. {1}").format(result.name(), report.message()),
                              layer=result, table=(headers, rows))
        path = _ask(ask_path, "tif", f"{layer.name()}_decoupe")
        if a.get("commune"):
            result = clip_raster_to_commune(layer, a["commune"], path, project)
        else:
            result = clip_raster(layer, path, overlay, only_selected, project=project)
    except RasterError as error:
        raise StepError(str(error)) from None
    add_layer(project, result)
    outputs[step.number] = result
    return StepResult(tr("« {0} » ajoutée à la carte ({1}).").format(
        result.name(), result.source().split("|")[0]), layer=result,
        path=result.source().split("|")[0], zoom_layer=result)


def _ask(ask_path, kind: str, suggested: str) -> str:
    if ask_path is None:
        raise StepError(tr("Aucun fichier de destination."))
    safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in suggested).strip() or "export"
    path = ask_path(kind, safe)
    if not path:
        raise StepCancelled()
    if not os.path.splitext(path)[1]:
        path += "." + kind
    return path
