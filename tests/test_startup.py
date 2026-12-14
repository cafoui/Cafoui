"""Démarrage léger (règle « PC modestes ») : rien de lourd n'est chargé avant usage.

Le test tourne dans un processus Python neuf : les autres tests ont déjà
chargé numpy, GDAL, etc. dans le processus de pytest.
"""

import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SCRIPT = """
import json, os, sys, time
HEAVY = ("numpy", "osgeo.gdal", "anthropic", "processing", "scipy")
start = time.perf_counter()
# Ce que QGIS charge de lui-même (QGIS 3.40 importe numpy dans qgis.core) :
# Cafoui n'y peut rien, on ne compte que ce qu'il ajoute.
import qgis.core, qgis.gui
by_qgis = {name for name in HEAVY if name in sys.modules}
from cafoui.app import create_application
app = create_application([])
from qgis.core import QgsProject
from cafoui.ui.main_window import MainWindow
window = MainWindow(QgsProject.instance())
window.show()
app.processEvents()
heavy = [name for name in HEAVY if name in sys.modules and name not in by_qgis]
print(json.dumps({"heavy": heavy, "seconds": time.perf_counter() - start}))
sys.stdout.flush()
os._exit(0)
"""

# Bibliothèques chargées seulement à l'usage :
# - numpy et GDAL : calcul des zones inondables ;
# - anthropic : Kpanlingan ;
# - processing : extension Processing de QGIS en Python, que Cafoui n'utilise pas.


def test_startup_loads_nothing_heavy():
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    result = subprocess.run([sys.executable, "-c", SCRIPT], cwd=ROOT, env=env,
                            capture_output=True, text=True, timeout=120)
    lines = [line for line in result.stdout.splitlines() if line.startswith("{")]
    assert lines, result.stdout + result.stderr
    report = json.loads(lines[-1])
    assert report["heavy"] == [], f"chargés au démarrage : {report['heavy']}"
    # Marge très large (0,5 s environ ici) : on ne repère qu'une forte régression.
    assert report["seconds"] < 15
