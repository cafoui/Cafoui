"""Symbologie et étiquettes : l'apparence des couches sur la carte.

Quatre façons de dessiner une couche vecteur :
- **symbole unique** : toutes les entités pareilles (couleur, contour, taille) ;
- **catégories** : une couleur par valeur d'un champ (ex. type de sol) ;
- **classes** : un dégradé selon un champ numérique (ex. population),
  découpé en intervalles égaux, quantiles ou seuils naturels (Jenks) ;
- **étiquettes** : le texte d'un champ écrit sur la carte.
Pour un raster (ex. un MNT) : **dégradé de couleurs** entre deux valeurs.
Un style peut être enregistré dans un fichier .qml et réappliqué à une
autre couche (même d'un autre projet).

Tout passe par les « renderers » de QGIS ; le style est donc enregistré dans
le projet (.qgz) et repris par la légende de la mise en page.
Les palettes ci-dessous sont des choix originaux de Cafoui.
"""

import os
import re
from dataclasses import dataclass

from qgis.core import (
    Qgis,
    QgsCategorizedSymbolRenderer,
    QgsClassificationEqualInterval,
    QgsClassificationJenks,
    QgsClassificationQuantile,
    QgsColorRampShader,
    QgsFillSymbol,
    QgsGradientColorRamp,
    QgsGradientStop,
    QgsGraduatedSymbolRenderer,
    QgsLineSymbol,
    QgsMapLayer,
    QgsMarkerSymbol,
    QgsPalLayerSettings,
    QgsRasterLayer,
    QgsRasterShader,
    QgsRenderContext,
    QgsRendererCategory,
    QgsSingleBandPseudoColorRenderer,
    QgsSingleSymbolRenderer,
    QgsTextBufferSettings,
    QgsTextFormat,
    QgsVectorLayer,
    QgsVectorLayerSimpleLabeling,
)
from qgis.PyQt.QtGui import QColor

from cafoui.core.i18n import tr, tr_noop


class StyleError(Exception):
    """Erreur de symbologie, avec un message en français pour l'utilisateur."""


# Couleurs bien distinctes pour les catégories (choix original Cafoui).
PALETTE = (
    "#2f7fc1", "#e8743b", "#3a9e5a", "#c8414b", "#8d6cc2", "#c79a2e",
    "#2bb3b1", "#d665a6", "#6b8e23", "#7f6a5a", "#4f5fbf", "#e0b84a",
)

# Dégradés : clé → (libellé, couleurs de départ, intermédiaires…, d'arrivée).
COLOR_RAMPS = {
    "oranges": (tr_noop("Orangés"), ("#fdeee0", "#f4a261", "#a4410a")),
    "bleus": (tr_noop("Bleus"), ("#eaf3fb", "#6aa8d8", "#123f73")),
    "verts": (tr_noop("Verts"), ("#eef7e8", "#7cc06a", "#1d5b28")),
    "rouges": (tr_noop("Rouges"), ("#fde8e6", "#e8695b", "#8a1511")),
    "vert_rouge": (tr_noop("Vert → jaune → rouge"), ("#2e8b57", "#f3e27a", "#c0392b")),
    "ndvi": (tr_noop("NDVI (rouge → jaune → vert)"), ("#a50026", "#f4e98a", "#1a9850")),
    "relief": (tr_noop("Relief (vert → brun → blanc)"),
               ("#3f8f4f", "#c9d77a", "#c08a4a", "#7a5a3a", "#f7f7f2")),
}

# Méthodes de découpage en classes : clé → (libellé, classe QGIS).
CLASS_METHODS = {
    "jenks": (tr_noop("Seuils naturels (Jenks)"), QgsClassificationJenks),
    "quantile": (tr_noop("Quantiles (effectifs égaux)"), QgsClassificationQuantile),
    "equal": (tr_noop("Intervalles égaux"), QgsClassificationEqualInterval),
}

MAX_CATEGORIES = 50       # au-delà, les valeurs restantes vont dans « Autres »
MIN_CLASSES, MAX_CLASSES = 2, 12


@dataclass
class SymbolStyle:
    """Apparence d'un symbole (tailles et épaisseurs en millimètres)."""

    color: str = "#4a90c2"
    outline_color: str = "#303030"
    outline_width: float = 0.3
    size: float = 2.6            # diamètre des points
    opacity: float = 1.0         # opacité de la couche, de 0 à 1


# ----------------------------------------------------------------------
# Symboles
# ----------------------------------------------------------------------
def make_symbol(layer: QgsVectorLayer, style: SymbolStyle, color: str = None):
    """Symbole adapté au type de géométrie de ``layer`` (``color`` remplace la couleur)."""
    fill = QColor(color or style.color)
    outline = QColor(style.outline_color)
    geometry = layer.geometryType()
    if geometry == Qgis.GeometryType.Point:
        symbol = QgsMarkerSymbol.createSimple({"name": "circle", "size": str(style.size)})
        symbol.setColor(fill)
        symbol.symbolLayer(0).setStrokeColor(outline)
        symbol.symbolLayer(0).setStrokeWidth(style.outline_width)
    elif geometry == Qgis.GeometryType.Line:
        symbol = QgsLineSymbol.createSimple({"line_width": str(max(style.outline_width, 0.26))})
        symbol.setColor(fill)
    elif geometry == Qgis.GeometryType.Polygon:
        symbol = QgsFillSymbol.createSimple({})
        symbol.setColor(fill)
        symbol.symbolLayer(0).setStrokeColor(outline)
        symbol.symbolLayer(0).setStrokeWidth(style.outline_width)
    else:
        raise StyleError(tr("« {0} » n'a pas de géométrie : rien à dessiner.")
                         .format(layer.name()))
    return symbol


def _check_vector(layer) -> None:
    if not isinstance(layer, QgsVectorLayer) or not layer.isSpatial():
        raise StyleError(tr("Choisissez une couche vecteur avec des géométries."))


def _finish(layer: QgsVectorLayer, renderer, style: SymbolStyle) -> None:
    layer.setRenderer(renderer)
    layer.setOpacity(min(max(style.opacity, 0.0), 1.0))
    layer.triggerRepaint()
    layer.emitStyleChanged()


def style_kind(layer) -> str:
    """« single », « categories », « classes », « raster » ou "" (autre style)."""
    if isinstance(layer, QgsRasterLayer):
        return "raster"
    renderer = layer.renderer() if isinstance(layer, QgsVectorLayer) else None
    if isinstance(renderer, QgsGraduatedSymbolRenderer):
        return "classes"
    if isinstance(renderer, QgsCategorizedSymbolRenderer):
        return "categories"
    if isinstance(renderer, QgsSingleSymbolRenderer):
        return "single"
    return ""


def current_style(layer: QgsVectorLayer) -> SymbolStyle:
    """Lit l'apparence actuelle (symbole unique, ou symbole de base des classes)."""
    style = SymbolStyle(opacity=layer.opacity())
    renderer = layer.renderer()
    symbol = None
    if isinstance(renderer, QgsSingleSymbolRenderer):
        symbol = renderer.symbol()
    elif isinstance(renderer, (QgsCategorizedSymbolRenderer, QgsGraduatedSymbolRenderer)):
        symbols = renderer.symbols(QgsRenderContext())
        symbol = symbols[0] if symbols else None
    if symbol is None:
        return style
    if isinstance(renderer, QgsSingleSymbolRenderer):
        style.color = symbol.color().name()
    layer_symbol = symbol.symbolLayer(0)
    if isinstance(symbol, QgsMarkerSymbol):
        style.size = round(symbol.size(), 2)
    if isinstance(symbol, QgsLineSymbol):
        style.outline_width = round(symbol.width(), 2)
    elif hasattr(layer_symbol, "strokeColor"):
        style.outline_color = layer_symbol.strokeColor().name()
        style.outline_width = round(layer_symbol.strokeWidth(), 2)
    return style


def apply_single(layer: QgsVectorLayer, style: SymbolStyle) -> None:
    """Toutes les entités avec le même symbole."""
    _check_vector(layer)
    _finish(layer, QgsSingleSymbolRenderer(make_symbol(layer, style)), style)


# ----------------------------------------------------------------------
# Catégories
# ----------------------------------------------------------------------
def unique_values(layer: QgsVectorLayer, field_name: str) -> list:
    """Valeurs distinctes d'un champ, triées (la valeur nulle à la fin)."""
    index = layer.fields().indexOf(field_name)
    if index < 0:
        raise StyleError(tr("Champ inconnu : {0}").format(field_name))
    values = [value for value in layer.uniqueValues(index)]
    present = [value for value in values if value is not None and not _is_null(value)]
    nulls = len(values) - len(present)
    try:
        present.sort()
    except TypeError:
        present.sort(key=str)
    return present + [None] * min(nulls, 1)


def _is_null(value) -> bool:
    return hasattr(value, "isNull") and value.isNull()


def apply_categories(layer: QgsVectorLayer, field_name: str, style: SymbolStyle = None) -> int:
    """Une couleur par valeur du champ ; retourne le nombre de catégories.

    Au-delà de ``MAX_CATEGORIES`` valeurs, les suivantes sont regroupées
    dans une catégorie « Autres valeurs » grise.
    """
    _check_vector(layer)
    style = style or current_style(layer)
    values = unique_values(layer, field_name)
    if not values:
        raise StyleError(tr("Le champ « {0} » est vide.").format(field_name))
    categories = []
    for position, value in enumerate(values[:MAX_CATEGORIES]):
        color = PALETTE[position % len(PALETTE)] if value is not None else "#bdbdbd"
        label = str(value) if value is not None else tr("(sans valeur)")
        categories.append(QgsRendererCategory(value, make_symbol(layer, style, color), label))
    if len(values) > MAX_CATEGORIES:
        # Valeur vide : la catégorie « toutes les autres valeurs » de QGIS.
        categories.append(QgsRendererCategory("", make_symbol(layer, style, "#9e9e9e"),
                                              tr("Autres valeurs")))
    _finish(layer, QgsCategorizedSymbolRenderer(field_name, categories), style)
    return len(categories)


# ----------------------------------------------------------------------
# Classes (dégradé sur un champ numérique)
# ----------------------------------------------------------------------
def make_ramp(ramp_key: str) -> QgsGradientColorRamp:
    """Dégradé de couleurs ``COLOR_RAMPS[ramp_key]``."""
    if ramp_key not in COLOR_RAMPS:
        raise StyleError(tr("Dégradé inconnu : {0}").format(ramp_key))
    colors = [QColor(code) for code in COLOR_RAMPS[ramp_key][1]]
    stops = [QgsGradientStop(position / (len(colors) - 1), color)
             for position, color in enumerate(colors[1:-1], start=1)]
    return QgsGradientColorRamp(colors[0], colors[-1], False, stops)


def apply_classes(layer: QgsVectorLayer, field_name: str, method: str = "jenks",
                  classes: int = 5, ramp_key: str = "oranges",
                  style: SymbolStyle = None) -> list:
    """Dégradé selon un champ numérique ; retourne les bornes [(min, max), …].

    Il peut y avoir moins de classes que demandé si le champ a peu de valeurs.
    """
    _check_vector(layer)
    field = layer.fields().field(field_name) if field_name in layer.fields().names() else None
    if field is None:
        raise StyleError(tr("Champ inconnu : {0}").format(field_name))
    if not field.isNumeric():
        raise StyleError(tr("« {0} » n'est pas un champ numérique : utilisez plutôt "
                            "les catégories.").format(field_name))
    if method not in CLASS_METHODS:
        raise StyleError(tr("Méthode de classement inconnue : {0}").format(method))
    if not MIN_CLASSES <= classes <= MAX_CLASSES:
        raise StyleError(tr("Choisissez entre {0} et {1} classes.")
                         .format(MIN_CLASSES, MAX_CLASSES))
    style = style or current_style(layer)
    renderer = QgsGraduatedSymbolRenderer(field_name)
    renderer.setSourceSymbol(make_symbol(layer, style))
    renderer.setSourceColorRamp(make_ramp(ramp_key))
    renderer.setClassificationMethod(CLASS_METHODS[method][1]())
    renderer.updateClasses(layer, classes)
    if not renderer.ranges():
        raise StyleError(tr("Le champ « {0} » n'a pas de valeurs à classer.")
                         .format(field_name))
    # Avec peu de valeurs distinctes, QGIS peut produire des classes vides
    # (« 0 - 0 ») : on les retire, puis on répartit le dégradé sur les autres.
    for index in reversed(range(len(renderer.ranges()))):
        item = renderer.ranges()[index]
        if len(renderer.ranges()) > 1 and item.lowerValue() == item.upperValue():
            renderer.deleteClass(index)
    renderer.updateColorRamp(make_ramp(ramp_key))
    _finish(layer, renderer, style)
    return [(item.lowerValue(), item.upperValue()) for item in renderer.ranges()]


# ----------------------------------------------------------------------
# Liste des classes ou catégories (pour les modifier une à une)
# ----------------------------------------------------------------------
def legend_items(layer) -> list:
    """[(libellé, couleur « #rrggbb »), …] des catégories ou classes de la couche."""
    renderer = layer.renderer() if isinstance(layer, QgsVectorLayer) else None
    if isinstance(renderer, QgsCategorizedSymbolRenderer):
        return [(item.label(), item.symbol().color().name()) for item in renderer.categories()]
    if isinstance(renderer, QgsGraduatedSymbolRenderer):
        return [(item.label(), item.symbol().color().name()) for item in renderer.ranges()]
    return []


def set_item(layer: QgsVectorLayer, index: int, color: str = None, label: str = None) -> None:
    """Change la couleur et/ou le libellé de la catégorie ou classe ``index``."""
    renderer = layer.renderer()
    if isinstance(renderer, QgsCategorizedSymbolRenderer):
        items, update_symbol, update_label = (renderer.categories(),
                                              renderer.updateCategorySymbol,
                                              renderer.updateCategoryLabel)
    elif isinstance(renderer, QgsGraduatedSymbolRenderer):
        items, update_symbol, update_label = (renderer.ranges(),
                                              renderer.updateRangeSymbol,
                                              renderer.updateRangeLabel)
    else:
        raise StyleError(tr("Cette couche n'a ni catégories ni classes."))
    if not 0 <= index < len(items):
        raise StyleError(tr("Cette catégorie n'existe pas."))
    if color is not None:
        symbol = items[index].symbol().clone()
        symbol.setColor(QColor(color))
        update_symbol(index, symbol)
    if label is not None:
        update_label(index, label)
    layer.triggerRepaint()
    layer.emitStyleChanged()


# ----------------------------------------------------------------------
# Étiquettes
# ----------------------------------------------------------------------
def apply_labels(layer: QgsVectorLayer, field_name: str = None, size: float = 9,
                 color: str = "#202020", halo: bool = True) -> None:
    """Écrit le champ ``field_name`` sur la carte ; ``None`` retire les étiquettes."""
    _check_vector(layer)
    if not field_name:
        layer.setLabelsEnabled(False)
        layer.setLabeling(None)
        layer.triggerRepaint()
        return
    if field_name not in layer.fields().names():
        raise StyleError(tr("Champ inconnu : {0}").format(field_name))
    text_format = QgsTextFormat()
    text_format.setSize(size)
    text_format.setColor(QColor(color))
    buffer = QgsTextBufferSettings()
    buffer.setEnabled(halo)
    buffer.setSize(0.8)
    buffer.setColor(QColor("white"))
    text_format.setBuffer(buffer)
    settings = QgsPalLayerSettings()
    settings.fieldName = field_name
    settings.isExpression = False
    settings.setFormat(text_format)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(settings))
    layer.setLabelsEnabled(True)
    layer.triggerRepaint()


def label_settings(layer: QgsVectorLayer) -> dict:
    """Réglages actuels des étiquettes : {"field", "size", "color", "halo"}."""
    result = {"field": "", "size": 9.0, "color": "#202020", "halo": True}
    labeling = layer.labeling() if layer.labelsEnabled() else None
    if isinstance(labeling, QgsVectorLayerSimpleLabeling):
        settings = labeling.settings()
        text_format = settings.format()
        result.update(field=settings.fieldName, size=text_format.size(),
                      color=text_format.color().name(),
                      halo=text_format.buffer().enabled())
    return result


# ----------------------------------------------------------------------
# Raster : dégradé de couleurs (ex. MNT)
# ----------------------------------------------------------------------
def raster_range(layer: QgsRasterLayer, band: int = 1) -> tuple:
    """(minimum, maximum) de la bande ``band``."""
    stats = layer.dataProvider().bandStatistics(band)
    return stats.minimumValue, stats.maximumValue


def apply_raster_ramp(layer: QgsRasterLayer, ramp_key: str = "relief", band: int = 1,
                      minimum: float = None, maximum: float = None,
                      classes: int = 0) -> tuple:
    """Dégradé continu (``classes`` = 0) ou par paliers ; retourne (min, max) utilisés."""
    if not isinstance(layer, QgsRasterLayer) or not layer.isValid():
        raise StyleError(tr("Choisissez une couche raster."))
    if not 1 <= band <= layer.bandCount():
        raise StyleError(tr("La bande {0} n'existe pas.").format(band))
    low, high = raster_range(layer, band)
    minimum = low if minimum is None else minimum
    maximum = high if maximum is None else maximum
    if not minimum < maximum:
        raise StyleError(tr("Le minimum doit être inférieur au maximum."))
    ramp_shader = QgsColorRampShader(minimum, maximum)
    ramp_shader.setSourceColorRamp(make_ramp(ramp_key))
    if classes:
        ramp_shader.setColorRampType(QgsColorRampShader.Type.Discrete)
        ramp_shader.setClassificationMode(QgsColorRampShader.ClassificationMode.EqualInterval)
        ramp_shader.classifyColorRamp(classes + 1, band, layer.extent(), layer.dataProvider())
    else:
        ramp_shader.setColorRampType(QgsColorRampShader.Type.Interpolated)
        ramp_shader.classifyColorRamp(5, band, layer.extent(), layer.dataProvider())
    shader = QgsRasterShader()
    shader.setRasterShaderFunction(ramp_shader)
    renderer = QgsSingleBandPseudoColorRenderer(layer.dataProvider(), band, shader)
    renderer.setClassificationMin(minimum)
    renderer.setClassificationMax(maximum)
    layer.setRenderer(renderer)
    layer.triggerRepaint()
    layer.emitStyleChanged()
    return minimum, maximum


# ----------------------------------------------------------------------
# Fichiers de style (.qml)
# ----------------------------------------------------------------------
def _style_categories():
    """Symbologie, étiquettes et rendu seulement : ni les champs ni les formulaires."""
    category = QgsMapLayer.StyleCategory
    return category.Symbology | category.Labeling | category.Rendering


def _geometry_code(layer: QgsVectorLayer) -> int:
    """Code du type de géométrie écrit dans un .qml (0 point, 1 ligne, 2 polygone)."""
    kind = layer.geometryType()
    return int(getattr(kind, "value", kind))


def _style_geometry(path: str):
    """Type de géométrie noté dans un fichier .qml, ou ``None`` s'il n'y en a pas."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            match = re.search(r"<layerGeometryType>(\d+)</layerGeometryType>", handle.read())
    except OSError:
        return None
    return int(match.group(1)) if match else None


def save_style(layer, path: str) -> str:
    """Enregistre le style de ``layer`` dans un fichier .qml ; retourne le chemin écrit."""
    if not path.lower().endswith(".qml"):
        path += ".qml"
    _message, ok = layer.saveNamedStyle(path, _style_categories())
    if not ok:
        raise StyleError(tr("Impossible d'enregistrer le style dans {0}.").format(path))
    return path


def load_style(layer, path: str) -> list:
    """Applique le style d'un fichier .qml ; retourne des avertissements (en français)."""
    if not os.path.isfile(path):
        raise StyleError(tr("Fichier introuvable : {0}").format(path))
    expected = _style_geometry(path)
    if isinstance(layer, QgsVectorLayer) and expected not in (None, _geometry_code(layer)):
        raise StyleError(tr("Ce style a été fait pour un autre type de géométrie "
                            "(points, lignes ou polygones)."))
    _message, ok = layer.loadNamedStyle(path, _style_categories())
    if not ok:
        raise StyleError(tr("Ce fichier n'est pas un style lisible : {0}").format(path))
    layer.triggerRepaint()
    layer.emitStyleChanged()
    warnings = []
    renderer = layer.renderer() if isinstance(layer, QgsVectorLayer) else None
    if isinstance(renderer, (QgsCategorizedSymbolRenderer, QgsGraduatedSymbolRenderer)):
        field_name = renderer.classAttribute()
        if field_name not in layer.fields().names():
            warnings.append(tr("Le style colore selon le champ « {0} », absent de « {1} » : "
                               "les entités risquent de ne pas s'afficher.")
                            .format(field_name, layer.name()))
    labels = label_settings(layer) if isinstance(layer, QgsVectorLayer) else {}
    if labels.get("field") and labels["field"] not in layer.fields().names():
        warnings.append(tr("Les étiquettes utilisent le champ « {0} », absent de « {1} ».")
                        .format(labels["field"], layer.name()))
    return warnings
