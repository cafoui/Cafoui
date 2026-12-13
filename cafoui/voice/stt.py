"""Reconnaissance vocale hors ligne : la voix devient du texte.

- **Vosk** (par défaut) : petit modèle français, rapide, léger (~40 Mo).
- **faster-whisper** (facultatif) : plus précis, plus lourd et plus lent sur un PC modeste.

Aucune donnée ne part sur Internet : tout se fait sur ce PC.
"""

import json

from cafoui.core.i18n import tr
from cafoui.voice import models
from cafoui.voice.audio import SAMPLE_RATE


class RecognizerUnavailable(Exception):
    """Bibliothèque ou modèle de reconnaissance absent (message en français)."""


DOWNLOAD_HINT = "python scripts/download_models.py"


class VoskRecognizer:
    name = "Vosk"

    def __init__(self, model_path=None):
        try:
            import vosk
        except ImportError:
            raise RecognizerUnavailable(tr(
                "La reconnaissance vocale (Vosk) n'est pas installée. Installe-la avec : "
                "python -m pip install vosk")) from None
        path = model_path or models.vosk_model_path()
        if path is None:
            raise RecognizerUnavailable(tr(
                "Le modèle vocal français est absent ({0}). Télécharge-le une fois avec : "
                "{1}").format(models.models_dir() / "vosk", DOWNLOAD_HINT))
        vosk.SetLogLevel(-1)
        self._vosk = vosk
        self._model = vosk.Model(str(path))

    def transcribe(self, audio: bytes) -> str:
        recognizer = self._vosk.KaldiRecognizer(self._model, SAMPLE_RATE)
        recognizer.AcceptWaveform(audio)
        return json.loads(recognizer.FinalResult()).get("text", "").strip()


class WhisperRecognizer:
    name = "Whisper"

    def __init__(self, model_path=None):
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            raise RecognizerUnavailable(tr(
                "faster-whisper n'est pas installé. Installe-le avec : "
                "python -m pip install faster-whisper")) from None
        path = model_path or models.whisper_model_path()
        if path is None:
            raise RecognizerUnavailable(tr(
                "Le modèle Whisper est absent. Télécharge-le avec : {0} --whisper").format(
                    DOWNLOAD_HINT))
        self._model = WhisperModel(str(path), device="cpu", compute_type="int8")

    def transcribe(self, audio: bytes) -> str:
        import numpy
        samples = numpy.frombuffer(audio, dtype=numpy.int16).astype(numpy.float32) / 32768.0
        segments, _info = self._model.transcribe(samples, language="fr", beam_size=1,
                                                 vad_filter=False)
        return " ".join(segment.text.strip() for segment in segments).strip()


def create_recognizer(engine: str = "vosk"):
    """Le moteur demandé ; Vosk en secours si Whisper est indisponible."""
    if engine == "whisper":
        try:
            return WhisperRecognizer()
        except RecognizerUnavailable:
            pass
    return VoskRecognizer()
