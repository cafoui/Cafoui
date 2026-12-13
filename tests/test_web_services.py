"""Tests des fonds de carte XYZ et WMS (sans accès Internet)."""

from urllib.parse import parse_qsl

import pytest

from cafoui.core.layers import LayerLoadError
from cafoui.core.web_services import (
    ATTRIBUTION_PROPERTY,
    OPENSTREETMAP,
    XyzSource,
    capabilities_url,
    check_xyz_reachable,
    choose_wms_crs,
    fetch_wms_capabilities,
    parse_wms_capabilities,
    validate_xyz_url,
    wms_uri,
    xyz_layer,
    xyz_test_tile_url,
    xyz_uri,
)

CAPABILITIES_130 = b"""<?xml version="1.0"?>
<WMS_Capabilities version="1.3.0" xmlns="http://www.opengis.net/wms">
  <Service><Name>WMS</Name><Title>Service de test</Title></Service>
  <Capability>
    <Request><GetMap>
      <Format>image/png</Format><Format>image/jpeg</Format>
    </GetMap></Request>
    <Layer>
      <Title>Racine</Title>
      <CRS>EPSG:4326</CRS>
      <Layer><Name>communes</Name><Title>Communes du Benin</Title><CRS>EPSG:32631</CRS></Layer>
      <Layer><Name>routes</Name><Title>Routes</Title></Layer>
    </Layer>
  </Capability>
</WMS_Capabilities>"""

CAPABILITIES_111 = b"""<?xml version="1.0"?>
<WMT_MS_Capabilities version="1.1.1">
  <Service><Title>Ancien service</Title></Service>
  <Capability><Request><GetMap><Format>image/png</Format></GetMap></Request>
    <Layer><SRS>EPSG:4326</SRS><Layer><Name>fleuves</Name><Title>Fleuves</Title></Layer></Layer>
  </Capability>
</WMT_MS_Capabilities>"""


def test_validate_xyz_url():
    validate_xyz_url(OPENSTREETMAP.url)
    with pytest.raises(LayerLoadError, match="http"):
        validate_xyz_url("tile.openstreetmap.org/{z}/{x}/{y}.png")
    with pytest.raises(LayerLoadError, match=r"\{z\}"):
        validate_xyz_url("https://exemple.bj/{x}/{y}.png")


def test_xyz_uri_and_layer(qgis_app):
    uri = xyz_uri(OPENSTREETMAP)
    assert "type=xyz" in uri and "zmax=19" in uri
    loaded = xyz_layer(OPENSTREETMAP)
    assert loaded.layer.isValid()
    assert loaded.layer.providerType() == "wms"
    assert loaded.layer.customProperty(ATTRIBUTION_PROPERTY) == "© contributeurs OpenStreetMap"


def test_xyz_test_tile_url():
    assert xyz_test_tile_url(OPENSTREETMAP) == "https://tile.openstreetmap.org/0/0/0.png"


def test_unreachable_service_gives_clear_error(qgis_app):
    # Port local fermé : simule l'absence de connexion, sans dépendre d'Internet.
    source = XyzSource("Test", "http://127.0.0.1:9/{z}/{x}/{y}.png")
    with pytest.raises(LayerLoadError, match="connexion Internet"):
        check_xyz_reachable(source, timeout_ms=3000)
    with pytest.raises(LayerLoadError, match="connexion Internet"):
        fetch_wms_capabilities("http://127.0.0.1:9/wms", timeout_ms=3000)


def test_capabilities_url():
    url = capabilities_url("https://exemple.bj/wms?map=benin")
    assert "map=benin" in url and "SERVICE=WMS" in url and "REQUEST=GetCapabilities" in url
    # Pas de doublon si les paramètres sont déjà présents.
    url = capabilities_url("https://exemple.bj/wms?service=WMS&request=GetCapabilities")
    assert url.upper().count("SERVICE=") == 1


def test_parse_capabilities_130():
    caps = parse_wms_capabilities(CAPABILITIES_130)
    assert caps.title == "Service de test"
    assert caps.formats == ["image/png", "image/jpeg"]
    assert [layer.name for layer in caps.layers] == ["communes", "routes"]
    # Les SCR du parent sont hérités par les couches enfants.
    assert caps.layers[0].crs == ["EPSG:32631", "EPSG:4326"]
    assert caps.layers[1].crs == ["EPSG:4326"]


def test_parse_capabilities_111():
    caps = parse_wms_capabilities(CAPABILITIES_111)
    assert caps.layers[0].name == "fleuves"
    assert caps.layers[0].crs == ["EPSG:4326"]


def test_parse_invalid_capabilities():
    with pytest.raises(LayerLoadError):
        parse_wms_capabilities(b"<html>Erreur 404</html>")
    with pytest.raises(LayerLoadError):
        parse_wms_capabilities(b"pas du xml")


def test_wms_uri_and_crs_choice():
    uri = wms_uri("https://exemple.bj/wms", "communes", "EPSG:32631")
    # QGIS 4 encode toutes les valeurs (%3A pour « : ») : on compare les valeurs décodées.
    params = dict(parse_qsl(uri, keep_blank_values=True))
    assert params["layers"] == "communes" and params["crs"] == "EPSG:32631"
    assert params["format"] == "image/png" and params["url"] == "https://exemple.bj/wms"
    assert choose_wms_crs(["EPSG:4326", "EPSG:32631"], ["EPSG:32631"]) == "EPSG:32631"
    assert choose_wms_crs(["EPSG:3857"], ["EPSG:32631", "EPSG:4326"]) == "EPSG:3857"
