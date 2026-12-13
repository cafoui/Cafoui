"""Qualité des données : géométries invalides, vides, en double ; chevauchements et trous.

``check_layer`` passe une couche vecteur au crible et retourne une liste
d'anomalies (``Issue``), chacune avec un lieu à montrer sur la carte.
``repair_layer`` fabrique une copie corrigée (la couche d'origine n'est jamais
modifiée) et ``issues_layer`` une couche de points pour voir les anomalies.

Les surfaces (chevauchements, trous) sont calculées en mètres : dans le SCR de
la couche s'il est projeté, sinon en UTM 31N (EPSG:32631).
"""

from dataclasses import dataclass, field

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsField,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsSpatialIndex,
    QgsVectorLayer,
    QgsWkbTypes,
)

from cafoui.core.attributes import qt_field_types
from cafoui.core.formatting import format_number
from cafoui.core.i18n import tr, tr_noop
from cafoui.core.project import DEFAULT_CRS_AUTHID

_T = qt_field_types()

CHECKS = ("invalid", "empty", "duplicate", "overlap", "gap")
CHECK_LABELS = {
    "invalid": tr_noop("Géométrie invalide"),
    "empty": tr_noop("Géométrie vide"),
    "duplicate": tr_noop("Doublon"),
    "overlap": tr_noop("Chevauchement"),
    "gap": tr_noop("Trou entre polygones"),
}
# En dessous, une intersection n'est qu'un bruit d'arrondi (m²).
MIN_OVERLAP_M2 = 0.01
# Trous plus grands : on les suppose voulus (lac, enclave…). Réglable.
DEFAULT_MAX_GAP_M2 = 100.0
# Arrondi des coordonnées pour reconnaître deux géométries identiques.
DUPLICATE_PRECISION = 3

# Messages de GEOS → explication en français. Selon la version, QGIS les donne en
# anglais ou déjà traduits : on reconnaît des mots-clés des deux langues.
_GEOS_REASONS = [
    # Les cas précis d'abord : « anneau » seul désigne l'auto-intersection d'un anneau.
    (("not closed", "pas fermé"), tr_noop("un anneau n'est pas fermé")),
    (("duplicate rings", "anneaux dupliqués"), tr_noop("anneaux en double")),
    (("ring self-intersection", "anneau"), tr_noop("un anneau se recoupe lui-même")),
    (("self-intersection", "auto-intersection"), tr_noop("le contour se croise lui-même")),
    (("too few points", "trop peu de points"), tr_noop("trop peu de sommets")),
    (("hole lies outside", "en dehors"), tr_noop("un trou est en dehors du contour")),
    (("holes are nested", "trous imbriqués"), tr_noop("des trous sont emboîtés")),
    (("nested shells", "imbriqu"), tr_noop("des contours sont emboîtés")),
    (("interior is disconnected", "déconnecté"), tr_noop("l'intérieur est coupé en morceaux")),
    (("invalid coordinate", "coordonnée invalide"), tr_noop("coordonnée invalide")),
]


class QualityError(Exception):
    """Erreur de vérification (message en français)."""


@dataclass
class Issue:
    """Une anomalie trouvée dans la couche."""

    kind: str                       # clé de CHECK_LABELS
    features: list                  # libellés des entités concernées (« #12 », « P-003 »)
    detail: str                     # explication en français
    point: QgsPointXY = None        # lieu à montrer (SCR de la couche)
    geometry: QgsGeometry = None    # zone concernée (chevauchement, trou), SCR de la couche
    feature_ids: list = field(default_factory=list)

    @property
    def label(self) -> str:
        return tr(CHECK_LABELS[self.kind])


def geos_reason(message: str) -> str:
    """Traduit un message d'erreur de GEOS (ou le garde tel quel s'il est inconnu)."""
    lowered = (message or "").lower()
    for keys, reason in _GEOS_REASONS:
        if any(key in lowered for key in keys):
            return tr(reason)
    return message or tr("géométrie invalide")


def _label(feature, label_field: str) -> str:
    if label_field and feature.fields().indexOf(label_field) >= 0:
        value = feature[label_field]
        if value is not None and str(value) not in ("", "NULL"):
            return str(value)
    return f"#{feature.id()}"


def guess_label_field(layer: QgsVectorLayer) -> str:
    """Champ qui nomme les entités (« numero », « nom »…), ou "" (identifiants)."""
    names = [name.lower() for name in layer.fields().names()]
    for candidate in ("numero", "nom", "name", "code", "id"):
        if candidate in names:
            return layer.fields().names()[names.index(candidate)]
    return ""


def _metric_transform(layer: QgsVectorLayer, project: QgsProject) -> tuple:
    """(transformation vers un SCR en mètres, transformation inverse)."""
    crs = layer.crs()
    if not crs.isValid() or crs.isGeographic():
        crs = QgsCoordinateReferenceSystem(DEFAULT_CRS_AUTHID)
    context = (project or QgsProject.instance()).transformContext()
    return (QgsCoordinateTransform(layer.crs(), crs, context),
            QgsCoordinateTransform(crs, layer.crs(), context))


def _duplicate_key(geometry: QgsGeometry) -> str:
    copy = QgsGeometry(geometry)
    copy.normalize()   # même géométrie, sommets dans un ordre canonique
    return copy.asWkt(DUPLICATE_PRECISION)


# ----------------------------------------------------------------------
# Vérification
# ----------------------------------------------------------------------
def check_layer(layer: QgsVectorLayer, checks=CHECKS, label_field: str = None,
                max_gap_area: float = DEFAULT_MAX_GAP_M2, project: QgsProject = None) -> list:
    """Anomalies de ``layer`` pour les vérifications ``checks``, dans l'ordre de CHECKS."""
    if not isinstance(layer, QgsVectorLayer) or not layer.isValid() or not layer.isSpatial():
        raise QualityError(tr("Choisissez une couche vecteur avec des géométries."))
    unknown = [check for check in checks if check not in CHECKS]
    if unknown:
        raise QualityError(tr("Vérification inconnue : {0}").format(", ".join(unknown)))
    if label_field is None:
        label_field = guess_label_field(layer)
    polygons = layer.geometryType() == Qgis.GeometryType.Polygon
    to_metric, to_layer = _metric_transform(layer, project)

    issues = []
    valid = {}       # id → géométrie valide, en mètres (pour chevauchements et trous)
    labels = {}
    duplicates = {}  # clé → ids
    for feature in layer.getFeatures():
        labels[feature.id()] = _label(feature, label_field)
        geometry = feature.geometry()
        if not feature.hasGeometry() or geometry.isEmpty():
            if "empty" in checks:
                issues.append(Issue("empty", [labels[feature.id()]],
                                    tr("L'entité n'a pas de géométrie."),
                                    feature_ids=[feature.id()]))
            continue
        errors = geometry.validateGeometry(Qgis.GeometryValidationEngine.Geos)
        if errors:
            if "invalid" in checks:
                error = errors[0]
                where = error.where() if error.hasWhere() else \
                    geometry.pointOnSurface().asPoint()
                issues.append(Issue("invalid", [labels[feature.id()]], geos_reason(error.what()),
                                    QgsPointXY(where), feature_ids=[feature.id()]))
            geometry = geometry.makeValid()
        if "duplicate" in checks:
            duplicates.setdefault(_duplicate_key(geometry), []).append(feature.id())
        if polygons:
            metric = QgsGeometry(geometry)
            metric.transform(to_metric)
            valid[feature.id()] = metric

    duplicated = set()
    for ids in duplicates.values():
        if len(ids) > 1:
            duplicated.update(ids)
            first = layer.getFeature(ids[0]).geometry()
            issues.append(Issue("duplicate", [labels[i] for i in ids],
                                tr("{0} entités ont exactement la même géométrie.").format(len(ids)),
                                first.pointOnSurface().asPoint(), feature_ids=list(ids)))
    if polygons and "overlap" in checks:
        issues.extend(_overlaps(valid, labels, duplicated, to_layer))
    if polygons and "gap" in checks:
        issues.extend(_gaps(valid, max_gap_area, to_layer))
    return issues


def _to_layer(geometry: QgsGeometry, to_layer) -> QgsGeometry:
    result = QgsGeometry(geometry)
    result.transform(to_layer)
    return result


def _overlaps(valid: dict, labels: dict, duplicated: set, to_layer) -> list:
    index = QgsSpatialIndex()
    for fid, geometry in valid.items():
        index.addFeature(fid, geometry.boundingBox())
    issues = []
    for fid, geometry in valid.items():
        for other in index.intersects(geometry.boundingBox()):
            if other <= fid or (fid in duplicated and other in duplicated):
                continue   # chaque paire une fois ; les doublons sont déjà signalés
            common = geometry.intersection(valid[other])
            if common.isEmpty():
                continue
            common = common.convertToType(Qgis.GeometryType.Polygon, True) or QgsGeometry()
            if common.isEmpty() or common.area() < MIN_OVERLAP_M2:
                continue
            zone = _to_layer(common, to_layer)
            issues.append(Issue("overlap", [labels[fid], labels[other]],
                                tr("Surface commune : {0} m²").format(
                                    format_number(common.area(), 2)),
                                zone.pointOnSurface().asPoint(), zone, [fid, other]))
    issues.sort(key=lambda issue: -issue.geometry.area())
    return issues


def _gaps(valid: dict, max_gap_area: float, to_layer) -> list:
    """Trous de la réunion des polygones, jusqu'à ``max_gap_area`` m²."""
    if not valid:
        return []
    union = QgsGeometry.unaryUnion(list(valid.values()))
    issues = []
    for part in union.asGeometryCollection() if union.isMultipart() else [union]:
        polygon = part.asPolygon()
        for ring in polygon[1:]:          # anneaux intérieurs = trous
            hole = QgsGeometry.fromPolygonXY([ring])
            area = hole.area()
            if area < MIN_OVERLAP_M2 or area > max_gap_area:
                continue
            zone = _to_layer(hole, to_layer)
            issues.append(Issue("gap", [], tr("Trou de {0} m² entre des polygones voisins.")
                                .format(format_number(area, 2)),
                                zone.pointOnSurface().asPoint(), zone))
    issues.sort(key=lambda issue: -issue.geometry.area())
    return issues


def summary(issues: list) -> str:
    """« 3 anomalie(s) : 1 géométrie invalide, 2 chevauchements » ou « Aucune anomalie »."""
    if not issues:
        return tr("Aucune anomalie.")
    counts = {}
    for issue in issues:
        counts[issue.kind] = counts.get(issue.kind, 0) + 1
    parts = [tr("{0} × {1}").format(counts[kind], tr(CHECK_LABELS[kind]).lower())
             for kind in CHECKS if kind in counts]
    return tr("{0} anomalie(s) : {1}").format(len(issues), ", ".join(parts))


# ----------------------------------------------------------------------
# Couche des anomalies
# ----------------------------------------------------------------------
def issues_layer(issues: list, crs: QgsCoordinateReferenceSystem, name: str) -> QgsVectorLayer:
    """Couche de points : une anomalie par point (type, entités, détail)."""
    layer = QgsVectorLayer(f"Point?crs={crs.authid()}", name, "memory")
    layer.dataProvider().addAttributes([QgsField("type", _T["text"]),
                                        QgsField("entites", _T["text"]),
                                        QgsField("detail", _T["text"])])
    layer.updateFields()
    features = []
    for issue in issues:
        if issue.point is None:
            continue   # géométrie vide : rien à placer sur la carte
        feature = QgsFeature(layer.fields())
        feature.setGeometry(QgsGeometry.fromPointXY(issue.point))
        feature.setAttributes([issue.label, ", ".join(issue.features), issue.detail])
        features.append(feature)
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()
    from qgis.core import QgsMarkerSymbol

    layer.renderer().setSymbol(QgsMarkerSymbol.createSimple({
        "name": "cross2", "color": "220,0,0,255", "size": "4",
        "outline_color": "220,0,0,255", "outline_width": "0.6"}))
    return layer


# ----------------------------------------------------------------------
# Réparation
# ----------------------------------------------------------------------
@dataclass
class RepairReport:
    total: int = 0
    repaired: int = 0
    removed_empty: int = 0
    removed_duplicates: int = 0

    def text(self) -> str:
        return tr("{0} entité(s) : {1} réparée(s), {2} vide(s) et {3} doublon(s) retirés.").format(
            self.total, self.repaired, self.removed_empty, self.removed_duplicates)


def repair_layer(layer: QgsVectorLayer, remove_empty: bool = True,
                 remove_duplicates: bool = True) -> tuple:
    """Copie en mémoire de ``layer`` aux géométries réparées ; retourne (couche, bilan).

    Une géométrie invalide est corrigée par ``makeValid`` (sans perdre de surface) ;
    seuls les morceaux du bon type sont gardés (polygones d'une couche de polygones…).
    """
    from cafoui.core.geoprocessing import TEMPORARY_RESULT_PROPERTY

    if not isinstance(layer, QgsVectorLayer) or not layer.isValid() or not layer.isSpatial():
        raise QualityError(tr("Choisissez une couche vecteur avec des géométries."))
    kind = QgsWkbTypes.displayString(QgsWkbTypes.multiType(QgsWkbTypes.flatType(layer.wkbType())))
    result = QgsVectorLayer(f"{kind}?crs={layer.crs().authid()}",
                            tr("{0} (réparée)").format(layer.name()), "memory")
    result.dataProvider().addAttributes(layer.fields().toList())
    result.updateFields()
    report = RepairReport()
    seen = set()
    features = []
    for feature in layer.getFeatures():
        report.total += 1
        geometry = feature.geometry()
        if not feature.hasGeometry() or geometry.isEmpty():
            if remove_empty:
                report.removed_empty += 1
                continue
            geometry = QgsGeometry()
        elif not geometry.isGeosValid():
            geometry = geometry.makeValid()
            geometry = geometry.convertToType(layer.geometryType(), True) or QgsGeometry()
            report.repaired += 1
        if not geometry.isEmpty():
            geometry = QgsGeometry(geometry)
            geometry.convertToMultiType()
            if remove_duplicates:
                key = _duplicate_key(geometry)
                if key in seen:
                    report.removed_duplicates += 1
                    continue
                seen.add(key)
        copy = QgsFeature(result.fields())
        copy.setGeometry(geometry)
        copy.setAttributes(feature.attributes())
        features.append(copy)
    result.dataProvider().addFeatures(features)
    result.updateExtents()
    result.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
    return result, report
