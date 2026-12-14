"""Micro et haut-parleurs (bibliothèque facultative ``sounddevice``).

Le micro n'est ouvert que pendant un « Appuyer pour parler » : jamais
d'écoute permanente. L'enregistrement s'arrête seul après un court silence
qui suit la parole (``SilenceDetector``), ou au second appui.
"""

import array
import math
import threading

from cafoui.core.i18n import tr

SAMPLE_RATE = 16000        # Vosk et Whisper attendent du 16 kHz mono
BLOCK = 1600               # 0,1 s par bloc


class AudioUnavailable(Exception):
    """Micro, haut-parleur ou bibliothèque absents (message en français)."""


def import_sounddevice():
    try:
        import sounddevice
    except ImportError:
        raise AudioUnavailable(tr(
            "La bibliothèque « sounddevice » n'est pas installée : le micro est inutilisable. "
            "Installe-la avec : python -m pip install sounddevice")) from None
    except OSError:
        raise AudioUnavailable(tr(
            "Le pilote audio PortAudio est introuvable : le micro est inutilisable.")) from None
    return sounddevice


def has_input_device() -> bool:
    sounddevice = import_sounddevice()
    try:
        return any(device.get("max_input_channels", 0) > 0
                   for device in sounddevice.query_devices())
    except Exception:  # noqa: BLE001 - pilote capricieux : on considère qu'il n'y a pas de micro
        return False


def rms(data: bytes) -> float:
    """Niveau sonore d'un bloc PCM 16 bits (0 à 32768)."""
    samples = array.array("h")
    samples.frombytes(data[:len(data) - len(data) % 2])
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


class SilenceDetector:
    """Décide quand arrêter d'écouter.

    - ``max_wait`` s sans parole → arrêt ;
    - après la parole, ``silence`` s de calme → arrêt ;
    - jamais plus de ``max_length`` s.
    """

    def __init__(self, threshold: float = 500.0, silence: float = 1.2, max_wait: float = 6.0,
                 max_length: float = 12.0):
        self.threshold = threshold
        self.silence = silence
        self.max_wait = max_wait
        self.max_length = max_length
        self.elapsed = 0.0
        self.quiet = 0.0
        self.heard_speech = False

    def feed(self, level: float, duration: float) -> bool:
        """Ajoute un bloc ; retourne ``True`` quand il faut s'arrêter."""
        self.elapsed += duration
        if level >= self.threshold:
            self.heard_speech = True
            self.quiet = 0.0
        else:
            self.quiet += duration
        epsilon = 1e-6          # 10 × 0,1 s ne fait pas exactement 1 s en virgule flottante
        if self.elapsed >= self.max_length - epsilon:
            return True
        if not self.heard_speech:
            return self.elapsed >= self.max_wait - epsilon
        return self.quiet >= self.silence - epsilon


class Recorder:
    """Enregistre le micro en 16 kHz mono, 16 bits.

    ``on_done(audio_bytes)`` est appelé (depuis le fil du pilote audio) quand
    le détecteur de silence décide d'arrêter ; ``stop()`` arrête plus tôt.
    """

    def __init__(self, on_done, detector: SilenceDetector = None):
        self.on_done = on_done
        self.detector = detector or SilenceDetector()
        self._chunks = []
        self._stream = None
        self._lock = threading.Lock()
        self._finished = False

    def start(self) -> None:
        sounddevice = import_sounddevice()
        if not has_input_device():
            raise AudioUnavailable(tr("Aucun micro n'est branché ou activé sur ce PC."))
        try:
            self._stream = sounddevice.RawInputStream(
                samplerate=SAMPLE_RATE, blocksize=BLOCK, channels=1, dtype="int16",
                callback=self._callback)
            self._stream.start()
        except Exception as error:  # noqa: BLE001 - erreurs du pilote, très variées
            self._stream = None
            raise AudioUnavailable(tr("Impossible d'ouvrir le micro : {0}").format(error)) \
                from None

    def _callback(self, indata, frames, time_info, status) -> None:
        data = bytes(indata)
        with self._lock:
            if self._finished:
                return
            self._chunks.append(data)
        if self.detector.feed(rms(data), frames / SAMPLE_RATE):
            self.finish()

    def finish(self) -> None:
        """Arrête l'enregistrement et transmet le son (une seule fois)."""
        with self._lock:
            if self._finished:
                return
            self._finished = True
            audio = b"".join(self._chunks)
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.abort()
                stream.close()
            except Exception:  # noqa: BLE001,S110 - le micro est déjà fermé
                pass
        self.on_done(audio if self.detector.heard_speech else b"")

    def stop(self) -> None:
        self.finish()


def play(samples: bytes, sample_rate: int, volume: int = 100) -> None:
    """Joue du son PCM 16 bits mono (bloquant) au volume ``volume`` (0 à 100)."""
    sounddevice = import_sounddevice()
    import numpy
    data = numpy.frombuffer(samples, dtype=numpy.int16).astype(numpy.float32)
    data *= max(0, min(100, volume)) / 100.0 / 32768.0
    sounddevice.play(data, sample_rate)
    sounddevice.wait()


def stop_playback() -> None:
    try:
        import sounddevice
        sounddevice.stop()
    except Exception:  # noqa: BLE001,S110 - rien à arrêter
        pass
