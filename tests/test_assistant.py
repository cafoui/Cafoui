"""Tests du cœur de Kpanlingan (module 6), sans réseau : l'IA est simulée."""

import json
import os
import sys

import pytest
from qgis.core import QgsProject, QgsRasterLayer
from qgis.PyQt import sip

from cafoui.assistant import client as client_module
from cafoui.assistant import credentials
from cafoui.assistant.client import (
    SYSTEM_PROMPT,
    AnthropicTransport,
    AssistantError,
    AssistantUnavailable,
    Conversation,
    Reply,
)
from cafoui.assistant.context import describe_project
from cafoui.assistant.executor import StepCancelled, StepError, execute_step
from cafoui.assistant.plan import (
    OPERATIONS,
    RESPONSE_SCHEMA,
    PlanFormatError,
    describe_step,
    parse_plan,
    validate_plan,
)
from cafoui.core.layers import add_layer
from cafoui.core.project import configure_project
from cafoui.layout.composer import saved_layout_names
from tests import data_factory as factory
from tests.data_factory import square


# ----------------------------------------------------------------------
# Données et IA simulée
# ----------------------------------------------------------------------
@pytest.fixture
def project(qgis_app):
    project = QgsProject()
    configure_project(project)
    add_layer(project, factory.memory_parcels())
    add_layer(project, factory.memory_polygons(
        [(square(434_000, 703_000, 4000), ["Cotonou"]),
         (square(429_000, 703_000, 2000), ["Abomey-Calavi"])], name="communes"))
    add_layer(project, factory.memory_points(crs_authid="EPSG:4326", name="villes"))
    yield project
    project.clear()
    sip.delete(project)


def step(operation, **values):
    """Étape au format JSON de l'IA (tous les champs présents, comme l'impose le schéma)."""
    data = {name: None for name in RESPONSE_SCHEMA["properties"]["steps"]["items"]["properties"]}
    data.update({"operation": operation, "explanation": "", "merge": False, "fields": [],
                 "only_selected": False, "grid": False, "thresholds": [], "themes": []})
    data.update(values)
    return data


def answer(kind="plan", message="", steps=()):
    return json.dumps({"kind": kind, "message": message, "steps": list(steps)})


class FakeTransport:
    """IA simulée : renvoie les réponses préparées, dans l'ordre."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def send(self, system, messages):
        self.calls.append([dict(m) for m in messages])
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return Reply(response, [{"type": "text", "text": response}])


def plan_of(project, *steps):
    plan = parse_plan(answer(steps=steps))
    validate_plan(plan, project)
    return plan


# ----------------------------------------------------------------------
# Description du projet : aucune donnée ne sort
# ----------------------------------------------------------------------
def test_project_description_has_no_data(project):
    description = describe_project(project)
    assert description["scr_du_projet"] == "EPSG:32631"
    layers = {layer["nom"]: layer for layer in description["couches"]}
    parcels, cities = layers["parcelles"], layers["villes"]
    assert parcels == {
        "nom": "parcelles", "scr": "EPSG:32631", "type": "vecteur", "geometrie": "polygone",
        "entites": 4, "entites_selectionnees": 0,
        "champs": [{"nom": "nom", "type": "texte"}, {"nom": "code", "type": "nombre"},
                   {"nom": "valeur", "type": "nombre"}],
    }
    assert cities["geometrie"] == "point" and cities["scr"] == "EPSG:4326"
    text = json.dumps(description, ensure_ascii=False)
    # Ni valeurs attributaires, ni coordonnées.
    for secret in ("Akpakpa", "Cotonou", "Abomey", "435000", "6.36"):
        assert secret not in text


# ----------------------------------------------------------------------
# Lecture et vérification des plans
# ----------------------------------------------------------------------
def test_schema_and_prompt_cover_the_catalog():
    items = RESPONSE_SCHEMA["properties"]["steps"]["items"]
    assert items["additionalProperties"] is False
    assert set(items["required"]) == set(items["properties"])
    assert items["properties"]["operation"]["enum"] == list(OPERATIONS)
    for key in OPERATIONS:
        assert f"- {key} :" in SYSTEM_PROMPT


def test_parse_question_and_errors():
    plan = parse_plan(answer("question", "Quelle couche de routes ?"))
    assert plan.kind == "question" and plan.steps == []
    with pytest.raises(PlanFormatError):
        parse_plan("pas du JSON")
    with pytest.raises(PlanFormatError):
        parse_plan(json.dumps({"kind": "autre", "message": "", "steps": []}))


def test_parse_keeps_only_useful_arguments(project):
    plan = parse_plan(answer(steps=[step("buffer", layer="parcelles", distance=500,
                                         expression="inutile", crs="EPSG:4326")]))
    assert plan.steps[0].arguments == {"layer": "parcelles", "distance": 500}


def test_valid_plan(project):
    plan = plan_of(
        project,
        step("select", layer="communes", expression="\"nom\" = 'Cotonou'"),
        step("buffer", layer="parcelles", distance=200, merge=True),
        step("clip", layer="@2", overlay="communes"),
        step("statistics", layer="@3", expression="$area / 10000", category_field=None),
        step("calculate_field", layer="parcelles", field="surf_ha", expression="$area / 10000"),
        step("layout", title="Parcelles", layer="@3", format="PDF"),
    )
    assert plan.errors() == []
    assert plan.is_executable()
    assert plan.steps[0].arguments["selection_mode"] == "new"
    assert plan.steps[4].arguments["field_type"] == "decimal"  # nouveau champ
    assert plan.steps[5].arguments["format"] == "pdf"


@pytest.mark.parametrize("bad_step, expected", [
    (step("buffer", layer="routes", distance=100), "Couche inconnue : « routes »"),
    (step("buffer", layer="parcelles", distance=0), "ne peut pas être nulle"),
    (step("buffer", layer="parcelles", distance=None), "Paramètre manquant : distance"),
    (step("clip", layer="parcelles", overlay="villes"), "couche de polygones"),
    (step("select", layer="parcelles", expression="\"surface\" > 3"), "Champ inconnu"),
    (step("select", layer="parcelles", expression="\"code\" >", ), "Expression incorrecte"),
    (step("select", layer="parcelles", expression="1=1", selection_mode="tout"),
     "Mode de sélection inconnu"),
    (step("dissolve", layer="communes", fields=["region"]), "Champ inconnu dans « communes »"),
    (step("reproject", layer="parcelles", crs="EPSG:999999"), "Système de coordonnées inconnu"),
    (step("export_layer", layer="parcelles", format="dxf"), "Format non pris en charge"),
    (step("statistics", layer="parcelles", expression="\"valeur\"", category_field="commune"),
     "Champ inconnu"),
    (step("calculate_field", layer="parcelles", field="x", field_type="blob", expression="1"),
     "Type de champ inconnu"),
    (step("buffer", layer="@1", distance=10), "ne désigne pas une étape précédente"),
])
def test_invalid_steps(project, bad_step, expected):
    plan = plan_of(project, bad_step)
    assert len(plan.errors()) == 1
    assert expected in plan.steps[0].error
    assert not plan.is_executable()


def test_references_and_dependencies(project):
    plan = plan_of(
        project,
        step("select", layer="parcelles", expression="\"code\" < 3"),
        step("buffer", layer="@1", distance=10),          # select ne produit pas de couche
        step("buffer", layer="inconnue", distance=10),
        step("clip", layer="@3", overlay="communes"),     # dépend d'une étape fausse
    )
    assert "ne produit pas de couche" in plan.steps[1].error
    assert "Dépend de l'étape 3" in plan.steps[3].error


def test_ambiguous_layer_name(project):
    add_layer(project, factory.memory_parcels())  # deuxième couche « parcelles »
    plan = plan_of(project, step("zoom", layer="parcelles"))
    assert "Plusieurs couches" in plan.steps[0].error


def test_describe_steps(project):
    plan = plan_of(
        project,
        step("select", layer="communes", expression="\"nom\" = 'Cotonou'"),
        step("buffer", layer="parcelles", distance=500, merge=True, only_selected=True),
        step("clip", layer="@2", overlay="communes"),
        step("dissolve", layer="communes", fields=[]),
        step("statistics", layer="@3", expression="$area / 10000", category_field="nom"),
        step("layout", title="Ma carte", format="png"),
    )
    texts = [describe_step(s) for s in plan.steps]
    assert texts[0] == "Sélectionner les entités de « communes » où \"nom\" = 'Cotonou'"
    assert texts[1] == ("Tampon de 500 m autour de « parcelles », tampons fusionnés "
                        "(entités sélectionnées seulement)")
    assert texts[2] == "Découper le résultat de l'étape 2 par « communes »"
    assert texts[3] == "Fusionner toutes les entités de « communes »"
    assert texts[4] == "Statistiques de $area / 10000 pour le résultat de l'étape 3, par nom"
    assert texts[5] == "Mise en page « Ma carte », exportée en PNG"


# ----------------------------------------------------------------------
# Exécution
# ----------------------------------------------------------------------
def test_execute_full_plan(project, tmp_path):
    plan = plan_of(
        project,
        step("buffer", layer="parcelles", distance=100),
        step("clip", layer="@1", overlay="communes"),
        step("statistics", layer="@2", expression="$area / 10000"),
        step("calculate_field", layer="parcelles", field="surf_ha", expression="$area / 10000"),
        step("zoom", layer="@2"),
        step("export_layer", layer="@2", format="gpkg"),
        step("layout", title="Parcelles tamponnées", layer="@2", format="pdf", grid=True),
    )
    assert plan.errors() == []
    assert describe_step(plan.steps[6]).endswith(", avec carroyage")
    outputs = {}
    asked = []

    def ask_path(kind, suggested):
        asked.append((kind, suggested))
        return str(tmp_path / suggested)

    results = [execute_step(s, project, outputs, ask_path) for s in plan.steps]

    buffered = results[0].layer
    assert buffered.featureCount() == 4 and outputs[1] is buffered
    assert project.mapLayer(buffered.id()) is not None
    # Les parcelles 1, 2 et 4 touchent une commune ; la 3 est dehors.
    assert results[1].layer.featureCount() == 3
    headers, rows = results[2].table
    assert headers == ["Statistique", "Valeur"] and rows[0] == ["Effectif", 3]
    parcels = project.mapLayersByName("parcelles")[0]
    assert parcels.fields().indexOf("surf_ha") >= 0 and parcels.isEditable()
    assert "Champ créé" in results[3].message
    assert results[4].zoom_layer is results[1].layer
    assert os.path.exists(results[5].path) and results[5].path.endswith(".gpkg")
    assert os.path.exists(results[6].path) and results[6].path.endswith(".pdf")
    assert saved_layout_names(project) == ["Mise en page 1"]
    from cafoui.layout.composer import load_layout_settings
    assert load_layout_settings(project, "Mise en page 1").show_grid
    assert asked[0][0] == "gpkg" and asked[1] == ("pdf", "Parcelles tamponnées")
    parcels.rollBack()


def test_select_then_only_selected(project):
    plan = plan_of(
        project,
        step("select", layer="parcelles", expression="\"code\" <= 2"),
        step("buffer", layer="parcelles", distance=10, only_selected=True),
    )
    outputs = {}
    first = execute_step(plan.steps[0], project, outputs)
    assert first.message == "2 entité(s) sélectionnée(s) dans « parcelles »."
    assert execute_step(plan.steps[1], project, outputs).layer.featureCount() == 2


def test_execution_errors(project):
    plan = plan_of(project,
                   step("buffer", layer="parcelles", distance=10),
                   step("clip", layer="@1", overlay="communes"),
                   step("export_layer", layer="parcelles", format="shp"))
    with pytest.raises(StepError, match="Exécutez d'abord l'étape 1"):
        execute_step(plan.steps[1], project, {})
    with pytest.raises(StepCancelled):
        execute_step(plan.steps[2], project, {}, ask_path=lambda kind, name: "")
    # Le résultat d'une étape retiré de la carte entre-temps.
    outputs = {}
    layer = execute_step(plan.steps[0], project, outputs).layer
    project.removeMapLayer(layer.id())
    with pytest.raises(StepError, match="retiré de la carte"):
        execute_step(plan.steps[1], project, outputs)


# ----------------------------------------------------------------------
# Conversation
# ----------------------------------------------------------------------
def test_conversation_plan(project):
    transport = FakeTransport(answer(message="Tampon puis zoom.", steps=[
        step("buffer", layer="parcelles", distance=300), step("zoom", layer="@1")]))
    conversation = Conversation(lambda: transport)
    plan = conversation.ask("Tampon de 300 m autour des parcelles", project)
    assert plan.is_executable() and plan.message == "Tampon puis zoom."
    [messages] = transport.calls
    assert len(messages) == 1 and messages[0]["role"] == "user"
    assert "Tampon de 300 m autour des parcelles" in messages[0]["content"]
    assert '"nom": "parcelles"' in messages[0]["content"]
    assert [m["role"] for m in conversation.history] == ["user", "assistant"]


def test_conversation_repairs_once(project):
    transport = FakeTransport(
        answer(steps=[step("buffer", layer="routes", distance=50)]),
        answer(steps=[step("buffer", layer="parcelles", distance=50)]),
    )
    conversation = Conversation(lambda: transport)
    plan = conversation.ask("tampon", project)
    assert plan.errors() == []
    assert len(transport.calls) == 2
    repair = transport.calls[1][-1]
    assert repair["role"] == "user" and "Couche inconnue : « routes »" in repair["content"]
    assert [m["role"] for m in conversation.history] == ["user", "assistant", "user", "assistant"]

    # Toujours faux après la correction : le plan est rendu avec ses erreurs.
    transport.responses = [answer(steps=[step("zoom", layer="x")]),
                           answer(steps=[step("zoom", layer="y")])]
    plan = conversation.ask("zoom", project)
    assert "Couche inconnue : « y »" in plan.steps[0].error
    assert len(transport.calls) == 4


def test_conversation_question_and_failures(project):
    transport = FakeTransport(answer("question", "Quel rayon ?"),
                              AssistantError("hors ligne"))
    conversation = Conversation(lambda: transport)
    plan = conversation.ask("tampon autour des écoles", project)
    assert plan.kind == "question" and plan.message == "Quel rayon ?"
    with pytest.raises(AssistantError, match="hors ligne"):
        conversation.ask("encore", project)
    # La demande restée sans réponse est retirée : l'historique alterne toujours.
    assert [m["role"] for m in conversation.history] == ["user", "assistant"]
    with pytest.raises(AssistantError, match="Écrivez d'abord"):
        conversation.start("   ", project)
    conversation.reset()
    assert conversation.history == []


# ----------------------------------------------------------------------
# Appel à l'IA (sans réseau)
# ----------------------------------------------------------------------
class _Block:
    def __init__(self, text):
        self.type, self.text = "text", text


class _Response:
    def __init__(self, text, stop_reason="end_turn"):
        self.content = [_Block(text)]
        self.stop_reason = stop_reason


class _FakeClient:
    """Imite ``client.beta.messages.create`` et retient les paramètres."""

    def __init__(self, response):
        self.kwargs = None
        self.beta = self
        self.messages = self
        self._response = response

    def create(self, **kwargs):
        self.kwargs = kwargs
        return self._response


def test_transport_request_parameters():
    pytest.importorskip("anthropic")  # facultatif sous QGIS : on saute le test s'il manque
    fake = _FakeClient(_Response(answer("question", "?")))
    reply = AnthropicTransport(client=fake).send("consignes", [{"role": "user", "content": "x"}])
    assert json.loads(reply.text)["kind"] == "question"
    kwargs = fake.kwargs
    assert kwargs["model"] == "claude-opus-5-5"
    assert kwargs["betas"] == ["server-side-fallback-2026-07-01"]
    assert kwargs["fallbacks"] == "default"
    assert kwargs["output_config"]["format"] == {"type": "json_schema", "schema": RESPONSE_SCHEMA}
    assert kwargs["output_config"]["effort"] == "medium"
    assert kwargs["system"][0]["cache_control"] == {"type": "ephemeral"}


@pytest.mark.parametrize("stop_reason, expected", [("refusal", "ne peut pas traiter"),
                                                   ("max_tokens", "coupée")])
def test_transport_stop_reasons(stop_reason, expected):
    pytest.importorskip("anthropic")
    fake = _FakeClient(_Response("{}", stop_reason))
    with pytest.raises(AssistantError, match=expected):
        AnthropicTransport(client=fake).send("s", [])


def test_transport_offline():
    """Serveur injoignable (comme sans Internet) : message clair, pas de plantage."""
    anthropic = pytest.importorskip("anthropic")
    client = anthropic.Anthropic(api_key="cle-de-test", base_url="http://127.0.0.1:9",
                                 max_retries=0, timeout=5)
    with pytest.raises(AssistantError, match="pas joignable"):
        AnthropicTransport(client=client).send("s", [{"role": "user", "content": "x"}])


def test_transport_without_key(monkeypatch, tmp_path):
    anthropic = pytest.importorskip("anthropic")
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    client = anthropic.Anthropic(base_url="http://127.0.0.1:9", max_retries=0)
    with pytest.raises(AssistantUnavailable, match="Aucune clé"):
        AnthropicTransport(client=client).send("s", [{"role": "user", "content": "x"}])


def test_missing_library(monkeypatch):
    monkeypatch.setitem(sys.modules, "anthropic", None)
    with pytest.raises(AssistantUnavailable, match="python -m pip install anthropic"):
        client_module.load_sdk()


# ----------------------------------------------------------------------
# Clé API chiffrée
# ----------------------------------------------------------------------
def test_api_key_storage(qgis_app):
    assert not credentials.has_saved_key()
    assert credentials.load_api_key() == ""
    with pytest.raises(credentials.CredentialsError, match="Saisissez la clé"):
        credentials.save_api_key("  ", "secret")
    credentials.save_api_key("sk-ant-test-1", "mot-de-passe-principal")
    assert credentials.has_saved_key() and credentials.is_unlocked()
    assert credentials.master_password_exists()
    assert credentials.load_api_key() == "sk-ant-test-1"
    # Remplacer la clé garde la même configuration.
    config_id = credentials.saved_config_id()
    credentials.save_api_key("sk-ant-test-2")
    assert credentials.saved_config_id() == config_id
    assert credentials.load_api_key() == "sk-ant-test-2"
    credentials.forget_api_key()
    assert not credentials.has_saved_key()


# ----------------------------------------------------------------------
# Limites du Bénin (module 7a)
# ----------------------------------------------------------------------
def test_benin_operations(project):
    plan = plan_of(
        project,
        step("commune", commune="seme kpodji"),
        step("clip", layer="parcelles", overlay="@1"),
        step("boundaries", level="communes"),
        step("by_commune", layer="villes", field="rang"),
    )
    assert plan.errors() == []
    assert plan.steps[0].arguments["commune"] == "Sèmè-Podji"   # nom officiel retenu
    assert describe_step(plan.steps[0]) == "Extraire la commune de Sèmè-Podji"
    assert describe_step(plan.steps[2]) == "Ajouter les communes du Bénin"
    assert describe_step(plan.steps[3]) == "Résumer « villes » par commune (somme de « rang »)"
    outputs = {}
    results = [execute_step(s, project, outputs) for s in plan.steps]
    assert results[0].layer.name() == "Commune de Sèmè-Podji"
    assert project.mapLayer(outputs[1].id()) is not None
    assert results[2].layer.name() == "Communes du Bénin"
    # Une seconde demande réutilise la couche déjà présente.
    again = execute_step(plan.steps[2], project, outputs)
    assert again.layer is results[2].layer and "déjà dans la carte" in again.message
    headers, rows = results[3].table
    assert headers[-1] == "Somme de rang" and len(rows) == 77


def test_benin_operation_errors(project):
    plan = plan_of(
        project,
        step("commune", commune="Djugou"),
        step("boundaries", level="arrondissements"),
        step("by_commune", layer="villes", field="population"),
    )
    errors = dict(plan.errors())
    assert "Vouliez-vous dire : Djougou" in errors[1]
    assert "Niveau inconnu" in errors[2]
    assert "Champ inconnu" in errors[3]


def test_overlaps_operation(project):
    from cafoui.core import land

    parcels, markers = land.new_parcels_layer(), land.new_markers_layer()
    square_markers = [land.Marker("B1", 431250, 705120), land.Marker("B2", 431280, 705120),
                      land.Marker("B3", 431280, 705160), land.Marker("B4", 431250, 705160)]
    land.add_parcel(parcels, markers, square_markers, "P-1")
    land.add_parcel(parcels, markers, [land.Marker(m.name, m.x + 10, m.y)
                                       for m in square_markers], "P-2")
    add_layer(project, parcels)
    plan = plan_of(project, step("overlaps", layer="Parcelles"), step("overlaps", layer="villes"))
    assert plan.steps[0].error == "" and "pas de polygones" in plan.steps[1].error
    result = execute_step(plan.steps[0], project, {})
    assert result.message == "1 chevauchement(s) dans « Parcelles »."
    assert result.table[1] == [["P-1", "P-2", 800.0]]
    assert project.mapLayersByName("Chevauchements — Parcelles")


def test_flood_operations(project, tmp_path):
    from tests.test_flood import vector, write_dem

    add_layer(project, QgsRasterLayer(write_dem(str(tmp_path / "mnt.tif")), "mnt"))
    add_layer(project, vector("LineString", ["LINESTRING(431005 710000, 431005 708000)"],
                              "riviere"))
    add_layer(project, vector("Point", ["POINT(431010 709000)"], "ecoles"))
    plan = plan_of(project, step("flood_zones", layer="mnt", overlay="riviere"),
                   step("exposure", layer="ecoles", overlay="@1"),
                   step("flood_zones", layer="communes", overlay="riviere"),
                   step("flood_zones", layer="mnt", overlay="villes"),
                   step("exposure", layer="ecoles", overlay="mnt"))
    errors = [s.error for s in plan.steps]
    assert errors[:2] == ["", ""]
    assert "modèle numérique de terrain" in errors[2]
    assert "cours d'eau" in errors[3]
    assert "zones inondables" in errors[4]
    assert "MNT « mnt »" in describe_step(plan.steps[0])

    asked = []
    result = execute_step(plan.steps[0], project, {}, ask_path=lambda kind, name: asked.append(
        kind) or str(tmp_path / name))
    assert asked == ["tif"] and result.path.endswith(".tif")
    assert result.table[1][0][0] == "Très élevé"
    outputs = {1: result.layer}
    result = execute_step(plan.steps[1], project, outputs)
    assert [f["risque"] for f in result.layer.getFeatures()] == ["Très élevé"]
    assert project.mapLayersByName("ecoles — exposition aux inondations")


# ----------------------------------------------------------------------
# Symbologie et étiquettes (module 14a)
# ----------------------------------------------------------------------
def test_style_operations(project, tmp_path):
    from qgis.core import QgsRasterLayer

    from cafoui.core.symbology import label_settings, legend_items, style_kind

    dem = QgsRasterLayer(factory.make_geotiff(str(tmp_path)), "mnt")
    add_layer(project, dem)
    plan = plan_of(
        project,
        step("style", layer="parcelles", style_mode="classes", field="valeur", classes=3,
             ramp="verts"),
        step("style", layer="communes", style_mode="categories", field="nom"),
        step("style", layer="villes", style_mode="single", color="#aa3300"),
        step("style", layer="mnt", style_mode="raster"),
        step("labels", layer="villes", field="nom"),
        step("labels", layer="villes"),
    )
    assert plan.errors() == []
    assert plan.steps[0].arguments["method"] == "jenks"            # valeur par défaut
    assert [describe_step(s) for s in plan.steps] == [
        "Colorer « parcelles » en 3 classes de « valeur » (seuils naturels (jenks), "
        "dégradé verts)",
        "Colorer « communes » par catégories de « nom »",
        "Dessiner « villes » d'une seule couleur (#aa3300)",
        "Dégradé relief (vert → brun → blanc) pour le raster « mnt »",
        "Étiqueter « villes » avec « nom »",
        "Retirer les étiquettes de « villes »",
    ]
    layers = {name: project.mapLayersByName(name)[0]
              for name in ("parcelles", "communes", "villes", "mnt")}
    results = [execute_step(s, project, {}) for s in plan.steps[:5]]
    assert style_kind(layers["parcelles"]) == "classes"
    assert legend_items(layers["parcelles"])[-1][1] == "#1d5b28"
    assert results[1].message == "« communes » colorée en 2 catégorie(s) de « nom »."
    assert layers["villes"].renderer().symbol().color().name() == "#aa3300"
    assert style_kind(layers["mnt"]) == "raster" and "0,0 à 9,0" in results[3].message
    assert label_settings(layers["villes"])["field"] == "nom"
    execute_step(plan.steps[5], project, {})
    assert not layers["villes"].labelsEnabled()


@pytest.mark.parametrize("bad_step, expected", [
    (step("style", layer="parcelles", style_mode="heatmap"), "Représentation inconnue"),
    (step("style", layer="parcelles", style_mode="classes", field="nom"),
     "pas un champ numérique"),
    (step("style", layer="parcelles", style_mode="categories"), "Paramètre manquant : field"),
    (step("style", layer="parcelles", style_mode="classes", field="code", classes=30),
     "entre 2 et 12"),
    (step("style", layer="parcelles", style_mode="classes", field="code", ramp="arc-en-ciel"),
     "Dégradé inconnu"),
    (step("style", layer="parcelles", style_mode="classes", field="code", method="kmeans"),
     "Méthode de classement inconnue"),
    (step("style", layer="parcelles", style_mode="single", color="rougeâtre"),
     "Couleur invalide"),
    (step("style", layer="parcelles", style_mode="raster"), "seulement pour lui"),
    (step("labels", layer="parcelles", field="surface"), "Champ inconnu"),
])
def test_invalid_style_steps(project, bad_step, expected):
    plan = plan_of(project, bad_step)
    assert expected in plan.steps[0].error


def test_relief_operations(project, tmp_path):
    from tests import data_factory as factory

    add_layer(project, QgsRasterLayer(factory.make_dem(str(tmp_path)), "mnt"))
    plan = plan_of(project, step("contours", layer="mnt", distance=10),
                   step("slope", layer="mnt", method="degrees"),
                   step("hillshade", layer="mnt"),
                   step("contours", layer="mnt", distance=0),
                   step("contours", layer="villes", distance=5),
                   step("slope", layer="mnt", method="radians"),
                   step("style", layer="@1", style_mode="single"))
    errors = [s.error for s in plan.steps]
    assert errors[:3] == ["", "", ""] and errors[6] == ""
    assert "positif" in errors[3]
    assert "modèle numérique de terrain" in errors[4]
    assert "radians" in errors[5]
    assert describe_step(plan.steps[0]) == "Courbes de niveau tous les 10 m d'après le MNT « mnt »"
    assert "en degrés" in describe_step(plan.steps[1])
    assert describe_step(plan.steps[2]) == "Relief ombré d'après le MNT « mnt »"

    asked = []

    def ask_path(kind, name):
        asked.append((kind, name))
        return str(tmp_path / name)

    outputs = {}
    results = [execute_step(s, project, outputs, ask_path) for s in plan.steps[:3]]
    assert asked == [("gpkg", "courbes_niveau_mnt"), ("tif", "pentes_mnt"),
                     ("tif", "ombrage_mnt")]
    assert results[0].layer.name() == "Courbes de niveau (10 m)"
    assert results[0].path.endswith("courbes_niveau_mnt.gpkg")
    assert results[1].layer.name() == "Pentes (degrés)"
    assert outputs[3].name() == "Ombrage"
    # « Annuler » dans le choix du fichier : l'étape est abandonnée sans erreur.
    with pytest.raises(StepCancelled):
        execute_step(plan.steps[2], project, {}, lambda kind, name: "")


def test_select_location_operation(project):
    plan = plan_of(project,
                   step("select_location", layer="villes", overlay="communes", method="within"),
                   step("select_location", layer="villes", overlay="communes", method="near",
                        distance=30000, selection_mode="add"),
                   step("select_location", layer="villes", overlay="communes", method="loin"),
                   step("select_location", layer="villes", overlay="communes", method="near"),
                   step("export_layer", layer="villes", format="gpx", only_selected=True))
    errors = [s.error for s in plan.steps]
    assert errors[:2] == ["", ""] and errors[4] == ""
    assert "Relation inconnue" in errors[2]
    assert "Distance invalide" in errors[3]
    assert describe_step(plan.steps[0]) == \
        "Sélectionner les entités de « villes » entièrement dans « communes »"
    assert describe_step(plan.steps[1]) == \
        "Ajouter à la sélection les entités de « villes » à moins de 30 000 m de « communes »"
    villes = project.mapLayersByName("villes")[0]
    result = execute_step(plan.steps[0], project, {})
    assert result.message == "1 entité(s) sélectionnée(s) dans « villes »."
    assert [f["nom"] for f in villes.getSelectedFeatures()] == ["Cotonou"]
    result = execute_step(plan.steps[1], project, {})
    assert sorted(f["nom"] for f in villes.getSelectedFeatures()) == ["Cotonou", "Porto-Novo"]


def test_quality_operations(project):
    from tests.test_quality import make_layer

    parcels = make_layer()
    parcels.setName("lots")      # le projet de test a déjà une couche « parcelles »
    project.addMapLayer(parcels)
    plan = plan_of(project, step("check_layer", layer="lots"),
                   step("repair", layer="lots"),
                   step("check_layer", layer="@2"),
                   step("check_layer", layer="absente"))
    errors = [s.error for s in plan.steps]
    assert errors[:3] == ["", "", ""] and errors[3]
    assert describe_step(plan.steps[1]) == \
        "Réparer les géométries de « lots » dans une copie"

    outputs = {}
    first = execute_step(plan.steps[0], project, outputs)
    assert first.message.startswith("« lots » : 6 anomalie(s)")
    assert first.layer.name() == "Anomalies — lots" and len(first.table[1]) == 6
    repaired = execute_step(plan.steps[1], project, outputs)
    assert outputs[2] is repaired.layer and "1 réparée(s)" in repaired.message
    again = execute_step(plan.steps[2], project, outputs)
    # Restent les chevauchements et le trou : la réparation ne touche pas la topologie.
    assert {row[0] for row in again.table[1]} == {"Chevauchement", "Trou entre polygones"}


def test_raster_operations(project, tmp_path):
    """Module 20 : statistiques zonales et découpe d'un raster par Kpanlingan."""
    import numpy
    from qgis.core import QgsRasterLayer

    from tests.test_raster import SIZE, X0, Y0, square, write_tif

    rows = numpy.repeat(numpy.arange(SIZE, dtype=float)[:, None], SIZE, axis=1)
    dem = QgsRasterLayer(write_tif(tmp_path / "alti.tif", [rows]), "alti")
    project.addMapLayer(dem)
    zones = square(0, 0, 0, name="quartiers", features=[("A", X0, Y0, 50),
                                                        ("B", X0 + 100, Y0 - 100, 50)])
    zones.dataProvider().renameAttributes({0: "nom"})
    project.addMapLayer(zones)
    plan = plan_of(project, step("zonal_statistics", layer="quartiers", overlay="alti"),
                   step("clip_raster", layer="alti", overlay="quartiers"),
                   step("clip_raster", layer="alti", commune="cotonou"),
                   step("zonal_statistics", layer="alti", overlay="quartiers"),
                   step("clip_raster", layer="alti"),
                   step("clip_raster", layer="quartiers", overlay="quartiers"))
    errors = [s.error for s in plan.steps]
    assert errors[:3] == ["", "", ""]
    assert "polygones" in errors[3] and "commune" in errors[4] and "raster" in errors[5]
    assert plan.steps[2].arguments["commune"] == "Cotonou"
    assert describe_step(plan.steps[0]) == \
        "Statistiques du raster « alti » dans chaque polygone de « quartiers »"
    assert describe_step(plan.steps[2]) == "Découper le raster « alti » sur la commune de Cotonou"

    outputs = {}
    result = execute_step(plan.steps[0], project, outputs)
    headers, rows_table = result.table
    assert headers == ["nom", "Moyenne", "Minimum", "Maximum", "Nombre de cellules"]
    assert rows_table == [["A", 2.0, 0.0, 4.0, 25], ["B", 12.0, 10.0, 14.0, 25]]
    clipped = execute_step(plan.steps[1], project, outputs,
                           lambda kind, name: str(tmp_path / f"{name}.{kind}"))
    assert clipped.layer.name() == "alti (découpé)"
    assert os.path.isfile(clipped.path) and clipped.path.endswith("alti_decoupe.tif")


def test_hydrology_operations(project, tmp_path):
    """Module 21 : cours d'eau, bassins versants, exposition, inondation par écoulement."""
    from qgis.core import QgsRasterLayer

    from cafoui.core.hydrology import HYDRO_PROPERTY
    from tests.test_flood import vector, write_dem
    from tests.test_hydrology import points_layer

    dem = QgsRasterLayer(write_dem(str(tmp_path / "mnt.tif")), "mnt")
    project.addMapLayer(dem)
    exits = points_layer(["POINT(431005 709000)"], ["Pont"])
    project.addMapLayer(exits)
    river = vector("LineString", ["LINESTRING(431005 710000, 431005 708000)"], "riviere")
    project.addMapLayer(river)
    plan = plan_of(project, step("streams", layer="mnt", distance=0.5),
                   step("watershed", layer="mnt", overlay="exutoires"),
                   step("watershed", layer="mnt"),
                   step("aspect", layer="mnt"),
                   step("flood_zones", layer="mnt", overlay="riviere", method="flow"),
                   step("streams", layer="mnt", distance=-1),
                   step("watershed", layer="mnt", overlay="riviere"),
                   step("flood_zones", layer="mnt", overlay="riviere", method="pluie"),
                   step("aspect", layer="riviere"))
    errors = [s.error for s in plan.steps]
    assert errors[:5] == ["", "", "", "", ""]
    assert "positif" in errors[5] and "points" in errors[6] and "inconnue" in errors[7]
    assert "modèle numérique" in errors[8]
    assert describe_step(plan.steps[0]) == \
        "Cours d'eau d'après le MNT « mnt » (à partir de 0,5 km² drainés)"
    assert describe_step(plan.steps[1]) == \
        "Bassins versants des exutoires de « exutoires », d'après le MNT « mnt »"
    assert describe_step(plan.steps[2]) == \
        "Grands bassins versants du MNT « mnt » (plus de 1 km²)"
    assert describe_step(plan.steps[4]).endswith("(en suivant l'écoulement)")

    def ask(kind, name):
        return str(tmp_path / f"{name}.{kind}")

    outputs = {}
    result = execute_step(plan.steps[0], project, outputs, ask)
    assert result.layer.customProperty(HYDRO_PROPERTY) == "streams"
    assert "tronçons" in result.message and result.path.endswith("cours_eau_mnt.gpkg")
    result = execute_step(plan.steps[1], project, outputs, ask)
    headers, rows = result.table
    assert headers == ["Bassin", "Surface (km²)"] and rows[0][0] == "Pont"
    result = execute_step(plan.steps[3], project, outputs, ask)
    assert result.layer.name() == "Exposition des versants"
    result = execute_step(plan.steps[4], project, outputs, ask)
    assert "Zones inondables enregistrées" in result.message


def test_access_operations(project):
    """Module 22 : zones desservies et service le plus proche par la route."""
    from cafoui.core.network import NETWORK_PROPERTY
    from tests.test_network import km, points_layer, roads_layer

    add_layer(project, roads_layer())
    add_layer(project, points_layer([km(0, 0), km(5, 5)], ["Nord", "Sud"], "centres"))
    add_layer(project, points_layer([km(1, 0), km(4, 5), km(5, 0)], ["A", "B", "C"], "localites"))
    plan = plan_of(project,
                   step("service_areas", layer="centres", roads="routes", thresholds=[2, 1, 2]),
                   step("service_areas", layer="centres", roads="routes", method="time"),
                   step("nearest_service", layer="localites", overlay="centres", roads="routes",
                        distance=3, field="nom"),
                   step("nearest_service", layer="localites", overlay="centres", roads="routes",
                        method="time", distance=12),
                   step("service_areas", layer="centres", roads="localites"),
                   step("service_areas", layer="routes", roads="routes"),
                   step("service_areas", layer="centres", roads="routes", thresholds=[-1]),
                   step("nearest_service", layer="localites", overlay="centres", roads="routes",
                        method="velo"),
                   step("nearest_service", layer="localites", overlay="centres", roads="routes",
                        field="inconnu"),
                   step("nearest_service", layer="localites", overlay="centres"))
    errors = [s.error for s in plan.steps]
    assert errors[:4] == ["", "", "", ""]
    assert "lignes" in errors[4] and "routes (lignes)" in errors[4]
    assert "points ou des polygones" in errors[5]
    assert "positifs" in errors[6] and "inconnu" in errors[7]
    assert "Champ inconnu" in errors[8] and "roads" in errors[9]
    assert plan.steps[0].arguments["thresholds"] == [1.0, 2.0]   # triés, sans doublon
    assert describe_step(plan.steps[0]) == \
        "Zones desservies à moins de 1, 2 km par les routes de « routes », autour de « centres »"
    assert describe_step(plan.steps[1]).startswith("Zones desservies à moins de 10, 20, 30 min")
    assert describe_step(plan.steps[2]) == (
        "Service de « centres » le plus proche de chaque lieu de « localites », par les routes "
        "de « routes » ; lieux isolés au-delà de 3 km")
    assert "en temps de trajet" in describe_step(plan.steps[3])

    outputs = {}
    result = execute_step(plan.steps[0], project, outputs, None)
    assert result.layer.customProperty(NETWORK_PROPERTY) == "service_zones"
    assert "Surface desservie" in result.message
    assert len([layer for layer in project.mapLayers().values()
                if layer.customProperty(NETWORK_PROPERTY, "")]) == 2
    result = execute_step(plan.steps[2], project, outputs, None)
    rows = {f["nom"]: f for f in result.layer.getFeatures()}
    assert rows["A"]["service"] == "Nord" and rows["B"]["service"] == "Sud"
    assert rows["C"]["isole"] == "oui"                       # 5 km du plus proche
    headers, table = result.table
    assert headers[2] == "Distance moyenne (km)"
    result = execute_step(plan.steps[3], project, outputs, None)
    assert result.table[0][2] == "Durée moyenne (min)"


def test_osm_operation(project, tmp_path, monkeypatch):
    """Module 23 : couches tirées du dernier extrait OpenStreetMap choisi."""
    from cafoui.core import osm
    from tests.test_osm import write_osm

    source = write_osm(tmp_path / "benin.osm")
    monkeypatch.setattr(osm, "last_source", lambda: "")
    plan = plan_of(project,
                   step("osm_extract", themes=["routes", "ecoles", "routes"], commune="cotonou"),
                   step("osm_extract", overlay="communes", only_selected=False),
                   step("osm_extract"),
                   step("osm_extract", themes=["pistes"]),
                   step("osm_extract", commune="Cotonou", overlay="communes"),
                   step("osm_extract", overlay="villes"),
                   step("osm_extract", commune="Atlantide"),
                   step("nearest_service", layer="villes", overlay="@1", roads="@1"))
    errors = [s.error for s in plan.steps]
    assert errors[:3] == ["", "", ""]
    assert "inconnu" in errors[3] and "pas les deux" in errors[4]
    assert "polygones" in errors[5] and errors[6]
    assert errors[7] == ""                       # @N : une couche produite par l'étape 1
    assert plan.steps[0].arguments == {"themes": ["routes", "ecoles"], "commune": "Cotonou"}
    assert describe_step(plan.steps[0]) == \
        "Extraire d'OpenStreetMap (routes, écoles) sur la commune de Cotonou"
    assert describe_step(plan.steps[1]).endswith("dans les polygones de « communes »")
    assert describe_step(plan.steps[2]).startswith("Extraire d'OpenStreetMap (routes, écoles")

    def ask(kind, name):
        return str(tmp_path / f"{name}.{kind}")

    outputs = {}
    with pytest.raises(StepError, match="Insérer"):
        execute_step(plan.steps[0], project, outputs, ask)
    monkeypatch.setattr(osm, "last_source", lambda: source)
    result = execute_step(plan.steps[0], project, outputs, ask)
    assert result.layer.customProperty(osm.OSM_PROPERTY) == "routes"
    assert outputs[1] is result.layer and result.path.endswith("osm_cotonou.gpkg")
    assert result.table[1] == [["Routes", 2], ["Écoles", 2]]
    result = execute_step(plan.steps[1], project, outputs, ask)
    assert result.path.endswith("osm_communes.gpkg")
    assert result.layer.customProperty(osm.OSM_PROPERTY) == "routes"
