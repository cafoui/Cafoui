"""Relief : courbes de niveau, pentes, ombrage et profil en long à partir d'un MNT.

Le calcul passe par GDAL (``gdal.ContourGenerateEx`` et ``gdal.DEMProcessing``),
chargé seulement à l'usage pour garder un démarrage rapide.

- **Courbes de niveau** : un GeoPackage de lignes avec un champ ``altitude`` ;
  une courbe sur cinq est « maîtresse » (trait plus épais, cotée).
- **Pentes** : en pourcentage ou en degrés.
- **Ombrage** : relief éclairé (soleil au nord-ouest par défaut), à poser
  sous les autres couches ou en transparence sur le MNT.
- **Exposition** : direction vers laquelle regarde chaque versant (8 directions).
- **Profil en long** : altitudes lues le long d'une ligne, distances au sol.

Un MNT en degrés (EPSG:4326) est accepté : GDAL reçoit alors l'échelle
« mètres par degré » pour que les pentes restent justes.
"""

import os
from dataclasses import dataclass, field

from qgis.core import (
    QgsContrastEnhancement,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsDistanceArea,
    QgsGeometry,
    QgsLineSymbol,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsRuleBasedRenderer,
    QgsSingleBandGrayRenderer,
    QgsVectorLayer,
)
from qgis.PyQt.QtGui import QColor

from cafoui.core.formatting import format_number
from cafoui.core.i18n import tr, tr_noop

CONTOURS_PROPERTY = "cafoui/contours"
# Rasters calculés ici (« slope », « hillshade », « aspect ») : ce ne sont pas des MNT.
RELIEF_PROPERTY = "cafoui/relief"
MASTER_EVERY = 5               # une courbe maîtresse toutes les 5 courbes
MAX_LEVELS = 2000              # au-delà, l'intervalle est trop petit pour le MNT
MAX_CELLS = 40_000_000         # même limite que le module inondation (PC modestes)
METRES_PER_DEGREE = 111_120    # échelle pour un MNT en degrés
SLOPE_UNITS = ("percent", "degrees")
PROFILE_MAX_SAMPLES = 1000


class ReliefError(Exception):
    """Erreur expliquée à l'utilisateur, en français."""


# ----------------------------------------------------------------------
# Vérifications communes
# ----------------------------------------------------------------------
def dem_path(dem: QgsRasterLayer) -> str:
    """Chemin du fichier du MNT ; refuse ce que GDAL ne peut pas lire."""
    if not isinstance(dem, QgsRasterLayer) or not dem.isValid():
        raise ReliefError(tr("Choisissez un modèle numérique de terrain (raster) valide."))
    if dem.providerType() != "gdal":
        raise ReliefError(tr("« {0} » n'est pas un fichier raster (ex. GeoTIFF).")
                          .format(dem.name()))
    if dem.width() * dem.height() > MAX_CELLS:
        raise ReliefError(tr("« {0} » est trop grand pour ce calcul ({1} cellules) : "
                             "découpez-le d'abord sur votre zone.")
                          .format(dem.name(), format_number(dem.width() * dem.height())))
    return dem.source().split("|")[0]


def _output(path: str, extension: str) -> str:
    if not path:
        raise ReliefError(tr("Choisissez le fichier du résultat."))
    if not path.lower().endswith(extension):
        path += extension
    folder = os.path.dirname(os.path.abspath(path))
    if not os.path.isdir(folder):
        raise ReliefError(tr("Le dossier « {0} » n'existe pas.").format(folder))
    return path


def _scale(dem: QgsRasterLayer) -> float:
    """Rapport entre unités horizontales et mètres (1 en UTM)."""
    return METRES_PER_DEGREE if dem.crs().isGeographic() else 1.0


# ----------------------------------------------------------------------
# Courbes de niveau
# ----------------------------------------------------------------------
def contours(dem: QgsRasterLayer, output_path: str, interval: float,
             base: float = 0.0) -> QgsVectorLayer:
    """Courbes de niveau tous les ``interval`` mètres, dans un GeoPackage."""
    from osgeo import gdal, ogr, osr

    source = dem_path(dem)
    if interval <= 0:
        raise ReliefError(tr("L'intervalle doit être positif."))
    stats = dem.dataProvider().bandStatistics(1)
    levels = (stats.maximumValue - stats.minimumValue) / interval
    if levels > MAX_LEVELS:
        raise ReliefError(tr("Intervalle trop petit : {0} courbes. Pour ce MNT, choisissez au "
                             "moins {1} m.").format(format_number(levels),
                                                     format_number(
                                                         (stats.maximumValue -
                                                          stats.minimumValue) / MAX_LEVELS, 2)))
    output_path = _output(output_path, ".gpkg")

    dataset = gdal.Open(source)
    band = dataset.GetRasterBand(1)
    driver = ogr.GetDriverByName("GPKG")
    if os.path.exists(output_path):
        driver.DeleteDataSource(output_path)
    target = driver.CreateDataSource(output_path)
    srs = osr.SpatialReference()
    srs.ImportFromWkt(dataset.GetProjection())
    layer = target.CreateLayer("courbes", srs, ogr.wkbLineString)
    layer.CreateField(ogr.FieldDefn("altitude", ogr.OFTReal))
    master_field = ogr.FieldDefn("maitresse", ogr.OFTInteger)
    master_field.SetSubType(ogr.OFSTBoolean)
    layer.CreateField(master_field)
    options = [f"LEVEL_INTERVAL={interval}", f"LEVEL_BASE={base}", "ELEV_FIELD=altitude"]
    nodata = band.GetNoDataValue()
    if nodata is not None:
        options.append(f"NODATA={nodata}")
    try:
        gdal.ContourGenerateEx(band, layer, options=options)
    except RuntimeError as error:
        target = None
        raise ReliefError(tr("GDAL n'a pas pu tracer les courbes : {0}").format(error)) from None
    # Courbes maîtresses : altitudes multiples de 5 intervalles (à partir de la base).
    layer.StartTransaction()
    for feature in layer:
        steps = round((feature.GetField("altitude") - base) / interval)
        feature.SetField("maitresse", int(steps % MASTER_EVERY == 0))
        layer.SetFeature(feature)
    layer.CommitTransaction()
    count = layer.GetFeatureCount()
    target = None
    dataset = None
    if count == 0:
        raise ReliefError(tr("Aucune courbe : le MNT varie moins que l'intervalle choisi."))

    name = tr("Courbes de niveau ({0} m)").format(format_number(interval, 2).rstrip("0")
                                                  .rstrip(","))
    result = QgsVectorLayer(f"{output_path}|layername=courbes", name, "ogr")
    if not result.isValid():
        raise ReliefError(tr("Le fichier « {0} » n'a pas pu être ouvert.").format(output_path))
    style_contours(result)
    result.setCustomProperty(CONTOURS_PROPERTY, interval)
    return result


def style_contours(layer: QgsVectorLayer) -> None:
    """Brun fin pour les courbes, plus épais et coté pour les maîtresses."""
    from qgis.core import (
        QgsPalLayerSettings,
        QgsRuleBasedLabeling,
        QgsTextBufferSettings,
        QgsTextFormat,
    )

    color = "#8a5a2b"
    root = QgsRuleBasedRenderer.Rule(None)
    for label, expression, width in ((tr("Courbes maîtresses"), '"maitresse"', 0.5),
                                     (tr("Courbes intermédiaires"), 'NOT "maitresse"', 0.2)):
        symbol = QgsLineSymbol.createSimple({"color": color, "width": str(width)})
        root.appendChild(QgsRuleBasedRenderer.Rule(symbol, 0, 0, expression, label))
    layer.setRenderer(QgsRuleBasedRenderer(root))

    text_format = QgsTextFormat()
    text_format.setSize(8)
    text_format.setColor(QColor(color))
    buffer = QgsTextBufferSettings()
    buffer.setEnabled(True)
    buffer.setSize(0.8)
    buffer.setColor(QColor("white"))
    text_format.setBuffer(buffer)
    settings = QgsPalLayerSettings()
    settings.fieldName = 'format_number("altitude", 0)'
    settings.isExpression = True
    settings.setFormat(text_format)
    try:  # QGIS 3.32 et plus : placement le long de la ligne
        from qgis.core import Qgis

        settings.placement = Qgis.LabelPlacement.Line
    except AttributeError:  # pragma: no cover
        settings.placement = QgsPalLayerSettings.Line
    label_root = QgsRuleBasedLabeling.Rule(None)
    label_root.appendChild(QgsRuleBasedLabeling.Rule(settings, 0, 0, '"maitresse"'))
    layer.setLabeling(QgsRuleBasedLabeling(label_root))
    layer.setLabelsEnabled(True)
    layer.triggerRepaint()


# ----------------------------------------------------------------------
# Pentes et ombrage
# ----------------------------------------------------------------------
def slope(dem: QgsRasterLayer, output_path: str, unit: str = "percent") -> QgsRasterLayer:
    """Carte des pentes (en % ou en degrés), colorée du vert au rouge."""
    from osgeo import gdal

    from cafoui.core.symbology import apply_raster_ramp

    if unit not in SLOPE_UNITS:
        raise ReliefError(tr("Unité de pente inconnue : {0}").format(unit))
    source = dem_path(dem)
    output_path = _output(output_path, ".tif")
    try:
        result = gdal.DEMProcessing(output_path, source, "slope", computeEdges=True,
                                    slopeFormat="percent" if unit == "percent" else "degree",
                                    scale=_scale(dem))
    except RuntimeError:
        result = None
    if result is None:
        raise ReliefError(tr("GDAL n'a pas pu calculer les pentes."))
    result = None
    name = tr("Pentes (%)") if unit == "percent" else tr("Pentes (degrés)")
    layer = _raster(output_path, name)
    # Au-delà de 30 % (ou 17°), tout est en rouge : les fortes pentes ressortent.
    stats = layer.dataProvider().bandStatistics(1)
    low, high = stats.minimumValue, stats.maximumValue
    cap = 30.0 if unit == "percent" else 17.0
    apply_raster_ramp(layer, "vert_rouge", minimum=max(0.0, low),
                      maximum=max(min(high, cap), max(0.0, low) + 0.1))
    layer.setCustomProperty(RELIEF_PROPERTY, "slope")
    return layer


def hillshade(dem: QgsRasterLayer, output_path: str, azimuth: float = 315.0,
              altitude: float = 45.0, z_factor: float = 1.0) -> QgsRasterLayer:
    """Ombrage : soleil à ``azimuth`` degrés (315 = nord-ouest), ``altitude`` au-dessus
    de l'horizon ; ``z_factor`` exagère le relief des terrains plats."""
    from osgeo import gdal

    if not 0 <= azimuth <= 360 or not 0 < altitude <= 90 or z_factor <= 0:
        raise ReliefError(tr("Réglages d'éclairage incorrects."))
    source = dem_path(dem)
    output_path = _output(output_path, ".tif")
    try:
        result = gdal.DEMProcessing(output_path, source, "hillshade", computeEdges=True,
                                    azimuth=azimuth, altitude=altitude, zFactor=z_factor,
                                    scale=_scale(dem))
    except RuntimeError:
        result = None
    if result is None:
        raise ReliefError(tr("GDAL n'a pas pu calculer l'ombrage."))
    result = None
    layer = _raster(output_path, tr("Ombrage"))
    # Étirement fixe 0–255 (valeurs de l'ombrage GDAL) : un plateau reste gris clair,
    # au lieu d'être assombri par un étirement sur le minimum et le maximum.
    renderer = QgsSingleBandGrayRenderer(layer.dataProvider(), 1)
    enhancement = QgsContrastEnhancement(layer.dataProvider().dataType(1))
    enhancement.setContrastEnhancementAlgorithm(
        QgsContrastEnhancement.ContrastEnhancementAlgorithm.StretchToMinimumMaximum)
    enhancement.setMinimumValue(0)
    enhancement.setMaximumValue(255)
    renderer.setContrastEnhancement(enhancement)
    layer.setRenderer(renderer)
    layer.setOpacity(0.6)   # en transparence : on voit les couches dessous
    layer.setCustomProperty(RELIEF_PROPERTY, "hillshade")
    layer.triggerRepaint()
    return layer


# Exposition : (borne haute en degrés, libellé, couleur) ; 0° = nord, sens horaire.
ASPECT_CLASSES = (
    (22.5, tr_noop("Nord"), "#3b6fb6"),
    (67.5, tr_noop("Nord-est"), "#4fb3bf"),
    (112.5, tr_noop("Est"), "#8cc152"),
    (157.5, tr_noop("Sud-est"), "#f6d55c"),
    (202.5, tr_noop("Sud"), "#ed8a3f"),
    (247.5, tr_noop("Sud-ouest"), "#d9534f"),
    (292.5, tr_noop("Ouest"), "#b05aa8"),
    (337.5, tr_noop("Nord-ouest"), "#6a5acd"),
    (360.0, tr_noop("Nord"), "#3b6fb6"),
)


def aspect(dem: QgsRasterLayer, output_path: str) -> QgsRasterLayer:
    """Exposition des versants, en degrés (0 = nord, 90 = est…), en 8 directions
    colorées ; les zones plates restent sans valeur."""
    from osgeo import gdal
    from qgis.core import QgsColorRampShader, QgsRasterShader, QgsSingleBandPseudoColorRenderer

    source = dem_path(dem)
    output_path = _output(output_path, ".tif")
    try:
        result = gdal.DEMProcessing(output_path, source, "aspect", computeEdges=True,
                                    scale=_scale(dem))
    except RuntimeError:
        result = None
    if result is None:
        raise ReliefError(tr("GDAL n'a pas pu calculer l'exposition."))
    result = None
    layer = _raster(output_path, tr("Exposition des versants"))
    items = [QgsColorRampShader.ColorRampItem(bound, QColor(color), tr(label))
             for bound, label, color in ASPECT_CLASSES]
    ramp = QgsColorRampShader(0.0, 360.0)
    ramp.setColorRampType(QgsColorRampShader.Type.Discrete)
    ramp.setColorRampItemList(items)
    shader = QgsRasterShader()
    shader.setRasterShaderFunction(ramp)
    renderer = QgsSingleBandPseudoColorRenderer(layer.dataProvider(), 1, shader)
    renderer.setClassificationMin(0.0)
    renderer.setClassificationMax(360.0)
    layer.setRenderer(renderer)
    layer.setCustomProperty(RELIEF_PROPERTY, "aspect")
    layer.triggerRepaint()
    return layer


def aspect_label(degrees: float) -> str:
    """Direction (« Nord », « Sud-est »…) d'une exposition en degrés."""
    degrees = degrees % 360.0
    for bound, label, _color in ASPECT_CLASSES:
        if degrees < bound:
            return tr(label)
    return tr(ASPECT_CLASSES[0][1])  # pragma: no cover


def is_dem_candidate(layer) -> bool:
    """Raster à une bande lisible par GDAL, qui n'est ni un fond de carte ni un
    résultat (pentes, ombrage, zones inondables)."""
    from cafoui.core.flood import is_flood_layer
    from cafoui.core.hydrology import is_hydrology_layer
    from cafoui.core.layers import is_basemap

    return (isinstance(layer, QgsRasterLayer) and layer.isValid()
            and layer.providerType() == "gdal" and layer.bandCount() == 1
            and not is_basemap(layer) and not is_flood_layer(layer)
            and not is_hydrology_layer(layer)
            and not layer.customProperty(RELIEF_PROPERTY, ""))


def dem_candidates(project: QgsProject) -> list:
    """MNT possibles, dans l'ordre du panneau Contenu (le plus haut d'abord)."""
    return [layer for layer in project.layerTreeRoot().layerOrder() if is_dem_candidate(layer)]


def nice_step(span: float, ticks: int = 5) -> float:
    """Pas « rond » (1, 2, 2,5 ou 5 × 10ⁿ) pour graduer ``span`` en ~``ticks`` parts."""
    import math

    if span <= 0:
        return 1.0
    raw = span / ticks
    power = 10 ** math.floor(math.log10(raw))
    for factor in (1, 2, 2.5, 5, 10):
        if raw <= factor * power:
            return factor * power
    return 10 * power  # pragma: no cover


def _raster(path: str, name: str) -> QgsRasterLayer:
    layer = QgsRasterLayer(path, name, "gdal")
    if not layer.isValid():
        raise ReliefError(tr("Le fichier « {0} » n'a pas pu être ouvert.").format(path))
    return layer


# ----------------------------------------------------------------------
# Profil en long
# ----------------------------------------------------------------------
@dataclass
class Profile:
    """Altitudes le long d'une ligne ; ``None`` là où le MNT n'a pas de valeur."""

    distances: list = field(default_factory=list)    # mètres au sol depuis le départ
    elevations: list = field(default_factory=list)   # mètres
    points: list = field(default_factory=list)       # QgsPointXY dans le SCR de la ligne
    dem_name: str = ""

    @property
    def length(self) -> float:
        return self.distances[-1] if self.distances else 0.0

    def valid(self) -> list:
        return [(d, z) for d, z in zip(self.distances, self.elevations) if z is not None]

    def summary(self) -> dict:
        """Altitudes extrêmes, dénivelés cumulés (montée, descente), pente moyenne."""
        values = self.valid()
        if not values:
            return {}
        elevations = [z for _, z in values]
        climb = sum(max(0.0, b - a) for a, b in zip(elevations, elevations[1:]))
        descent = sum(max(0.0, a - b) for a, b in zip(elevations, elevations[1:]))
        span = values[-1][0] - values[0][0]
        mean_slope = (elevations[-1] - elevations[0]) / span * 100 if span else 0.0
        return {"min": min(elevations), "max": max(elevations), "start": elevations[0],
                "end": elevations[-1], "climb": climb, "descent": descent,
                "slope": mean_slope, "length": self.length}

    def summary_lines(self) -> list:
        info = self.summary()
        if not info:
            return [tr("Aucune altitude : la ligne est hors du MNT.")]
        from cafoui.core.measure import format_length

        return [
            tr("Longueur : {0}").format(format_length(info["length"])),
            tr("Altitude : de {0} m à {1} m (min. {2} m, max. {3} m)").format(
                *(format_number(info[k], 1) for k in ("start", "end", "min", "max"))),
            tr("Dénivelé : +{0} m / −{1} m").format(format_number(info["climb"], 1),
                                                    format_number(info["descent"], 1)),
            tr("Pente moyenne : {0} %").format(format_number(info["slope"], 2)),
        ]

    def csv(self) -> str:
        """Tableau « distance;altitude » (séparateur point-virgule, virgule décimale)."""
        rows = [tr("distance_m;altitude_m")]
        for distance, elevation in zip(self.distances, self.elevations):
            rows.append(f"{distance:.2f};{'' if elevation is None else f'{elevation:.2f}'}"
                        .replace(".", ","))
        return "\n".join(rows) + "\n"


def _pixel_size(dem: QgsRasterLayer) -> float:
    return min(dem.rasterUnitsPerPixelX(), dem.rasterUnitsPerPixelY())


def _sample(provider, point: QgsPointXY):
    value, ok = provider.sample(point, 1)
    if not ok or value != value:   # hors du MNT, ou « pas de donnée » (NaN)
        return None
    return float(value)


def _bilinear(provider, extent, x_res: float, y_res: float, point: QgsPointXY):
    """Altitude interpolée entre les 4 cellules voisines (profil sans « marches »).

    Près d'un bord ou d'un trou, on garde la valeur de la cellule elle-même.
    """
    import math

    column = (point.x() - extent.xMinimum()) / x_res - 0.5
    row = (extent.yMaximum() - point.y()) / y_res - 0.5
    c0, r0 = math.floor(column), math.floor(row)
    fx, fy = column - c0, row - r0
    corners = []
    for dr in (0, 1):
        for dc in (0, 1):
            corner = QgsPointXY(extent.xMinimum() + (c0 + dc + 0.5) * x_res,
                                extent.yMaximum() - (r0 + dr + 0.5) * y_res)
            value = _sample(provider, corner)
            if value is None:
                return _sample(provider, point)
            corners.append(value)
    top = corners[0] * (1 - fx) + corners[1] * fx
    bottom = corners[2] * (1 - fx) + corners[3] * fx
    return top * (1 - fy) + bottom * fy


def elevation_profile(dem: QgsRasterLayer, points: list, crs: QgsCoordinateReferenceSystem,
                      project: QgsProject = None, samples: int = None) -> Profile:
    """Lit les altitudes du MNT le long de la ligne ``points`` (dans ``crs``).

    Le pas suit la taille des cellules du MNT (au plus ``PROFILE_MAX_SAMPLES``
    points) ; les distances sont mesurées au sol, sur l'ellipsoïde WGS 84.
    """
    project = project or QgsProject.instance()
    if not isinstance(dem, QgsRasterLayer) or not dem.isValid():
        raise ReliefError(tr("Choisissez un modèle numérique de terrain (raster) valide."))
    if len(points) < 2:
        raise ReliefError(tr("Tracez une ligne d'au moins deux points."))
    to_dem = QgsCoordinateTransform(crs, dem.crs(), project.transformContext())
    line = QgsGeometry.fromPolylineXY([QgsPointXY(p) for p in points])
    line_dem = QgsGeometry(line)
    line_dem.transform(to_dem)
    length_dem = line_dem.length()
    if length_dem <= 0:
        raise ReliefError(tr("Tracez une ligne d'au moins deux points."))
    if samples is None:
        samples = int(length_dem / (_pixel_size(dem) / 2)) + 1
    samples = max(2, min(samples, PROFILE_MAX_SAMPLES))

    calculator = QgsDistanceArea()
    calculator.setSourceCrs(dem.crs(), project.transformContext())
    calculator.setEllipsoid("EPSG:7030")
    from_dem = QgsCoordinateTransform(dem.crs(), crs, project.transformContext())
    provider = dem.dataProvider()
    extent = dem.extent()
    x_res, y_res = dem.rasterUnitsPerPixelX(), dem.rasterUnitsPerPixelY()
    profile = Profile(dem_name=dem.name())
    previous = None
    travelled = 0.0
    for index in range(samples):
        point = line_dem.interpolate(length_dem * index / (samples - 1)).asPoint()
        if previous is not None:
            travelled += calculator.measureLine(previous, point)
        previous = point
        profile.distances.append(travelled)
        profile.elevations.append(_bilinear(provider, extent, x_res, y_res, point))
        profile.points.append(from_dem.transform(point))
    return profile
