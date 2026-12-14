"""Télécharge les modèles vocaux de CGIS (une seule fois, avec Internet).

Après ce téléchargement, la voix de Kpanlingan fonctionne **sans Internet**.
Les modèles sont lourds : ils ne sont jamais mis dans Git (voir ``.gitignore``).

Usage :
    python scripts/download_models.py              # reconnaissance Vosk + voix Siwis
    python scripts/download_models.py --voix fr_FR-tom-medium
    python scripts/download_models.py --whisper    # reconnaissance plus précise (facultatif)
    python scripts/download_models.py --tout       # tout, y compris les autres voix
    python scripts/download_models.py --liste      # ce qui est déjà installé

Dossier : ``models/`` à la racine du projet (ou la variable ``CGIS_MODELS_DIR``,
ou l'option ``--dossier``).

Bibliothèques Python à installer aussi (dans le Python de QGIS, sous Windows
« OSGeo4W Shell ») : ``python -m pip install vosk sounddevice piper-tts pyttsx3``.
"""

import argparse
import os
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cafoui.voice import models  # noqa: E402


def download(url: str, target: Path, quiet: bool = False) -> Path:
    """Télécharge ``url`` dans ``target`` (fichier temporaire, puis renommage)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=target.parent, suffix=".part")
    os.close(handle)
    try:
        with urllib.request.urlopen(url, timeout=60) as response, open(temporary, "wb") as out:
            size = int(response.headers.get("Content-Length") or 0)
            done = 0
            while True:
                block = response.read(1 << 16)
                if not block:
                    break
                out.write(block)
                done += len(block)
                if not quiet and size:
                    print(f"\r  {done * 100 // size:3d} % de {size / 1e6:.0f} Mo", end="",
                          flush=True)
        if not quiet and size:
            print()
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
    return target


def extract_zip(archive: Path, directory: Path) -> None:
    """Décompresse en refusant les chemins qui sortiraient du dossier."""
    root = directory.resolve()
    with zipfile.ZipFile(archive) as zipped:
        for member in zipped.namelist():
            destination = (directory / member).resolve()
            if root != destination and root not in destination.parents:
                raise ValueError(f"Chemin suspect dans l'archive : {member}")
        zipped.extractall(directory)


def install_vosk(directory: Path, url: str = models.VOSK_URL, quiet: bool = False) -> Path:
    existing = models.vosk_model_path(directory)
    if existing is not None:
        print(f"Vosk : déjà installé ({existing})")
        return existing
    print("Vosk : téléchargement du modèle français (~40 Mo)…")
    base = directory / "vosk"
    archive = download(url, base / f"{models.VOSK_MODEL}.zip", quiet)
    try:
        extract_zip(archive, base)
    finally:
        archive.unlink()
    path = models.vosk_model_path(directory)
    if path is None:
        raise RuntimeError("L'archive Vosk ne contient pas de modèle reconnu.")
    print(f"Vosk : installé dans {path}")
    return path


def install_piper_voice(directory: Path, key: str, base_url: str = None,
                        quiet: bool = False) -> Path:
    target = directory / "piper" / f"{key}.onnx"
    if target.is_file() and Path(f"{target}.json").is_file():
        print(f"Voix {key} : déjà installée")
        return target
    info = models.PiperVoiceInfo(key, key)
    url = info.url if base_url is None else f"{base_url}/{key}.onnx"
    print(f"Voix {key} : téléchargement (~60 Mo)…")
    download(f"{url}.json", Path(f"{target}.json"), quiet)
    download(url, target, quiet)
    print(f"Voix {key} : installée")
    return target


def install_whisper(directory: Path) -> Path:
    try:
        from faster_whisper import download_model
    except ImportError:
        raise RuntimeError("Installe d'abord faster-whisper : "
                           "python -m pip install faster-whisper") from None
    target = directory / "whisper" / models.WHISPER_SIZE
    if models.whisper_model_path(directory) is not None:
        print(f"Whisper : déjà installé ({target})")
        return target
    print(f"Whisper : téléchargement du modèle « {models.WHISPER_SIZE} » (~500 Mo)…")
    download_model(models.WHISPER_SIZE, output_dir=str(target))
    print(f"Whisper : installé dans {target}")
    return target


def show_installed(directory: Path) -> None:
    print(f"Dossier des modèles : {directory}")
    print(f"  Vosk    : {models.vosk_model_path(directory) or 'absent'}")
    voices = models.piper_voices(directory)
    print(f"  Piper   : {', '.join(key for key, _ in voices) or 'aucune voix'}")
    print(f"  Whisper : {models.whisper_model_path(directory) or 'absent (facultatif)'}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Télécharge les modèles vocaux de CGIS.")
    parser.add_argument("--dossier", type=Path, default=None,
                        help="dossier des modèles (par défaut : models/ du projet)")
    parser.add_argument("--voix", action="append", default=[],
                        help="voix Piper à télécharger (ex. fr_FR-tom-medium)")
    parser.add_argument("--whisper", action="store_true",
                        help="télécharger aussi le modèle faster-whisper (facultatif)")
    parser.add_argument("--tout", action="store_true", help="tous les modèles et toutes les voix")
    parser.add_argument("--sans-vosk", action="store_true", help="ne pas télécharger Vosk")
    parser.add_argument("--liste", action="store_true", help="afficher ce qui est installé")
    options = parser.parse_args(argv)

    directory = options.dossier or models.models_dir()
    if options.liste:
        show_installed(directory)
        return 0
    voices = options.voix or [models.DEFAULT_PIPER_VOICE]
    if options.tout:
        voices = [info.key for info in models.PIPER_VOICES]
    try:
        if not options.sans_vosk:
            install_vosk(directory)
        for key in voices:
            install_piper_voice(directory, key)
        if options.whisper or options.tout:
            install_whisper(directory)
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as error:
        print(f"Échec : {error}", file=sys.stderr)
        print("Vérifie la connexion Internet, puis relance le script.", file=sys.stderr)
        return 1
    show_installed(directory)
    print("Terminé : la voix fonctionne maintenant sans Internet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
