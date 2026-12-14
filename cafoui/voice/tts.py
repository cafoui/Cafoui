"""Synthèse vocale hors ligne : Kpanlingan parle.

- **Piper** (recommandé) : voix française naturelle (ex. ``fr_FR-siwis-medium``) ;
- **pyttsx3** (secours) : voix du système (SAPI5 sous Windows, eSpeak sous Linux).

Les deux fonctionnent sans Internet.
"""

import re

from cafoui.core.i18n import tr
from cafoui.voice import audio, models


class SpeakerUnavailable(Exception):
    """Aucune voix utilisable (message en français)."""


_REPLACEMENTS = [
    (r"\bkm²", " kilomètres carrés"), (r"\bm²", " mètres carrés"), (r"\bha\b", " hectares"),
    (r"(\d)\s?km\b", r"\1 kilomètres"), (r"(\d)\s?m\b", r"\1 mètres"),
    (r"\bCGIS\b", "C.G.I.S."), (r"\bPDF\b", "P.D.F."), (r"\bPNG\b", "P.N.G."),
    (r"@(\d+)", r"résultat \1"),
]


def speakable(text: str) -> str:
    """Texte à dire : sans symboles ni guillemets, unités en toutes lettres."""
    text = str(text or "")
    text = re.sub(r"[«»“”\"✖✔⚠❓🎤•…]", " ", text).replace("→", ", ")
    for pattern, replacement in _REPLACEMENTS:
        text = re.sub(pattern, replacement, text)
    return " ".join(text.split())


class PiperSpeaker:
    name = "Piper"

    def __init__(self, model_path):
        try:
            from piper import PiperVoice
        except ImportError:
            raise SpeakerUnavailable(tr("Piper n'est pas installé.")) from None
        self._voice = PiperVoice.load(str(model_path))

    def say(self, text: str, volume: int = 100, rate: int = 100) -> None:
        length_scale = 100.0 / max(50, min(200, rate))
        try:
            from piper import SynthesisConfig          # piper-tts ≥ 1.3
            config = SynthesisConfig(length_scale=length_scale)
            chunks = list(self._voice.synthesize(text, syn_config=config))
            data = b"".join(chunk.audio_int16_bytes for chunk in chunks)
            sample_rate = chunks[0].sample_rate if chunks else self._voice.config.sample_rate
        except ImportError:                             # piper-tts 1.2
            data = b"".join(self._voice.synthesize_stream_raw(text, length_scale=length_scale))
            sample_rate = self._voice.config.sample_rate
        if data:
            audio.play(data, sample_rate, volume)

    def stop(self) -> None:
        audio.stop_playback()


class SystemSpeaker:
    """Voix du système via pyttsx3 (à créer et utiliser dans le même fil)."""

    name = "pyttsx3"

    def __init__(self, voice_id: str = ""):
        try:
            import pyttsx3
            self._engine = pyttsx3.init()
        except ImportError:
            raise SpeakerUnavailable(tr("pyttsx3 n'est pas installé.")) from None
        except Exception as error:  # noqa: BLE001 - pilote de voix absent (eSpeak, SAPI5…)
            raise SpeakerUnavailable(tr("Voix du système indisponible : {0}").format(error)) \
                from None
        self._base_rate = self._engine.getProperty("rate") or 180
        voice_id = voice_id or french_system_voice(self._engine)
        if voice_id:
            self._engine.setProperty("voice", voice_id)

    def say(self, text: str, volume: int = 100, rate: int = 100) -> None:
        self._engine.setProperty("rate", int(self._base_rate * rate / 100))
        self._engine.setProperty("volume", max(0, min(100, volume)) / 100)
        self._engine.say(text)
        self._engine.runAndWait()

    def stop(self) -> None:
        try:
            self._engine.stop()
        except Exception:  # noqa: BLE001,S110 - rien à arrêter
            pass


def system_voices() -> list:
    """Voix du système : liste de ``(identifiant, nom)`` ; vide si pyttsx3 est absent."""
    try:
        import pyttsx3
        engine = pyttsx3.init()
        return [(voice.id, voice.name) for voice in engine.getProperty("voices")]
    except Exception:  # noqa: BLE001 - pyttsx3 absent ou sans pilote
        return []


def french_system_voice(engine) -> str:
    """Identifiant d'une voix française du système, ou ``""``."""
    try:
        voices = engine.getProperty("voices")
    except Exception:  # noqa: BLE001
        return ""
    for voice in voices:
        text = " ".join([str(voice.id), str(voice.name)] +
                        [str(lang) for lang in (getattr(voice, "languages", None) or [])]).lower()
        if "fr" in re.findall(r"[a-z]+", text) or "french" in text or "français" in text:
            return voice.id
    return ""


def available_voices() -> list:
    """Voix proposées dans les préférences : ``(code, nom affiché)``."""
    voices = [(f"piper:{key}", tr("Piper — {0}").format(_piper_label(key)))
              for key, _path in models.piper_voices()]
    voices += [(f"system:{voice_id}", tr("Système — {0}").format(name))
               for voice_id, name in system_voices()]
    return voices


def _piper_label(key: str) -> str:
    for info in models.PIPER_VOICES:
        if info.key == key:
            return info.label
    return key


def create_speaker(voice: str = ""):
    """La voix choisie (``piper:…`` / ``system:…``), ou la meilleure disponible.

    Ordre : Piper (voix choisie, puis la première installée), puis pyttsx3.
    """
    errors = []
    installed = dict(models.piper_voices())
    if voice.startswith("piper:") and voice[6:] in installed:
        candidates = [installed[voice[6:]]]
    elif voice.startswith("system:"):
        candidates = []
    else:
        candidates = list(installed.values())[:1]
    for path in candidates:
        try:
            return PiperSpeaker(path)
        except SpeakerUnavailable as error:
            errors.append(str(error))
        except Exception as error:  # noqa: BLE001 - modèle abîmé, onnxruntime absent…
            errors.append(tr("Voix Piper illisible : {0}").format(error))
    try:
        return SystemSpeaker(voice[7:] if voice.startswith("system:") else "")
    except SpeakerUnavailable as error:
        errors.append(str(error))
    raise SpeakerUnavailable(tr(
        "Aucune voix n'est disponible : Kpanlingan répondra seulement par écrit. Pour "
        "l'entendre, installe Piper (python -m pip install piper-tts) puis télécharge une "
        "voix française avec : python scripts/download_models.py") +
        (" (" + " ; ".join(errors) + ")" if errors else ""))
