"""Tests de l'assistant vocal sans micro ni haut-parleur (tâche B).

On teste ce qui ne dépend pas du matériel : transformation d'une phrase en
ordre, lecture des nombres dits en lettres, rangement des modèles, script de
téléchargement, détection du silence, et messages clairs quand une
bibliothèque manque.
"""

import sys
import zipfile
from pathlib import Path

import pytest
from qgis.core import QgsProject

from cafoui.voice import audio, commands, models, stt, tts
from cafoui.voice.commands import interpret, normalize, parse_distance, parse_number
from tests import data_factory as factory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import download_models  # noqa: E402


@pytest.fixture
def project(qgis_app):
    project = QgsProject()
    project.addMapLayer(factory.memory_points(name="Écoles"))
    project.addMapLayer(factory.memory_parcels())
    project.addMapLayer(factory.memory_points(name="routes principales"))
    yield project
    project.clear()


def steps_of(order):
    return [(step.operation, step.arguments) for step in order.plan.steps]


# ----------------------------------------------------------------------
# Nombres et distances
# ----------------------------------------------------------------------
@pytest.mark.parametrize("words, value", [
    ("cinq cents", 500), ("cent", 100), ("deux cent cinquante", 250), ("mille", 1000),
    ("deux mille cinq cents", 2500), ("vingt et un", 21), ("soixante et onze", 71),
    ("soixante dix neuf", 79), ("quatre vingts", 80), ("quatre vingt dix sept", 97),
    ("trois", 3), ("1500", 1500), ("2.5", 2.5),
])
def test_parse_number(words, value):
    number, end = parse_number(words.split())
    assert number == value
    assert end == len(words.split())


def test_parse_number_stops_at_other_words():
    assert parse_number("cinq cents metres autour".split()) == (500, 2)
    assert parse_number("autour des ecoles".split()) == (None, 0)


@pytest.mark.parametrize("phrase, metres", [
    ("un tampon de 500 m autour des écoles", 500),
    ("un tampon de cinq cents mètres autour des écoles", 500),
    ("tampon de 1,5 km autour", 1500),
    ("tampon de deux kilomètres autour", 2000),
    ("un tampon d'un kilomètre et demi autour", 1500),
    ("un tampon de 1 000 mètres", 1000),
    ("un tampon autour des écoles", None),
])
def test_parse_distance(phrase, metres):
    assert parse_distance(normalize(phrase).split()) == metres


def test_normalize():
    assert normalize("Zoome sur Sèmè-Podji, s'il te plaît !") == "zoome sur seme podji s il te plait"
    assert normalize("1,5 km") == "1.5 km"


# ----------------------------------------------------------------------
# Phrases → ordres (les exemples demandés)
# ----------------------------------------------------------------------
def test_open_communes(project):
    order = interpret("Ouvre la couche des communes", project)
    assert order.kind == commands.PLAN
    assert steps_of(order) == [("boundaries", {"level": "communes"})]
    assert not order.needs_confirmation


def test_open_existing_layer_zooms_on_it(project):
    order = interpret("Affiche les parcelles", project)
    assert steps_of(order) == [("zoom", {"layer": "parcelles"})]


def test_zoom_on_commune(project):
    order = interpret("Zoome sur Cotonou", project)
    assert order.kind == commands.PLAN
    assert steps_of(order) == [("commune", {"commune": "Cotonou"}), ("zoom", {"layer": "@1"})]
    assert not order.plan.errors()
    # Accents et tirets oubliés par la reconnaissance vocale : tolérés.
    order = interpret("va à seme podji", project)
    assert steps_of(order)[0] == ("commune", {"commune": "Sèmè-Podji"})


def test_buffer_around_schools(project):
    for phrase in ("Fais un tampon de 500 mètres autour des écoles",
                   "fais un tampon de cinq cents mètres autour des ecoles",
                   "Kpanlingan, crée une zone tampon de 500 m autour de la couche écoles stp"):
        order = interpret(phrase, project)
        assert order.kind == commands.PLAN, phrase
        assert steps_of(order) == [("buffer", {"layer": "Écoles", "distance": 500.0})]
        assert "500" in order.message


def test_export_map_pdf(project):
    order = interpret("Exporte la carte en PDF", project)
    assert steps_of(order) == [("layout", {"format": "pdf"})]
    assert steps_of(interpret("exporte la carte en image", project)) == [
        ("layout", {"format": "png"})]
    assert steps_of(interpret("imprime la carte", project)) == [("layout", {"format": "pdf"})]


def test_export_layer(project):
    order = interpret("Exporte la couche des parcelles en GeoJSON", project)
    assert steps_of(order) == [("export_layer", {"layer": "parcelles", "format": "geojson"})]


def test_check_and_repair(project):
    assert steps_of(interpret("vérifie la couche des parcelles", project)) == [
        ("check_layer", {"layer": "parcelles"})]
    order = interpret("répare les parcelles", project)
    assert steps_of(order) == [("repair", {"layer": "parcelles"})]
    assert order.needs_confirmation
    assert order.message.endswith("Tu confirmes ?")


def test_remove_layer_needs_confirmation(project):
    order = interpret("Supprime la couche des routes", project)
    assert order.kind == commands.REMOVE_LAYER
    assert order.needs_confirmation
    assert project.mapLayer(order.layer_id).name() == "routes principales"
    assert "Tu confirmes ?" in order.message


@pytest.mark.parametrize("phrase, kind", [
    ("Oui", commands.YES), ("oui vas-y", commands.YES), ("D'accord", commands.YES),
    ("je confirme", commands.YES), ("Non", commands.NO), ("annule", commands.NO),
    ("laisse tomber", commands.NO), ("aide", commands.HELP),
    ("que sais-tu faire ?", commands.HELP),
])
def test_yes_no_help(project, phrase, kind):
    assert interpret(phrase, project).kind == kind


def test_errors_are_explained(project):
    order = interpret("fais un tampon autour des écoles", project)
    assert order.kind == commands.ERROR and "distance" in order.message
    order = interpret("zoome sur Tombouctou", project)
    assert order.kind == commands.ERROR and "tombouctou" in order.message
    order = interpret("fais un tampon de 100 m autour des rivières", project)
    assert order.kind == commands.ERROR and "rivieres" in order.message


def test_ambiguous_layer(project):
    project.addMapLayer(factory.memory_points(name="écoles primaires"))
    project.addMapLayer(factory.memory_points(name="écoles secondaires"))
    order = interpret("supprime la couche école", project)
    assert order.kind == commands.REMOVE_LAYER   # « Écoles » : nom identique au pluriel près
    order = interpret("zoome sur les primaires", project)
    assert steps_of(order) == [("zoom", {"layer": "écoles primaires"})]


def test_unknown_and_empty(project):
    assert interpret("chante-moi une chanson", project).kind == commands.UNKNOWN
    assert interpret("   ", project).kind == commands.UNKNOWN


# ----------------------------------------------------------------------
# Modèles et téléchargement
# ----------------------------------------------------------------------
def test_models_dir(monkeypatch, tmp_path):
    monkeypatch.setenv(models.ENV_VARIABLE, str(tmp_path))
    assert models.models_dir() == tmp_path
    monkeypatch.delenv(models.ENV_VARIABLE)
    # Depuis les sources : models/ à la racine du dépôt (ignoré par Git).
    root = Path(__file__).resolve().parents[1]
    assert models.models_dir() == root / "models"
    assert "models/" in (root / ".gitignore").read_text(encoding="utf-8")


def test_installed_models_detection(tmp_path):
    assert models.vosk_model_path(tmp_path) is None
    assert models.piper_voices(tmp_path) == []
    (tmp_path / "vosk" / "un-autre-modele" / "conf").mkdir(parents=True)
    assert models.vosk_model_path(tmp_path).name == "un-autre-modele"
    piper = tmp_path / "piper"
    piper.mkdir()
    for key in ("fr_FR-tom-medium", "fr_FR-siwis-medium"):
        (piper / f"{key}.onnx").write_bytes(b"x")
        (piper / f"{key}.onnx.json").write_text("{}")
    (piper / "incomplete.onnx").write_bytes(b"x")          # sans son .json : ignorée
    assert [key for key, _ in models.piper_voices(tmp_path)] == [
        "fr_FR-siwis-medium", "fr_FR-tom-medium"]           # voix par défaut en tête


def test_piper_urls():
    info = models.PiperVoiceInfo("fr_FR-siwis-medium", "")
    assert info.url == ("https://huggingface.co/rhasspy/piper-voices/resolve/main/fr/fr_FR/"
                        "siwis/medium/fr_FR-siwis-medium.onnx")


def test_download_script_offline(tmp_path):
    """Le script, avec des adresses locales (file://) : aucun accès Internet."""
    source = tmp_path / "source"
    (source / models.VOSK_MODEL / "am").mkdir(parents=True)
    (source / models.VOSK_MODEL / "am" / "final.mdl").write_bytes(b"modele")
    archive = tmp_path / "vosk.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.write(source / models.VOSK_MODEL / "am" / "final.mdl",
                     f"{models.VOSK_MODEL}/am/final.mdl")
    (source / "fr_FR-tom-medium.onnx").write_bytes(b"onnx")
    (source / "fr_FR-tom-medium.onnx.json").write_text("{}")

    target = tmp_path / "models"
    path = download_models.install_vosk(target, archive.as_uri(), quiet=True)
    assert (path / "am" / "final.mdl").read_bytes() == b"modele"
    assert not list((target / "vosk").glob("*.zip"))        # archive supprimée
    download_models.install_piper_voice(target, "fr_FR-tom-medium", source.as_uri(), quiet=True)
    assert [key for key, _ in models.piper_voices(target)] == ["fr_FR-tom-medium"]
    # Déjà installé : rien n'est retéléchargé.
    assert download_models.install_vosk(target, "file:///nexiste/pas.zip") == path


def test_download_script_refuses_unsafe_zip(tmp_path):
    archive = tmp_path / "piege.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("../dehors.txt", "x")
    with pytest.raises(ValueError):
        download_models.extract_zip(archive, tmp_path / "cible")
    assert not (tmp_path / "dehors.txt").exists()


def test_download_script_reports_failure(tmp_path, capsys, monkeypatch):
    def no_internet(url, target, quiet=False):
        raise OSError("réseau injoignable")
    monkeypatch.setattr(download_models, "download", no_internet)
    code = download_models.main(["--dossier", str(tmp_path)])
    assert code == 1    # pas d'Internet : message clair, pas de trace Python
    assert "Échec" in capsys.readouterr().err


# ----------------------------------------------------------------------
# Micro, reconnaissance, synthèse : absence gérée proprement
# ----------------------------------------------------------------------
def test_silence_detector():
    detector = audio.SilenceDetector(threshold=500, silence=1.0, max_wait=3.0, max_length=8.0)
    assert not any(detector.feed(10, 0.1) for _ in range(29))   # 2,9 s de calme
    assert detector.feed(10, 0.1)                               # 3 s sans parole : arrêt
    detector = audio.SilenceDetector(threshold=500, silence=1.0, max_wait=3.0, max_length=8.0)
    assert not any(detector.feed(2000, 0.1) for _ in range(20))  # on parle
    assert not any(detector.feed(10, 0.1) for _ in range(9))
    assert detector.feed(10, 0.1)                                # 1 s de silence après
    assert detector.heard_speech


def test_rms():
    import array
    assert audio.rms(b"") == 0
    assert audio.rms(array.array("h", [1000, -1000] * 50).tobytes()) == pytest.approx(1000)


def test_speakable():
    text = tts.speakable("✔ « Tampon » : 2,5 km² — CGIS exporte en PDF @1")
    assert "«" not in text and "✔" not in text
    assert "kilomètres carrés" in text
    assert "P.D.F." in text and "résultat 1" in text


def test_missing_libraries_give_clear_messages(monkeypatch):
    for name in ("vosk", "faster_whisper", "piper", "pyttsx3", "sounddevice"):
        monkeypatch.setitem(sys.modules, name, None)   # import impossible
    with pytest.raises(stt.RecognizerUnavailable, match="pip install vosk"):
        stt.create_recognizer("vosk")
    with pytest.raises(stt.RecognizerUnavailable, match="Vosk"):
        stt.create_recognizer("whisper")                 # Whisper absent → Vosk tenté
    with pytest.raises(tts.SpeakerUnavailable, match="par écrit"):
        tts.create_speaker("")
    with pytest.raises(audio.AudioUnavailable, match="sounddevice"):
        audio.Recorder(lambda data: None).start()
    assert tts.system_voices() == []


def test_missing_vosk_model(monkeypatch, tmp_path):
    class FakeVosk:
        @staticmethod
        def SetLogLevel(level):
            pass
    monkeypatch.setitem(sys.modules, "vosk", FakeVosk)
    monkeypatch.setenv(models.ENV_VARIABLE, str(tmp_path))
    with pytest.raises(stt.RecognizerUnavailable, match="download_models"):
        stt.VoskRecognizer()
