"""Fonds de carte en ligne : tuiles XYZ (OpenStreetMap) et services WMS.

Ce sont les seules fonctions de Cafoui (avec l'assistant) qui utilisent
Internet. Sans connexion, elles échouent avec un message clair
(``LayerLoadError``) au lieu de bloquer ou d'afficher une carte vide.

Les deux types de couches passent par le fournisseur « wms » de QGIS,
qui gère aussi les tuiles XYZ.
"""

import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field

from qgis.core import QgsBlockingNetworkRequest, QgsDataSourceUri, QgsRasterLayer
from qgis.PyQt.QtCore import QUrl, QUrlQuery
from qgis.PyQt.QtNetwork import QNetworkRequest

from cafoui.core.i18n import tr, tr_noop
from cafoui.core.layers import LayerLoadError, LoadedLayer


@dataclass
class XyzSource:
    """Un service de tuiles XYZ."""

    name: str
    url: str
    zmin: int = 0
    zmax: int = 19
    attribution: str = ""


# Seul fond prédéfini : OpenStreetMap (licence ODbL, attribution obligatoire).
OPENSTREETMAP = XyzSource(
    name="OpenStreetMap",
    url="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    zmin=0,
    zmax=19,
    attribution=tr_noop("© contributeurs OpenStreetMap"),
)

ATTRIBUTION_PROPERTY = "cafoui/attribution"
NETWORK_TIMEOUT_MS = 10000


# ----------------------------------------------------------------------
# Tuiles XYZ
# ----------------------------------------------------------------------
def validate_xyz_url(url: str) -> None:
    """Vérifie qu'une URL XYZ contient bien {x}, {y} et {z}."""
    url = url.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise LayerLoadError(tr("L'adresse doit commencer par http:// ou https://."))
    missing = [part for part in ("{x}", "{y}", "{z}") if part not in url]
    if missing:
        raise LayerLoadError(
            tr("L'adresse des tuiles doit contenir {{x}}, {{y}} et {{z}} (manquant : {0}).")
            .format(", ".join(missing))
        )


def xyz_uri(source: XyzSource) -> str:
    """Construit l'adresse de source d'une couche XYZ pour QGIS."""
    uri = QgsDataSourceUri()
    uri.setParam("type", "xyz")
    uri.setParam("url", source.url.strip())
    uri.setParam("zmin", str(source.zmin))
    uri.setParam("zmax", str(source.zmax))
    return bytes(uri.encodedUri()).decode()


def xyz_layer(source: XyzSource) -> LoadedLayer:
    """Crée la couche XYZ (aucun accès réseau à cette étape)."""
    validate_xyz_url(source.url)
    layer = QgsRasterLayer(xyz_uri(source), source.name, "wms")
    if not layer.isValid():
        raise LayerLoadError(
            tr("Impossible de créer la couche de tuiles « {0} ».").format(source.name)
        )
    if source.attribution:
        layer.setCustomProperty(ATTRIBUTION_PROPERTY, source.attribution)
    return LoadedLayer(layer)


def xyz_test_tile_url(source: XyzSource) -> str:
    """URL de la tuile de niveau 0 (le monde entier), pour tester la connexion."""
    return source.url.replace("{z}", "0").replace("{x}", "0").replace("{y}", "0")


# ----------------------------------------------------------------------
# Réseau
# ----------------------------------------------------------------------
def fetch_url(url: str, timeout_ms: int = NETWORK_TIMEOUT_MS) -> bytes:
    """Télécharge une adresse et retourne son contenu.

    Utilise le gestionnaire réseau de QGIS (qui respecte le proxy configuré).
    En cas d'échec, lève ``LayerLoadError`` avec un message en français.
    """
    request = QgsBlockingNetworkRequest()
    network_request = QNetworkRequest(QUrl(url))
    network_request.setTransferTimeout(timeout_ms)
    error = request.get(network_request, forceRefresh=True)
    if error != QgsBlockingNetworkRequest.ErrorCode.NoError:
        raise LayerLoadError(
            tr("Impossible de joindre le service en ligne. "
               "Vérifiez votre connexion Internet et l'adresse saisie.\n"
               "Détail : {0}").format(request.errorMessage())
        )
    return bytes(request.reply().content())


def check_xyz_reachable(source: XyzSource, timeout_ms: int = NETWORK_TIMEOUT_MS) -> None:
    """Vérifie que le service de tuiles répond ; lève ``LayerLoadError`` sinon."""
    validate_xyz_url(source.url)
    fetch_url(xyz_test_tile_url(source), timeout_ms)


# ----------------------------------------------------------------------
# WMS
# ----------------------------------------------------------------------
@dataclass
class WmsLayerInfo:
    """Une couche annoncée par un service WMS."""

    name: str
    title: str
    crs: list = field(default_factory=list)


@dataclass
class WmsCapabilities:
    """Résumé des capacités d'un service WMS (titre, couches, formats)."""

    title: str
    layers: list
    formats: list


def capabilities_url(url: str) -> str:
    """Ajoute ``SERVICE=WMS&REQUEST=GetCapabilities`` à l'adresse du service."""
    qurl = QUrl(url.strip())
    query = QUrlQuery(qurl)
    existing = {key.upper() for key, _ in query.queryItems()}
    for key, value in (("SERVICE", "WMS"), ("REQUEST", "GetCapabilities")):
        if key not in existing:
            query.addQueryItem(key, value)
    qurl.setQuery(query)
    return qurl.toString()


def _local(tag: str) -> str:
    """Nom d'une balise XML sans son espace de noms."""
    return tag.rsplit("}", 1)[-1]


def _child_text(element, name: str) -> str:
    for child in element:
        if _local(child.tag) == name:
            return (child.text or "").strip()
    return ""


def parse_wms_capabilities(data: bytes) -> WmsCapabilities:
    """Analyse la réponse XML d'un GetCapabilities (WMS 1.1.1 ou 1.3.0)."""
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as error:
        raise LayerLoadError(
            tr("La réponse du service n'est pas un document WMS valide.")
        ) from error
    if _local(root.tag) not in ("WMS_Capabilities", "WMT_MS_Capabilities"):
        raise LayerLoadError(tr("L'adresse ne correspond pas à un service WMS."))

    title = ""
    formats = []
    for element in root.iter():
        tag = _local(element.tag)
        if tag == "Service" and not title:
            title = _child_text(element, "Title")
        elif tag == "GetMap":
            formats = [(f.text or "").strip() for f in element if _local(f.tag) == "Format"]

    layers = []

    def walk(element, inherited_crs):
        crs = inherited_crs + [
            (child.text or "").strip()
            for child in element
            if _local(child.tag) in ("CRS", "SRS") and child.text
        ]
        name = _child_text(element, "Name")
        if name:
            layers.append(WmsLayerInfo(name, _child_text(element, "Title") or name,
                                       sorted(set(crs))))
        for child in element:
            if _local(child.tag) == "Layer":
                walk(child, crs)

    capability = next((e for e in root if _local(e.tag) == "Capability"), None)
    if capability is not None:
        for child in capability:
            if _local(child.tag) == "Layer":
                walk(child, [])

    if not layers:
        raise LayerLoadError(tr("Le service WMS n'annonce aucune couche affichable."))
    return WmsCapabilities(title or "WMS", layers, formats)


def fetch_wms_capabilities(url: str, timeout_ms: int = NETWORK_TIMEOUT_MS) -> WmsCapabilities:
    """Interroge un service WMS et retourne ses capacités."""
    if not url.strip().lower().startswith(("http://", "https://")):
        raise LayerLoadError(tr("L'adresse doit commencer par http:// ou https://."))
    return parse_wms_capabilities(fetch_url(capabilities_url(url), timeout_ms))


def wms_uri(url: str, layer_name: str, crs_authid: str, image_format: str = "image/png") -> str:
    """Construit l'adresse de source d'une couche WMS pour QGIS."""
    uri = QgsDataSourceUri()
    uri.setParam("url", url.strip())
    uri.setParam("layers", layer_name)
    uri.setParam("styles", "")
    uri.setParam("crs", crs_authid)
    uri.setParam("format", image_format)
    uri.setParam("dpiMode", "7")
    uri.setParam("contextualWMSLegend", "0")
    return bytes(uri.encodedUri()).decode()


def wms_layer(url: str, layer: WmsLayerInfo, crs_authid: str,
              image_format: str = "image/png") -> LoadedLayer:
    """Crée la couche WMS (QGIS interroge alors le service)."""
    raster = QgsRasterLayer(wms_uri(url, layer.name, crs_authid, image_format),
                            layer.title, "wms")
    if not raster.isValid():
        raise LayerLoadError(
            tr("Impossible d'ajouter la couche WMS « {0} ». "
               "Vérifiez votre connexion Internet.").format(layer.title)
        )
    return LoadedLayer(raster)


def choose_wms_crs(available: list, preferred: list) -> str:
    """Choisit le premier SCR préféré proposé par la couche, sinon le premier proposé."""
    upper = {crs.upper(): crs for crs in available}
    for crs in preferred:
        if crs.upper() in upper:
            return upper[crs.upper()]
    return available[0] if available else "EPSG:4326"
