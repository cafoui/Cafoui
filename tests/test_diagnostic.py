"""Tests du diagnostic d'installation et du lanceur Windows."""

import os
import subprocess
import sys

from cafoui.diagnostic import (
    ERROR,
    OK,
    WARNING,
    Check,
    guess_prefix_path,
    report,
    run_checks,
    version_text,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_version_text():
    assert version_text(34004) == "3.40.4"
    assert version_text(33404) == "3.34.4"


def test_guess_prefix_path_windows():
    qgis_file = r"C:\OSGeo4W\apps\qgis-ltr\python\qgis\__init__.py".replace("\\", os.sep)
    expected = r"C:\OSGeo4W\apps\qgis-ltr".replace("\\", os.sep)
    assert guess_prefix_path(qgis_file, True, exists=lambda path: True) == expected
    assert guess_prefix_path(qgis_file, True, exists=lambda path: False) == ""
    # Ailleurs que sous Windows, QGIS sait où il est installé.
    assert guess_prefix_path("/usr/lib/python3/dist-packages/qgis/__init__.py", False) == ""


def test_run_checks_on_this_machine(qgis_app):
    checks = run_checks()
    labels = [check.label for check in checks]
    assert "QGIS" in labels and "Projections" in labels and "Données du Bénin" in labels
    assert not [check for check in checks if check.status == ERROR], report(checks)
    assert all(check.status in (OK, WARNING) for check in checks)


def test_report_text():
    text = report([Check("QGIS", OK, "3.40.4"),
                   Check("Format : CSV XY", ERROR, "absent", "Lancez lancer_cafoui.bat.")])
    assert "[ OK ] QGIS : 3.40.4" in text
    assert "[ X ] Format : CSV XY : absent\n       → Lancez lancer_cafoui.bat." in text
    assert "1 problème(s)" in text
    assert report([Check("QGIS", WARNING, "3.34")]).endswith("Tout est prêt. 1 remarque(s).")


def test_command_line_version_and_diagnostic():
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    result = subprocess.run([sys.executable, "-m", "cafoui", "--version"], cwd=ROOT, env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0 and result.stdout.startswith("Cafoui ")
    result = subprocess.run([sys.executable, "-m", "cafoui", "--diagnostic"], cwd=ROOT, env=env,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Diagnostic de Cafoui" in result.stdout and "Tout est prêt" in result.stdout


def test_windows_launcher():
    with open(os.path.join(ROOT, "lancer_cafoui.bat"), "rb") as handle:
        content = handle.read()
    assert b"\r\n" in content and b"\n" not in content.replace(b"\r\n", b"")
    text = content.decode("utf-8")
    assert "python -m cafoui %*" in text
    assert "o4w_env.bat" in text and "QGIS_PREFIX_PATH" in text
