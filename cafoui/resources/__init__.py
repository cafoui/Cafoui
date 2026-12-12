"""Ressources : icônes originales, styles, données du Bénin."""

import os

RESOURCES_DIR = os.path.dirname(os.path.abspath(__file__))


def resource_path(*parts: str) -> str:
    """Chemin absolu d'une ressource, ex. ``resource_path("icons", "north_arrow.svg")``."""
    return os.path.join(RESOURCES_DIR, *parts)
