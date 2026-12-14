"""Configuration commune des tests.

Une seule ``QgsApplication`` est créée pour toute la session de tests,
en mode « offscreen » (sans écran).
"""

import os
import tempfile

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Base d'authentification de QGIS propre aux tests (clé API de Kpanlingan) :
# on ne touche jamais à celle de l'utilisateur.
os.environ["QGIS_AUTH_DB_DIR_PATH"] = tempfile.mkdtemp(prefix="cafoui-auth-")

try:  # Choix explicite pour GDAL (évite un avertissement de GDAL 3.8+).
    from osgeo import gdal

    gdal.UseExceptions()
except ImportError:
    pass


@pytest.fixture(scope="session")
def qgis_app():
    """Retourne l'application QGIS initialisée, partagée par tous les tests."""
    from cafoui.app import create_application

    app = create_application([])
    yield app
    # Pas d'exitQgis() ici : l'appeler pendant le nettoyage de pytest peut
    # provoquer un plantage à la sortie de Python avec certaines versions.


@pytest.fixture(autouse=True)
def _no_blocking_project_question(monkeypatch):
    """Par défaut, « Enregistrer les modifications du projet ? » répond « Ne pas enregistrer ».

    Une vraie boîte de dialogue bloquerait les tests (pas d'utilisateur pour cliquer).
    Les tests qui vérifient cette question remplacent la réponse eux-mêmes.
    """
    monkeypatch.setattr("cafoui.ui.main_window.MainWindow.ask_save_project_changes",
                        lambda self: "discard")
