"""Tests des icônes originales : chaque icône utilisée existe, se lit et se dessine."""

import ast
import glob
import os
import xml.etree.ElementTree as ElementTree

import pytest

from cafoui.core.geoprocessing import tools
from cafoui.ui.icons import ICONS_DIR, app_icon, icon, icon_path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def used_icon_names() -> set:
    """Noms d'icônes cités dans le code : icon("x"), _make_action(..., "x", ...), etc."""
    names = set()
    for path in glob.glob(os.path.join(ROOT, "cafoui", "ui", "*.py")):
        tree = ast.parse(open(path, encoding="utf-8").read())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func.attr if isinstance(node.func, ast.Attribute) else \
                getattr(node.func, "id", "")
            if func == "icon" and node.args and isinstance(node.args[0], ast.Constant):
                names.add(node.args[0].value)
            if func in ("_make_action", "_action") and len(node.args) > 1 \
                    and isinstance(node.args[1], ast.Constant) and node.args[1].value:
                names.add(node.args[1].value)
    names.update(definition.icon for definition in tools().values())
    return names


def test_every_used_icon_exists(qgis_app):
    names = used_icon_names()
    assert len(names) > 40
    missing = sorted(name for name in names if not os.path.exists(icon_path(name)))
    assert missing == []


@pytest.mark.parametrize("path", sorted(glob.glob(os.path.join(ICONS_DIR, "*.svg"))),
                         ids=os.path.basename)
def test_icon_files_are_valid(qgis_app, path):
    root = ElementTree.parse(path).getroot()
    assert root.tag.endswith("svg")
    name = os.path.basename(path)[:-4]
    if name != "north_arrow":
        assert root.get("viewBox") == "0 0 24 24"
    image = icon(name).pixmap(32, 32).toImage()
    assert not image.isNull()
    opaque = sum(1 for x in range(32) for y in range(32)
                 if image.pixelColor(x, y).alpha() > 0)
    assert opaque > 30, "icône vide (SVG non lu ?)"


def test_generator_matches_committed_files(tmp_path):
    """Les SVG du dépôt sont bien ceux que produit tools/build_icons.py."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "build_icons", os.path.join(ROOT, "tools", "build_icons.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for generated in module.build(str(tmp_path)):
        committed = os.path.join(ICONS_DIR, os.path.basename(generated))
        assert open(generated, encoding="utf-8").read() == \
            open(committed, encoding="utf-8").read()


def test_fallback_and_logo(qgis_app):
    assert not icon("inexistante").isNull()
    assert not app_icon().isNull()
    assert not qgis_app.windowIcon().isNull()


def test_no_qgis_theme_icons_left():
    for path in glob.glob(os.path.join(ROOT, "cafoui", "**", "*.py"), recursive=True):
        text = open(path, encoding="utf-8").read()
        assert "getThemeIcon" not in text and '"mAction' not in text, path
