"""Dialogue avec l'IA de Kpanlingan (Claude, via la bibliothèque officielle ``anthropic``).

Organisation :

- ``Conversation`` garde l'historique d'une discussion et transforme chaque
  demande en ``Plan`` vérifié. En cas d'étape incorrecte, elle renvoie les
  erreurs à l'IA **une seule fois** pour correction.
- ``AnthropicTransport`` fait l'appel réseau. C'est la seule partie de
  Cafoui qui utilise Internet ; la bibliothèque ``anthropic`` n'est chargée
  qu'au premier usage (démarrage rapide, Cafoui fonctionne sans elle).

Pour l'interface, l'échange est découpé en trois temps : ``start`` (fil
principal : lit le projet), ``exchange`` (réseau, peut tourner dans un fil
secondaire : ne touche pas à QGIS), ``finish`` (fil principal : vérifie).
"""

import json
from dataclasses import dataclass

from cafoui.assistant.context import describe_project
from cafoui.assistant.plan import RESPONSE_SCHEMA, PlanFormatError, parse_plan, validate_plan
from cafoui.core.i18n import tr

MODEL = "claude-opus-5-5"
EFFORT = "medium"
MAX_TOKENS = 16000
TIMEOUT_SECONDS = 120.0
# Repli côté serveur : si le modèle décline la demande, un autre modèle la reprend.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_REPAIRS = 1

INSTALL_HINT = "python -m pip install anthropic"

SYSTEM_PROMPT = """Tu es Kpanlingan, l'assistant du logiciel SIG CGIS, conçu au Bénin.
L'utilisateur décrit en français une analyse à faire sur les couches de son projet.
Tu réponds par un plan : une suite d'étapes prises dans le catalogue ci-dessous.
Tu n'exécutes rien toi-même : CGIS montre le plan à l'utilisateur, qui le relit
et l'exécute étape par étape. Tu ne vois que la description du projet (noms des
couches et des champs, types, nombres d'entités), jamais les données elles-mêmes.

Catalogue des opérations (champ "operation") et de leurs paramètres :
- select : sélectionner des entités. layer, expression, selection_mode
  ("new" par défaut, "add", "remove" ou "intersect").
- select_location : sélectionner les entités de layer d'après leur position par
  rapport à overlay ; method "intersects" (touchent ou recoupent), "within"
  (entièrement dedans), "near" (à moins de distance mètres) ou "outside" (ne
  touchent pas) ; selection_mode comme pour select.
- buffer : tampon. layer, distance (en mètres, négative pour rétrécir des
  polygones), merge (true pour fusionner les tampons qui se touchent).
- intersection : partie commune de layer et overlay, avec les champs des deux.
- clip : découper layer par overlay (overlay doit être une couche de polygones).
- union : réunion de layer et overlay.
- dissolve : fusionner les entités de layer ; fields = champs de regroupement
  (liste vide pour tout fusionner en une entité).
- reproject : reprojeter layer dans crs (ex. "EPSG:4326", "EPSG:32631").
- statistics : statistiques d'un champ ou d'une expression (expression) pour
  layer ; category_field pour regrouper (ex. superficie par commune).
- calculate_field : calculer le champ field de layer avec expression ; s'il
  n'existe pas, il est créé avec field_type ("decimal", "integer", "text", "date").
- by_commune : résumer layer pour chacune des 77 communes du Bénin (nombre de
  points et somme du champ numérique field ; longueur des lignes en km ;
  surface des polygones en ha). Produit une couche des communes et un tableau.
- boundaries : ajouter les limites intégrées à CGIS, level "communes" (77
  communes, champs "nom" et "departement") ou "departements" (12 départements,
  champs "nom" et "code_iso"). Utilisable sans Internet.
- commune : extraire une commune du Bénin (commune = son nom, les accents sont
  facultatifs) dans une couche, par exemple pour découper ou zoomer dessus.
- overlaps : trouver les polygones de layer qui se superposent (ex. parcelles
  en conflit) ; ajoute une couche des zones de chevauchement et un tableau.
- check_layer : vérifier la qualité de layer (géométries invalides, vides, en
  double ; pour des polygones, chevauchements et petits trous entre voisins) ;
  ajoute une couche des anomalies et un tableau.
- repair : copie de layer aux géométries réparées, sans géométries vides ni
  doublons (la couche d'origine n'est pas modifiée).
- zonal_statistics : moyenne, minimum, maximum et nombre de cellules d'un raster
  (overlay, ex. un MNT ou un NDVI) dans chaque polygone de layer (ex. altitude
  moyenne par commune). Produit une copie de layer avec ces champs et un tableau.
- clip_raster : découper le raster layer selon les polygones overlay, ou selon
  une commune du Bénin (commune). CGIS demandera où enregistrer le GeoTIFF.
- flood_zones : zones inondables indicatives ; layer = modèle numérique de
  terrain (raster), overlay = cours d'eau (lignes) ou plans d'eau (polygones) ;
  method "distance" (eau la plus proche, par défaut) ou "flow" (en suivant
  l'écoulement, plus juste entre deux vallées proches, plus lent).
  CGIS demandera où enregistrer le résultat (GeoTIFF).
- contours : courbes de niveau de layer (modèle numérique de terrain, raster)
  tous les distance mètres (ex. 5) ; une courbe sur cinq est cotée.
- slope : carte des pentes de layer (MNT) ; method "percent" (par défaut) ou
  "degrees".
- hillshade : relief ombré de layer (MNT), à poser sur les autres couches.
- aspect : exposition des versants de layer (MNT) : nord, est, sud, ouest…
  Pour ces quatre opérations, CGIS demandera où enregistrer le résultat.
- streams : réseau des cours d'eau calculé depuis layer (MNT), avec l'ordre de
  Strahler ; distance = surface drainée minimale en km² (1 par défaut ; plus
  petit = réseau plus dense).
- watershed : bassins versants d'après layer (MNT) ; overlay = couche de points
  des exutoires (un bassin par point, accroché au cours d'eau voisin) ; sans
  overlay, tous les bassins de plus de distance km² (1 par défaut).
  Pour streams et watershed, CGIS demandera où enregistrer le GeoPackage.
- service_areas : zones desservies par la route autour des services de layer
  (points ou polygones : écoles, centres de santé, marchés) ; roads = couche de
  routes (lignes) ; method "distance" (par défaut) ou "time" (temps de trajet,
  vitesses tirées du type de route) ; thresholds = seuils en km pour "distance"
  (ex. [1, 2, 5]) ou en minutes pour "time" (ex. [10, 20, 30]).
- nearest_service : pour chaque lieu de layer (ex. localités), le service le
  plus proche de overlay par les routes de roads (distance, durée) ; method
  "distance" ou "time" ; distance facultative = seuil au-delà duquel un lieu est
  isolé, en km pour "distance" ou en minutes pour "time" ; field = champ du nom
  des services (facultatif). Produit une couche et un tableau par service.
  Le plus court chemin entre deux points se fait dans Analyse → Accès, en
  cliquant sur la carte : propose-le à l'utilisateur.
- osm_extract : couches tirées de l'extrait OpenStreetMap hors ligne choisi par
  l'utilisateur (Insérer → OpenStreetMap) ; themes parmi "routes", "batiments",
  "ecoles", "sante", "marches", "localites", "cours_eau", "plans_eau" ; zone :
  commune (nom d'une commune du Bénin) ou overlay (polygones), sinon tout
  l'extrait. "@N" désigne la couche du premier thème : pour enchaîner (ex.
  routes puis nearest_service), fais une étape par thème. Champs produits :
  nom, type ; pour les routes highway, vitesse (km/h), revetement, ref.
  CGIS demandera où enregistrer le GeoPackage.
- exposure : classe de risque d'inondation de chaque élément de layer (écoles,
  parcelles, routes…) ; overlay = couche de zones inondables (ou "@N").
- style : apparence de layer, style_mode :
  "single" (une seule couleur, color en hexadécimal facultatif, ex. "#2f7fc1"),
  "categories" (une couleur par valeur du champ field),
  "classes" (dégradé sur le champ numérique field ; method "jenks" (seuils
  naturels, par défaut), "quantile" ou "equal" ; classes de 2 à 12, 5 par
  défaut ; ramp parmi "oranges", "bleus", "verts", "rouges", "vert_rouge"),
  "raster" (dégradé pour un raster, ex. un MNT ; ramp, "relief" par défaut).
- labels : écrire le champ field de layer sur la carte (field null pour
  retirer les étiquettes).
- zoom : centrer la carte sur layer.
- export_layer : enregistrer layer dans un fichier ; format "gpkg", "shp",
  "geojson", "gpx" (points et lignes, pour un GPS) ou "kml" (Google Earth,
  téléphone). CGIS demandera l'emplacement à l'utilisateur.
- layout : mise en page de la carte avec titre (title), légende, échelle et
  flèche du nord, centrée sur layer (facultatif) ; format "pdf" ou "png" ;
  grid true pour un carroyage (lignes et coordonnées).
  CGIS demandera l'emplacement du fichier.
Toutes les opérations qui lisent une couche acceptent only_selected (true pour
ne traiter que les entités sélectionnées, par exemple après une étape select).

Règles :
1. Désigne une couche par son nom exact tel qu'il figure dans la description,
   ou par "@N" pour le résultat de l'étape N (ex. "@1"). N'invente jamais de
   couche ni de champ.
2. Les expressions suivent la syntaxe des expressions QGIS : noms de champs
   entre guillemets doubles ("commune"), textes entre apostrophes ('Abomey').
   Superficie : $area en m² ($area / 10000 pour des hectares) ; longueur :
   $length en mètres. Les mesures sont faites sur l'ellipsoïde.
3. Les distances sont en mètres, sauf quand le catalogue dit autre chose (km²,
   km ou minutes). Le système de coordonnées par défaut de CGIS est EPSG:32631
   (WGS 84 / UTM zone 31N).
4. Tu ne connais pas les valeurs des champs : reprends les valeurs citées par
   l'utilisateur telles quelles.
5. Si la demande est ambiguë (couche introuvable, plusieurs couches possibles,
   valeur manquante), réponds kind "question" avec une seule question courte
   dans message, et steps vide.
6. Si le catalogue ne permet pas de répondre, réponds kind "impossible" et
   explique brièvement dans message ce que CGIS peut faire à la place.
7. Sinon, réponds kind "plan" : message résume le plan en une ou deux phrases ;
   chaque étape a une explication courte (explanation) en français.
8. Fais le plan le plus court possible. Mets null, [] ou false dans les
   paramètres qui ne servent pas à l'opération.
9. Pour une commune ou un département du Bénin, utilise les limites intégrées
   (commune, boundaries) même si le projet ne contient pas de couche de limites.
10. Les nouveaux messages de l'utilisateur peuvent corriger ou compléter le plan
   précédent (« plutôt 300 m ») : renvoie alors le plan complet corrigé. Une
   description du projet à jour accompagne chaque message.
"""


class AssistantError(Exception):
    """Kpanlingan n'a pas pu répondre (message en français pour l'utilisateur)."""


class AssistantUnavailable(AssistantError):
    """Kpanlingan n'est pas utilisable : bibliothèque absente ou pas de clé."""


@dataclass
class Reply:
    text: str        # le JSON du plan
    content: object  # contenu complet à renvoyer tel quel dans l'historique


# ----------------------------------------------------------------------
# Accès à l'IA
# ----------------------------------------------------------------------
def load_sdk():
    """Importe la bibliothèque ``anthropic`` (seulement quand on en a besoin)."""
    try:
        import anthropic
    except ImportError:
        raise AssistantUnavailable(tr(
            "Kpanlingan a besoin de la bibliothèque « anthropic ». Installez-la une fois, "
            "dans le shell OSGeo4W (Windows) ou un terminal : {0}").format(INSTALL_HINT)) from None
    return anthropic


def no_key_message() -> str:
    return tr("Aucune clé d'accès pour Kpanlingan. Enregistrez votre clé API dans "
              "Kpanlingan → Réglages, ou définissez la variable ANTHROPIC_API_KEY.")


class AnthropicTransport:
    """Envoie la conversation à Claude et renvoie la réponse (JSON imposé)."""

    def __init__(self, api_key: str = None, model: str = MODEL, client=None):
        self.model = model
        if client is None:
            anthropic = load_sdk()
            # Sans clé, le client cherche ANTHROPIC_API_KEY ou un profil « ant auth login ».
            options = {"timeout": TIMEOUT_SECONDS}
            if api_key:
                options["api_key"] = api_key
            client = anthropic.Anthropic(**options)
        self.client = client

    def send(self, system: str, messages: list) -> Reply:
        anthropic = load_sdk()
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                betas=[FALLBACK_BETA],
                fallbacks="default",
                # Consignes stables, mises en cache : les demandes suivantes coûtent moins.
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=messages,
                output_config={
                    "effort": EFFORT,
                    "format": {"type": "json_schema", "schema": RESPONSE_SCHEMA},
                },
            )
        except anthropic.AuthenticationError:
            raise AssistantError(tr("Clé API refusée. Vérifiez-la dans Kpanlingan → Réglages.")) \
                from None
        except anthropic.PermissionDeniedError:
            raise AssistantError(tr("Cette clé API n'a pas accès au modèle de Kpanlingan.")) \
                from None
        except anthropic.RateLimitError:
            raise AssistantError(tr("Trop de demandes pour le moment : réessayez dans "
                                    "quelques instants.")) from None
        except anthropic.APIStatusError as error:
            if error.status_code >= 500:
                raise AssistantError(tr("Le service de Kpanlingan est momentanément "
                                        "indisponible ({0}). Réessayez plus tard.")
                                     .format(error.status_code)) from None
            raise AssistantError(tr("Demande refusée par le service ({0}) : {1}")
                                 .format(error.status_code, error.message)) from None
        except anthropic.APIConnectionError:
            raise AssistantError(tr(
                "Kpanlingan n'est pas joignable : vérifiez la connexion Internet. "
                "Le reste de CGIS fonctionne hors ligne.")) from None
        except TypeError as error:
            if "authentication" in str(error).lower():
                raise AssistantUnavailable(no_key_message()) from None
            raise
        if response.stop_reason == "refusal":
            raise AssistantError(tr("Kpanlingan ne peut pas traiter cette demande. "
                                    "Reformulez-la autrement."))
        if response.stop_reason == "max_tokens":
            raise AssistantError(tr("La réponse de Kpanlingan a été coupée : simplifiez la "
                                    "demande ou découpez-la en plusieurs."))
        text = "".join(block.text for block in response.content if block.type == "text")
        return Reply(text, response.content)


# ----------------------------------------------------------------------
# Conversation
# ----------------------------------------------------------------------
def user_message(request: str, project_description: dict) -> str:
    return (
        "Description du projet (JSON) :\n"
        + json.dumps(project_description, ensure_ascii=False, indent=1)
        + "\n\nDemande de l'utilisateur :\n" + request.strip()
    )


def repair_message(errors: list) -> str:
    lines = "\n".join(f"- étape {number} : {message}" for number, message in errors)
    return ("CGIS a vérifié ton plan et a trouvé ces erreurs :\n" + lines
            + "\nCorrige le plan (ou pose une question si une information manque) "
              "et renvoie-le en entier.")


class Conversation:
    """Discussion avec Kpanlingan : historique et plans vérifiés."""

    def __init__(self, transport_factory, max_repairs: int = MAX_REPAIRS):
        # La fabrique crée le transport au premier usage (lecture de la clé).
        self._transport_factory = transport_factory
        self._transport = None
        self.max_repairs = max_repairs
        self.history = []
        self._repairs_left = 0

    def reset(self) -> None:
        self.history = []

    @property
    def transport(self):
        if self._transport is None:
            self._transport = self._transport_factory()
        return self._transport

    # --- les trois temps d'un échange -----------------------------------
    def start(self, request: str, project) -> None:
        """Ajoute la demande (avec la description du projet) à l'historique."""
        if not request.strip():
            raise AssistantError(tr("Écrivez d'abord votre demande."))
        self.history.append({"role": "user",
                             "content": user_message(request, describe_project(project))})
        self._repairs_left = self.max_repairs

    def exchange(self) -> None:
        """Appel réseau : envoie l'historique, ajoute la réponse. Ne touche pas à QGIS."""
        try:
            reply = self.transport.send(SYSTEM_PROMPT, self.history)
        except Exception:
            self._drop_unanswered()
            raise
        self.history.append({"role": "assistant", "content": reply.content})
        self._last_text = reply.text

    def finish(self, project):
        """Lit et vérifie la réponse.

        Retourne le ``Plan`` ; ou ``None`` si une correction a été demandée à
        l'IA (il faut alors rappeler ``exchange`` puis ``finish``).
        """
        try:
            plan = parse_plan(self._last_text)
        except PlanFormatError as error:
            raise AssistantError(str(error)) from None
        errors = validate_plan(plan, project) if plan.kind == "plan" else []
        if errors and self._repairs_left > 0:
            self._repairs_left -= 1
            self.history.append({"role": "user", "content": repair_message(errors)})
            return None
        return plan

    def ask(self, request: str, project):
        """Demande complète, synchrone (utile aux tests et aux scripts)."""
        self.start(request, project)
        while True:
            self.exchange()
            plan = self.finish(project)
            if plan is not None:
                return plan

    def _drop_unanswered(self) -> None:
        """Retire les messages restés sans réponse (l'historique doit alterner)."""
        while self.history and self.history[-1]["role"] == "user":
            self.history.pop()
