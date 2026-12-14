"""Interpréteur local : une phrase française → un ordre CGIS, sans Internet.

La voix est d'abord transcrite en texte ; ce texte passe ici. Si la phrase
correspond à un ordre connu (« Zoome sur Cotonou », « Fais un tampon de 500
mètres autour des écoles »…), on fabrique un **plan** Kpanlingan ordinaire
(mêmes opérations, mêmes vérifications, même exécution que l'assistant écrit).
Sinon, l'ordre est ``unknown`` et l'interface peut confier la phrase à
Kpanlingan en ligne, s'il est configuré.

Les phrases transcrites par Vosk écrivent les nombres en lettres
(« cinq cents mètres ») : ``parse_number`` les comprend.
"""

import re
import unicodedata
from dataclasses import dataclass

from cafoui.assistant.plan import Plan, Step, describe_step, validate_plan
from cafoui.core.benin import BoundariesError, resolve_commune
from cafoui.core.i18n import tr

# Opérations qui modifient ou suppriment des données : « Tu confirmes ? » d'abord.
CONFIRM_OPERATIONS = ("calculate_field", "repair")

PLAN, REMOVE_LAYER, YES, NO, HELP, UNKNOWN, ERROR = (
    "plan", "remove_layer", "yes", "no", "help", "unknown", "error")


@dataclass
class VoiceOrder:
    kind: str
    message: str = ""               # à dire et à écrire
    plan: Plan = None
    layer_id: str = ""              # pour « supprime la couche … »
    needs_confirmation: bool = False


# ----------------------------------------------------------------------
# Mise en forme du texte
# ----------------------------------------------------------------------
def normalize(text: str) -> str:
    """Minuscules, sans accents ni ponctuation ; « 1,5 » reste un nombre (« 1.5 »)."""
    text = unicodedata.normalize("NFD", str(text or ""))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn").lower()
    text = re.sub(r"(\d)[.,](\d)", r"\1.\2", text)
    text = re.sub(r"(\d)\s(\d{3})\b", r"\1\2", text)          # « 1 000 » → « 1000 »
    text = re.sub(r"[^\w.]+", " ", text)
    text = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", text)
    return " ".join(text.replace("_", " ").split())


_UNITS = {
    "zero": 0, "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6,
    "sept": 7, "huit": 8, "neuf": 9, "dix": 10, "onze": 11, "douze": 12, "treize": 13,
    "quatorze": 14, "quinze": 15, "seize": 16,
}
_TENS = {"vingt": 20, "vingts": 20, "trente": 30, "quarante": 40, "cinquante": 50,
         "soixante": 60}
_NUMBER_WORDS = set(_UNITS) | set(_TENS) | {"cent", "cents", "mille", "et"}


def _is_number_token(token: str) -> bool:
    return bool(re.fullmatch(r"\d+(\.\d+)?", token)) or token in _NUMBER_WORDS


def parse_number(tokens: list, start: int = 0):
    """Lit un nombre (chiffres ou lettres) à partir de ``tokens[start]``.

    Retourne ``(valeur, indice suivant)``, ou ``(None, start)`` s'il n'y a pas
    de nombre. « quatre vingt dix sept » → 97 ; « deux mille cinq cents » → 2500.
    """
    if start < len(tokens) and re.fullmatch(r"\d+(\.\d+)?", tokens[start]):
        return float(tokens[start]), start + 1
    total = current = 0
    index = start
    seen = False
    while index < len(tokens):
        word = tokens[index]
        if word == "et":
            # « vingt et un » : « et » seulement entre deux mots-nombres.
            if not seen or index + 1 >= len(tokens) or tokens[index + 1] not in _UNITS:
                break
        elif word in _UNITS:
            current += _UNITS[word]
        elif word in _TENS:
            value = _TENS[word]
            if value == 20 and current % 100 == 4:
                current += 76                     # « quatre vingt » = 80
            else:
                current += value
        elif word in ("cent", "cents"):
            current = (current or 1) * 100
        elif word == "mille":
            total += (current or 1) * 1000
            current = 0
        else:
            break
        seen = True
        index += 1
    if not seen:
        return None, start
    return float(total + current), index


_METRES = {"m", "metre", "metres", "meter", "meters"}
_KILOMETRES = {"km", "kilometre", "kilometres", "kilometer", "kilometers"}


def parse_distance(tokens: list):
    """Première distance de la phrase, en mètres (« 2 km » → 2000), ou ``None``."""
    for start in range(len(tokens)):
        if not _is_number_token(tokens[start]) or tokens[start] == "et":
            continue
        value, index = parse_number(tokens, start)
        if value is None:
            continue
        factor = 1.0
        if index < len(tokens) and tokens[index] in _KILOMETRES:
            factor, index = 1000.0, index + 1
        elif index < len(tokens) and tokens[index] in _METRES:
            index += 1
        elif index < len(tokens) and tokens[index] not in ("de", "d", "autour"):
            continue                              # « un tampon » : pas une distance
        if tokens[index:index + 2] == ["et", "demi"]:
            value += 0.5
        return value * factor
    return None


# ----------------------------------------------------------------------
# Mots de la phrase
# ----------------------------------------------------------------------
_POLITE_PREFIXES = [p.split() for p in (
    "kpanlingan", "s il te plait", "s il vous plait", "stp", "svp", "est ce que tu peux",
    "est ce que tu pourrais", "peux tu", "pourrais tu", "tu peux", "tu pourrais",
    "je veux que tu", "je voudrais que tu", "j aimerais que tu", "veuillez", "merci de",
    "il faut", "dis", "alors", "bon", "eh", "hey", "bonjour", "bonsoir")]
_POLITE_SUFFIXES = [p.split() for p in (
    "s il te plait", "s il vous plait", "stp", "svp", "merci", "maintenant")]
_DETERMINERS = {"la", "le", "les", "l", "des", "de", "du", "d", "a", "au", "aux", "sur",
                "en", "vers", "un", "une", "mon", "ma", "mes", "notre", "nos", "ce", "cette",
                "ces", "couche", "couches", "fichier", "donnees", "limites", "limite"}

_YES = {"oui", "ouais", "ok", "okay", "d accord", "confirme", "je confirme", "vas y",
        "allez y", "c est bon", "bien sur", "exactement", "absolument", "valide",
        "je valide", "oui oui", "oui vas y", "oui je confirme", "affirmatif", "go"}
_NO = {"non", "annule", "annuler", "pas question", "arrete", "stop", "laisse tomber",
       "non merci", "non non", "surtout pas", "ne fais rien", "negatif"}
_HELP = {"aide", "a l aide", "que sais tu faire", "qu est ce que tu sais faire",
         "quelles commandes", "qu est ce que je peux dire", "que puis je dire"}


def _strip_polite(tokens: list) -> list:
    changed = True
    while changed and tokens:
        changed = False
        for prefix in _POLITE_PREFIXES:
            if tokens[:len(prefix)] == prefix:
                tokens = tokens[len(prefix):]
                changed = True
        for suffix in _POLITE_SUFFIXES:
            if len(tokens) > len(suffix) and tokens[-len(suffix):] == suffix:
                tokens = tokens[:-len(suffix)]
                changed = True
    return tokens


def _strip_determiners(tokens: list) -> list:
    while tokens and tokens[0] in _DETERMINERS:
        tokens = tokens[1:]
    return tokens


def _singular(word: str) -> str:
    if len(word) > 3 and word[-1] in "sx":
        return word[:-1]
    return word


def _key(text: str) -> list:
    return [_singular(word) for word in normalize(text).split()]


def match_layers(project, words: list) -> list:
    """Couches du projet désignées par ``words`` (sans accents, pluriels tolérés).

    On garde le meilleur niveau de ressemblance : nom identique, puis identique
    au pluriel près, puis tous les mots présents dans le nom.
    """
    if not words:
        return []
    target = " ".join(words)
    target_key = [_singular(w) for w in words]
    layers = list(project.mapLayers().values())
    exact = [layer for layer in layers if normalize(layer.name()) == target]
    if exact:
        return exact
    similar = [layer for layer in layers if _key(layer.name()) == target_key]
    if similar:
        return similar
    return [layer for layer in layers if all(w in _key(layer.name()) for w in target_key)]


def _phrase(tokens: list) -> str:
    return " ".join(tokens)


# ----------------------------------------------------------------------
# Ordres
# ----------------------------------------------------------------------
_BUFFER_WORDS = {"tampon", "tampons", "buffer"}
_EXPORT_VERBS = {"exporte", "exporter", "exportes", "enregistre", "enregistrer", "imprime",
                 "imprimer", "sauvegarde", "sauvegarder", "sors", "sortir", "genere", "generer"}
_ZOOM_VERBS = {"zoome", "zoom", "zoomer", "zoomes", "centre", "centrer", "recentre", "va",
               "aller", "allons", "deplace", "deplacer", "localise", "localiser", "trouve",
               "trouver", "situe"}
_OPEN_VERBS = {"ouvre", "ouvrir", "affiche", "afficher", "montre", "montrer", "ajoute",
               "ajouter", "charge", "charger", "mets", "mettre", "importe", "importer"}
_CHECK_VERBS = {"verifie", "verifier", "controle", "controler", "teste", "tester"}
_REPAIR_VERBS = {"repare", "reparer", "corrige", "corriger"}
_REMOVE_VERBS = {"supprime", "supprimer", "retire", "retirer", "enleve", "enlever", "efface",
                 "effacer", "ferme", "fermer"}

_LAYER_FORMATS = {"geojson": "geojson", "json": "geojson", "shapefile": "shp", "shp": "shp",
                  "geopackage": "gpkg", "gpkg": "gpkg", "kml": "kml", "gpx": "gpx"}
_BOUNDARY_LEVELS = {"commune": "communes", "departement": "departements"}


def help_message() -> str:
    return tr("Tu peux dire par exemple : « Ouvre la couche des communes », « Zoome sur "
              "Cotonou », « Fais un tampon de 500 mètres autour des écoles », « Exporte la "
              "carte en PDF », « Vérifie la couche des parcelles » ou « Supprime la couche "
              "des routes ».")


def _plan_order(project, steps: list) -> VoiceOrder:
    """Fabrique et vérifie le plan ; le message décrit ce qui va être fait."""
    plan = Plan("plan", "", [Step(number, operation, arguments)
                             for number, (operation, arguments) in enumerate(steps, start=1)])
    errors = validate_plan(plan, project)
    if errors:
        return VoiceOrder(ERROR, errors[0][1], plan=plan)
    lines = [describe_step(step) for step in plan.steps]
    plan.message = tr("Ordre compris : {0}.").format(" ; puis ".join(lines))
    confirm = any(step.operation in CONFIRM_OPERATIONS for step in plan.steps)
    message = plan.message
    if confirm:
        message += " " + tr("Tu confirmes ?")
    return VoiceOrder(PLAN, message, plan=plan, needs_confirmation=confirm)


def _one_layer(project, words: list):
    """``(couche, None)`` ou ``(None, message d'erreur)``."""
    if not words:
        return None, tr("Je n'ai pas compris de quelle couche il s'agit.")
    layers = match_layers(project, words)
    if not layers:
        return None, tr("Je ne trouve pas de couche « {0} » dans la carte.").format(
            _phrase(words))
    if len(layers) > 1:
        names = ", ".join(f"« {layer.name()} »" for layer in layers[:4])
        return None, tr("Plusieurs couches correspondent à « {0} » : {1}. Dis le nom "
                        "exact.").format(_phrase(words), names)
    return layers[0], None


def _commune_name(words: list):
    """Nom officiel de la commune désignée, ou ``None``."""
    if not words:
        return None
    try:
        return resolve_commune(_phrase(words)).name
    except BoundariesError:
        return None


def _after(tokens: list, markers: set) -> list:
    for index, token in enumerate(tokens):
        if token in markers:
            return tokens[index + 1:]
    return []


def _buffer(project, tokens: list) -> VoiceOrder:
    distance = parse_distance(tokens)
    if distance is None:
        return VoiceOrder(ERROR, tr("Quelle distance pour le tampon ? Dis par exemple « un "
                                    "tampon de 500 mètres autour des écoles »."))
    target = _strip_determiners(_after(tokens, {"autour"}))
    if not target:
        return VoiceOrder(ERROR, tr("Autour de quelle couche faut-il faire le tampon ?"))
    layer, error = _one_layer(project, target)
    if error:
        return VoiceOrder(ERROR, error)
    return _plan_order(project, [("buffer", {"layer": layer.name(), "distance": distance})])


def _export(project, tokens: list) -> VoiceOrder:
    rest = tokens[1:]
    if "carte" in rest or tokens[0].startswith("imprim") or not rest:
        layout_format = "png" if ({"png", "image", "photo"} & set(rest)) else "pdf"
        return _plan_order(project, [("layout", {"format": layout_format})])
    layer_format = "gpkg"
    words = rest
    if "en" in rest:
        index = len(rest) - 1 - rest[::-1].index("en")
        layer_format = _LAYER_FORMATS.get("".join(rest[index + 1:index + 2]), layer_format)
        words = rest[:index]
    layer, error = _one_layer(project, _strip_determiners(words))
    if error:
        return VoiceOrder(ERROR, error)
    return _plan_order(project, [("export_layer", {"layer": layer.name(),
                                                   "format": layer_format})])


def _zoom(project, tokens: list) -> VoiceOrder:
    rest = tokens[1:]
    target = _after(rest, {"sur", "a", "vers", "au"}) or rest
    target = _strip_determiners([t for t in target if t not in ("carte", "commune", "ville")]
                                if len(target) > 1 else target)
    if not target:
        return VoiceOrder(ERROR, tr("Sur quoi faut-il zoomer ?"))
    layers = match_layers(project, target)
    if len(layers) == 1:
        return _plan_order(project, [("zoom", {"layer": layers[0].name()})])
    commune = _commune_name(target)
    if commune:
        return _plan_order(project, [("commune", {"commune": commune}),
                                     ("zoom", {"layer": "@1"})])
    if layers:
        return VoiceOrder(ERROR, _one_layer(project, target)[1])
    return VoiceOrder(ERROR, tr("Je ne trouve ni couche ni commune « {0} ».").format(
        _phrase(target)))


def _open(project, tokens: list) -> VoiceOrder:
    target = _strip_determiners(tokens[1:])
    if not target:
        return VoiceOrder(ERROR, tr("Quelle couche faut-il ouvrir ?"))
    layers = match_layers(project, target)
    if len(layers) == 1:
        return _plan_order(project, [("zoom", {"layer": layers[0].name()})])
    key = [_singular(word) for word in target]
    if len(key) == 1 and key[0] in _BOUNDARY_LEVELS:
        return _plan_order(project, [("boundaries", {"level": _BOUNDARY_LEVELS[key[0]]})])
    commune = _commune_name([t for t in target if t != "commune"])
    if commune:
        return _plan_order(project, [("commune", {"commune": commune}),
                                     ("zoom", {"layer": "@1"})])
    if layers:
        return VoiceOrder(ERROR, _one_layer(project, target)[1])
    return VoiceOrder(ERROR, tr("Je ne trouve pas de couche « {0} ». Pour ouvrir un fichier, "
                                "utilise l'onglet Insérer.").format(_phrase(target)))


def _layer_operation(project, tokens: list, operation: str) -> VoiceOrder:
    layer, error = _one_layer(project, _strip_determiners(tokens[1:]))
    if error:
        return VoiceOrder(ERROR, error)
    return _plan_order(project, [(operation, {"layer": layer.name()})])


def _remove(project, tokens: list) -> VoiceOrder:
    layer, error = _one_layer(project, _strip_determiners(tokens[1:]))
    if error:
        return VoiceOrder(ERROR, error)
    message = tr("Je vais retirer la couche « {0} » de la carte (le fichier n'est pas "
                 "effacé). Tu confirmes ?").format(layer.name())
    return VoiceOrder(REMOVE_LAYER, message, layer_id=layer.id(), needs_confirmation=True)


def interpret(text: str, project) -> VoiceOrder:
    """Transforme une phrase (dite ou écrite) en ordre CGIS."""
    phrase = normalize(text)
    if not phrase:
        return VoiceOrder(UNKNOWN, tr("Je n'ai rien entendu."))
    if phrase in _YES or phrase.startswith("oui "):
        return VoiceOrder(YES)
    if phrase in _NO or phrase.startswith("non "):
        return VoiceOrder(NO)
    if phrase in _HELP:
        return VoiceOrder(HELP, help_message())
    tokens = _strip_polite(phrase.split())
    # « Fais / crée / trace un tampon… » : le mot « tampon » suffit, où qu'il soit.
    if _BUFFER_WORDS & set(tokens):
        return _buffer(project, tokens)
    if not tokens:
        return VoiceOrder(UNKNOWN, tr("Je n'ai pas compris."))
    verb = tokens[0]
    if verb in _EXPORT_VERBS:
        return _export(project, tokens)
    if verb in _ZOOM_VERBS:
        return _zoom(project, tokens)
    if verb in _OPEN_VERBS:
        return _open(project, tokens)
    if verb in _CHECK_VERBS:
        return _layer_operation(project, tokens, "check_layer")
    if verb in _REPAIR_VERBS:
        return _layer_operation(project, tokens, "repair")
    if verb in _REMOVE_VERBS:
        return _remove(project, tokens)
    return VoiceOrder(UNKNOWN, tr("Je n'ai pas compris « {0} ».").format(text.strip()))
