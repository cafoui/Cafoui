"""Modèles vocaux : noms, adresses de téléchargement et dossier de rangement.

Ce module n'importe ni Qt ni QGIS : le script ``scripts/download_models.py``
s'en sert sans lancer l'application.

Les modèles sont lourds (40 à 500 Mo) : ils ne vont jamais dans Git.
Dossier utilisé, dans l'ordre :

1. la variable d'environnement ``CGIS_MODELS_DIR`` ;
2. ``models/`` à la racine du projet, si CGIS tourne depuis ses sources
   (ce dossier est dans ``.gitignore``) ;
3. le dossier de données de l'utilisateur (``%LOCALAPPDATA%\\CGIS\\models`` sous
   Windows, ``~/.local/share/CGIS/models`` sous Linux).
"""

import os
import sys
from dataclasses import dataclass
from pathlib import Path

ENV_VARIABLE = "CGIS_MODELS_DIR"

# Reconnaissance vocale hors ligne (Vosk) : petit modèle français, ~40 Mo.
VOSK_MODEL = "vosk-model-small-fr-0.22"
VOSK_URL = f"https://alphacephei.com/vosk/models/{VOSK_MODEL}.zip"

# Synthèse vocale hors ligne (Piper) : voix françaises proposées.
PIPER_BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
DEFAULT_PIPER_VOICE = "fr_FR-siwis-medium"


@dataclass(frozen=True)
class PiperVoiceInfo:
    key: str        # nom du fichier, sans extension
    label: str      # nom affiché (description courte)

    @property
    def url(self) -> str:
        language, name, quality = self.key.split("-")
        family = language.split("_")[0]
        return f"{PIPER_BASE_URL}/{family}/{language}/{name}/{quality}/{self.key}.onnx"


PIPER_VOICES = (
    PiperVoiceInfo("fr_FR-siwis-medium", "Siwis (femme)"),
    PiperVoiceInfo("fr_FR-upmc-medium", "UPMC (femme et homme)"),
    PiperVoiceInfo("fr_FR-tom-medium", "Tom (homme)"),
)

# Reconnaissance plus précise, facultative (faster-whisper).
WHISPER_SIZE = "small"


def _source_root():
    """Racine du dépôt si CGIS tourne depuis ses sources, sinon ``None``."""
    root = Path(__file__).resolve().parents[2]
    return root if (root / "pyproject.toml").is_file() else None


def user_data_dir() -> Path:
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / "CGIS"


def models_dir() -> Path:
    """Dossier des modèles vocaux (il n'est pas forcément créé)."""
    configured = os.environ.get(ENV_VARIABLE, "").strip()
    if configured:
        return Path(configured).expanduser()
    root = _source_root()
    if root is not None:
        return root / "models"
    return user_data_dir() / "models"


def vosk_model_path(directory: Path = None):
    """Dossier du modèle Vosk s'il est installé, sinon ``None``.

    On accepte aussi un autre modèle Vosk français (ex. le grand modèle) rangé
    dans ``vosk/`` : le premier dossier qui contient ``am/`` ou ``conf/``.
    """
    base = (directory or models_dir()) / "vosk"
    preferred = base / VOSK_MODEL
    candidates = [preferred] + (sorted(base.iterdir()) if base.is_dir() else [])
    for path in candidates:
        if path.is_dir() and ((path / "am").is_dir() or (path / "conf").is_dir()):
            return path
    return None


def piper_voices(directory: Path = None) -> list:
    """Voix Piper installées : liste de ``(clé, chemin du .onnx)``, voix par défaut en tête."""
    base = (directory or models_dir()) / "piper"
    if not base.is_dir():
        return []
    found = [(path.name[:-len(".onnx")], path) for path in sorted(base.glob("*.onnx"))
             if Path(f"{path}.json").is_file()]
    found.sort(key=lambda item: item[0] != DEFAULT_PIPER_VOICE)
    return found


def whisper_model_path(directory: Path = None):
    """Dossier du modèle faster-whisper s'il est installé, sinon ``None``."""
    path = (directory or models_dir()) / "whisper" / WHISPER_SIZE
    return path if (path / "model.bin").is_file() else None
