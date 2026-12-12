"""Configuration commune des tests.

Une seule ``QgsApplication`` est créée pour toute la session de tests,
en mode « offscreen » (sans écran).
"""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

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
