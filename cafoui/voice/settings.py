"""Préférences de la voix et de l'accueil, enregistrées dans les réglages (QSettings).

Sous Windows, ces réglages vont dans le registre ; sous Linux, dans un fichier
``~/.config/Cafoui/…``. La clé des réglages reste « Cafoui » pour ne rien perdre.
"""

from dataclasses import dataclass

from qgis.core import QgsSettings

PREFIX = "cafoui/voice/"

STT_ENGINES = ("vosk", "whisper")
MIN_RATE, MAX_RATE = 50, 200          # vitesse de parole, en % de la normale


def _bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).lower() in ("true", "1", "yes", "oui")


def _int(value, default: int, low: int, high: int) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


@dataclass
class VoiceSettings:
    speech_enabled: bool = True      # Kpanlingan parle à voix haute
    greeting_enabled: bool = True    # message de bienvenue au démarrage
    spoken_greeting: bool = True     # … dit aussi à voix haute
    volume: int = 80                 # 0 à 100
    rate: int = 100                  # 50 à 200 %
    voice: str = ""                  # "piper:<clé>", "system:<id>" ou "" (automatique)
    stt_engine: str = "vosk"         # "vosk" ou "whisper"
    first_name: str = ""
    first_name_asked: bool = False   # le prénom n'est demandé qu'une fois

    @classmethod
    def load(cls) -> "VoiceSettings":
        s = QgsSettings()
        default = cls()
        engine = str(s.value(PREFIX + "stt_engine", default.stt_engine) or "vosk")
        return cls(
            speech_enabled=_bool(s.value(PREFIX + "speech_enabled"), default.speech_enabled),
            greeting_enabled=_bool(s.value(PREFIX + "greeting_enabled"),
                                   default.greeting_enabled),
            spoken_greeting=_bool(s.value(PREFIX + "spoken_greeting"), default.spoken_greeting),
            volume=_int(s.value(PREFIX + "volume"), default.volume, 0, 100),
            rate=_int(s.value(PREFIX + "rate"), default.rate, MIN_RATE, MAX_RATE),
            voice=str(s.value(PREFIX + "voice", "") or ""),
            stt_engine=engine if engine in STT_ENGINES else "vosk",
            first_name=str(s.value(PREFIX + "first_name", "") or "").strip(),
            first_name_asked=_bool(s.value(PREFIX + "first_name_asked"), False),
        )

    def save(self) -> None:
        s = QgsSettings()
        for name, value in self.__dict__.items():
            s.setValue(PREFIX + name, value)
