"""Banc d'essai de Cafoui sur de gros volumes (règle « PC modestes »).

Génère une couche de bâtiments fictifs autour de Cotonou (polygones en UTM 31N)
et mesure le temps et la mémoire des opérations courantes, à travers la vraie
fenêtre de Cafoui (sans affichage).

Utilisation :
    QT_QPA_PLATFORM=offscreen python tools/benchmark.py            # 10 000 et 50 000 entités
    QT_QPA_PLATFORM=offscreen python tools/benchmark.py 200000     # tailles au choix
    python tools/benchmark.py --json resultats.json 10000          # résultats enregistrés

Chaque taille est mesurée dans un processus neuf : la mémoire d'une mesure
n'influence pas la suivante.
"""

import json
import os
import random
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_SIZES = (10_000, 50_000)

USAGES = ["habitation", "commerce", "école", "santé", "culte", "administration"]
COMMUNES = ["Cotonou", "Abomey-Calavi", "Sèmè-Podji", "Ouidah", "Porto-Novo"]

# Zone d'étude : environ 30 km × 20 km autour de Cotonou (UTM 31N, mètres).
X0, Y0, WIDTH, HEIGHT = 415_000, 700_000, 30_000, 20_000


# ----------------------------------------------------------------------
# Données d'essai
# ----------------------------------------------------------------------
def make_buildings(path: str, count: int, seed: int = 229) -> str:
    """GeoPackage de ``count`` bâtiments rectangulaires (8 à 25 m de côté)."""
    from osgeo import ogr, osr

    ogr.UseExceptions()
    random.seed(seed)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32631)
    driver = ogr.GetDriverByName("GPKG")
    if os.path.exists(path):
        driver.DeleteDataSource(path)
    source = driver.CreateDataSource(path)
    layer = source.CreateLayer("batiments", srs, ogr.wkbPolygon)
    for name, kind in (("nom", ogr.OFTString), ("usage", ogr.OFTString),
                       ("commune", ogr.OFTString), ("niveaux", ogr.OFTInteger),
                       ("surface", ogr.OFTReal)):
        layer.CreateField(ogr.FieldDefn(name, kind))
    definition = layer.GetLayerDefn()
    layer.StartTransaction()
    for index in range(count):
        x = X0 + random.random() * WIDTH
        y = Y0 + random.random() * HEIGHT
        w, h = random.uniform(8, 25), random.uniform(8, 25)
        ring = f"{x} {y}, {x + w} {y}, {x + w} {y + h}, {x} {y + h}, {x} {y}"
        feature = ogr.Feature(definition)
        feature.SetField("nom", f"Bâtiment {index + 1}")
        feature.SetField("usage", random.choice(USAGES))
        feature.SetField("commune", random.choice(COMMUNES))
        feature.SetField("niveaux", random.randint(0, 4))
        feature.SetGeometry(ogr.CreateGeometryFromWkt(f"POLYGON(({ring}))"))
        layer.CreateFeature(feature)
    layer.CommitTransaction()
    source = None
    return path


def make_zones(path: str, columns: int = 6, rows: int = 4) -> str:
    """GeoPackage de grands quartiers (grille) pour l'intersection."""
    from osgeo import ogr, osr

    ogr.UseExceptions()
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32631)
    driver = ogr.GetDriverByName("GPKG")
    if os.path.exists(path):
        driver.DeleteDataSource(path)
    source = driver.CreateDataSource(path)
    layer = source.CreateLayer("quartiers", srs, ogr.wkbPolygon)
    layer.CreateField(ogr.FieldDefn("quartier", ogr.OFTString))
    definition = layer.GetLayerDefn()
    w, h = WIDTH / columns, HEIGHT / rows
    for column in range(columns):
        for row in range(rows):
            x, y = X0 + column * w, Y0 + row * h
            feature = ogr.Feature(definition)
            feature.SetField("quartier", f"Q{column}{row}")
            ring = f"{x} {y}, {x + w} {y}, {x + w} {y + h}, {x} {y + h}, {x} {y}"
            feature.SetGeometry(ogr.CreateGeometryFromWkt(f"POLYGON(({ring}))"))
            layer.CreateFeature(feature)
    source = None
    return path


# ----------------------------------------------------------------------
# Mesures
# ----------------------------------------------------------------------
def memory_mb() -> float:
    """Mémoire occupée par le processus (Mo) ; 0 si inconnue."""
    try:
        with open("/proc/self/status", encoding="ascii") as status:
            for line in status:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except OSError:
        pass
    try:
        import psutil  # Windows, si disponible

        return psutil.Process().memory_info().rss / 1024 / 1024
    except ImportError:
        return 0.0


class Recorder:
    """Note la durée et la mémoire de chaque étape."""

    def __init__(self):
        self.rows = []

    def measure(self, label: str, function):
        start = time.perf_counter()
        result = function()
        seconds = time.perf_counter() - start
        self.rows.append({"etape": label, "secondes": round(seconds, 3),
                          "memoire_mo": round(memory_mb())})
        return result


def wait_for_canvas(app, canvas) -> None:
    """Attend la fin du dessin de la carte."""
    app.processEvents()
    while canvas.isDrawing():
        canvas.waitWhileRendering()
        app.processEvents()


def run_size(count: int, folder: str) -> dict:
    """Toutes les mesures pour une taille de couche (dans le processus courant)."""
    sys.path.insert(0, ROOT)
    from cafoui.app import create_application

    app = create_application([sys.argv[0]])
    from qgis.core import QgsProject

    from cafoui.core.attributes import calculate_field, discard_edits, undo_last
    from cafoui.core.geoprocessing import run_tool
    from cafoui.layout.composer import LayoutSettings, build_layout, export_png
    from cafoui.ui.main_window import MainWindow

    record = Recorder()
    record.rows.append({"etape": "Démarrage (avant chargement)", "secondes": 0.0,
                        "memoire_mo": round(memory_mb())})
    buildings = make_buildings(os.path.join(folder, f"batiments_{count}.gpkg"), count)
    zones = make_zones(os.path.join(folder, "quartiers.gpkg"))

    window = MainWindow(QgsProject.instance())
    window.resize(1366, 768)
    window.show()
    app.processEvents()

    layer = record.measure("Ouvrir la couche", lambda: window.add_files([buildings])[0])
    record.measure("Dessiner la carte (étendue totale)", lambda: (
        window.canvas.zoomToFullExtent(), window.canvas.refresh(),
        wait_for_canvas(app, window.canvas)))
    table = record.measure("Ouvrir la table attributaire", lambda: (
        window.open_attribute_table(layer), app.processEvents())[0])
    usage_column = layer.fields().indexOf("usage")
    record.measure("Trier la table (usage)", lambda: (
        table.filter_model.sort(usage_column), app.processEvents()))
    record.measure("Filtrer la table (usage = 'école')",
                   lambda: table.apply_filter("\"usage\" = 'école'"))
    table.clear_filter()
    record.measure("Calculatrice : surface = $area",
                   lambda: calculate_field(layer, "surface", "$area"))
    record.measure("Défaire le calcul (Ctrl+Z)", lambda: (undo_last(layer), app.processEvents()))
    calculate_field(layer, "surface", "$area")
    calculate_field(layer, "niveaux", "\"niveaux\" + 1")
    record.measure("Abandonner les modifications", lambda: (
        discard_edits(layer), app.processEvents()))

    record.measure("Tampon de 10 m", lambda: run_tool(
        "buffer", {"input": layer, "distance": 10, "segments": 5, "dissolve": False}))
    zones_layer = window.add_files([zones])[0]
    record.measure("Intersection avec 24 quartiers", lambda: run_tool(
        "intersection", {"input": layer, "overlay": zones_layer}))
    record.measure("Résumé par commune", lambda: run_tool("by_commune", {"input": layer,
                                                                          "field": ""}))
    record.measure("Mise en page + PNG 150 ppp", lambda: export_png(
        build_layout(QgsProject.instance(), LayoutSettings(title="Banc d'essai")),
        os.path.join(folder, "carte.png"), dpi=150))
    return {"entites": count, "mesures": record.rows}


# ----------------------------------------------------------------------
# Programme principal
# ----------------------------------------------------------------------
def print_report(results: list) -> None:
    labels = [row["etape"] for row in results[0]["mesures"]]
    width = max(len(label) for label in labels) + 2
    header = "".join(f"{result['entites']:>18,}".replace(",", " ") for result in results)
    print(f"{'Étape':<{width}}{header}")
    print(f"{'':<{width}}" + "".join(f"{'(s / Mo)':>18}" for _ in results))
    for index, label in enumerate(labels):
        cells = ""
        for result in results:
            row = result["mesures"][index]
            cells += f"{row['secondes']:>10.2f} s {row['memoire_mo']:>4} Mo"
        print(f"{label:<{width}}{cells}")


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "--une-taille":       # appel interne (processus neuf)
        count, folder = int(args[1]), args[2]
        result = run_size(count, folder)
        print("RESULTAT " + json.dumps(result, ensure_ascii=False), flush=True)
        os._exit(0)  # sortie immédiate : la destruction des objets QGIS est inutile ici
    json_path = None
    if args and args[0] == "--json":
        json_path, args = args[1], args[2:]
    sizes = [int(arg) for arg in args] or list(DEFAULT_SIZES)
    env = dict(os.environ)
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    results = []
    with tempfile.TemporaryDirectory(prefix="cafoui-bench-") as folder:
        for count in sizes:
            print(f"Mesure avec {count} entités…", flush=True)
            process = subprocess.run([sys.executable, __file__, "--une-taille", str(count), folder],
                                     capture_output=True, text=True, env=env)
            line = next((l for l in process.stdout.splitlines() if l.startswith("RESULTAT ")),
                        None)
            if line is None:
                print(process.stdout[-2000:], process.stderr[-2000:])
                return 1
            results.append(json.loads(line[len("RESULTAT "):]))
    print()
    print_report(results)
    if json_path:
        with open(json_path, "w", encoding="utf-8") as output:
            json.dump(results, output, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
