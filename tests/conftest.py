"""Configuration commune des tests.

Une seule ``QgsApplication`` est créée pour toute la session de tests,
en mode « offscreen » (sans écran).
"""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session")
def qgis_app():
    """Retourne l'application QGIS initialisée, partagée par tous les tests."""
    from cafoui.app import create_application

    app = create_application([])
    yield app
    # Pas d'exitQgis() ici : l'appeler pendant le nettoyage de pytest peut
    # provoquer un plantage à la sortie de Python avec certaines versions.
