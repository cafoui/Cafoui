"""Diagnostic de l'installation : ``python -m cafoui --diagnostic``.

Vérifie, sans rien modifier, que tout ce dont Cafoui a besoin est présent :
versions des bibliothèques, formats de données, géotraitements, projections,
données intégrées. Chaque problème est accompagné d'une piste de correction.

À lancer en premier quand Cafoui ne démarre pas, ou à joindre à une demande
d'aide.
"""

import os
import platform
import sys
import tempfile
from dataclasses import dataclass

from cafoui import __version__
from cafoui.core.i18n import tr

OK, WARNING, ERROR = "ok", "attention", "erreur"

# Versions minimales.
MIN_PYTHON = (3, 9)
RECOMMENDED_QGIS = 34000      # QGIS 3.40 LTR (Qgis.QGIS_VERSION_INT)
MIN_QGIS = 33400              # version la plus ancienne essayée

# Fournisseurs de données indispensables (QgsProviderRegistry).
REQUIRED_PROVIDERS = {
    "ogr": "Shapefile, GeoPackage, GeoJSON",
    "gdal": "GeoTIFF et autres rasters",
    "memory": "couches temporaires",
    "delimitedtext": "CSV XY",
    "wms": "fonds de carte en ligne (WMS/XYZ)",
}


@dataclass
class Check:
    """Résultat d'une vérification."""

    label: str
    status: str
    detail: str = ""
    advice: str = ""


def version_text(version_int: int) -> str:
    """``34004`` → ``"3.40.4"``."""
    major, rest = divmod(version_int, 10000)
    minor, patch = divmod(rest, 100)
    return f"{major}.{minor}.{patch}"


def guess_prefix_path(qgis_package_file: str, is_windows: bool, exists=os.path.isdir) -> str:
    """Devine le dossier d'installation de QGIS à partir de son paquet Python.

    Sous Windows (OSGeo4W ou installateur « QGIS 3.x »), le paquet se trouve
    dans ``<préfixe>\\python\\qgis`` et le préfixe contient ``plugins`` (les
    fournisseurs de données). Ailleurs, on ne devine rien : chaîne vide.
    """
    if not is_windows or not qgis_package_file:
        return ""
    candidate = os.path.dirname(os.path.dirname(os.path.dirname(qgis_package_file)))
    return candidate if exists(os.path.join(candidate, "plugins")) else ""


# ----------------------------------------------------------------------
# Vérifications
# ----------------------------------------------------------------------
def _check_python() -> Check:
    version = ".".join(str(part) for part in sys.version_info[:3])
    if sys.version_info[:2] < MIN_PYTHON:
        return Check(tr("Python"), ERROR, version,
                     tr("Python 3.9 ou plus récent est nécessaire : installez QGIS 3.40 LTR."))
    return Check(tr("Python"), OK, f"{version} ({sys.executable})")


def _check_qgis() -> Check:
    from qgis.core import Qgis, QgsApplication

    detail = tr("{0} — dossier : {1}").format(Qgis.QGIS_VERSION, QgsApplication.prefixPath())
    if Qgis.QGIS_VERSION_INT < MIN_QGIS:
        return Check(tr("QGIS"), ERROR, detail, tr("Installez QGIS 3.40 LTR ou plus récent."))
    if Qgis.QGIS_VERSION_INT < RECOMMENDED_QGIS:
        return Check(tr("QGIS"), WARNING, detail,
                     tr("Version ancienne : QGIS 3.40 LTR ou plus récent est recommandé."))
    return Check(tr("QGIS"), OK, detail)


def _check_libraries() -> Check:
    from qgis.core import Qgis
    from qgis.PyQt.QtCore import PYQT_VERSION_STR, QT_VERSION_STR

    parts = [f"Qt {QT_VERSION_STR}", f"PyQt {PYQT_VERSION_STR}"]
    try:
        from osgeo import gdal, osr

        parts.append(f"GDAL {gdal.__version__}")
        parts.append("PROJ {0}.{1}".format(osr.GetPROJVersionMajor(), osr.GetPROJVersionMinor()))
    except ImportError:
        return Check(tr("Bibliothèques"), ERROR, ", ".join(parts),
                     tr("Le module Python de GDAL (osgeo) manque : réinstallez QGIS."))
    parts.append(f"GEOS {Qgis.geosVersion()}")
    return Check(tr("Bibliothèques"), OK, ", ".join(parts))


def _check_providers() -> list:
    from qgis.core import QgsProviderRegistry

    available = set(QgsProviderRegistry.instance().providerList())
    checks = []
    for key, formats in REQUIRED_PROVIDERS.items():
        if key in available:
            checks.append(Check(tr("Format : {0}").format(formats), OK))
        else:
            checks.append(Check(
                tr("Format : {0}").format(formats), ERROR, tr("fournisseur « {0} » absent").format(key),
                tr("QGIS ne trouve pas ses fournisseurs de données : lancez Cafoui avec "
                   "lancer_cafoui.bat, ou définissez QGIS_PREFIX_PATH.")))
    return checks


def _check_processing() -> Check:
    from cafoui.core.geoprocessing import GeoprocessingError, create_algorithm

    try:
        create_algorithm("native:buffer")
    except GeoprocessingError as error:
        return Check(tr("Géotraitements"), ERROR, str(error),
                     tr("Les algorithmes natifs de QGIS sont introuvables : réinstallez QGIS."))
    return Check(tr("Géotraitements"), OK, tr("algorithmes natifs de QGIS"))


def _check_crs() -> Check:
    from qgis.core import QgsCoordinateReferenceSystem

    missing = [code for code in ("EPSG:32631", "EPSG:4326")
               if not QgsCoordinateReferenceSystem(code).isValid()]
    if missing:
        return Check(tr("Projections"), ERROR, tr("inconnues : {0}").format(", ".join(missing)),
                     tr("La base de PROJ (proj.db) est introuvable : vérifiez la variable "
                        "PROJ_LIB, ou lancez Cafoui avec lancer_cafoui.bat."))
    return Check(tr("Projections"), OK, "EPSG:32631, EPSG:4326")


def _check_data() -> Check:
    from cafoui.core.benin import BoundariesError, communes, departments

    try:
        detail = tr("{0} communes, {1} départements").format(len(communes()), len(departments()))
    except BoundariesError as error:
        return Check(tr("Données du Bénin"), ERROR, str(error),
                     tr("Le fichier benin_limites.gpkg manque : réinstallez Cafoui."))
    return Check(tr("Données du Bénin"), OK, detail)


def _check_icons() -> Check:
    from qgis.PyQt.QtGui import QImageReader

    from cafoui.ui.icons import ICONS_DIR

    count = len([name for name in os.listdir(ICONS_DIR) if name.endswith(".svg")]) \
        if os.path.isdir(ICONS_DIR) else 0
    formats = {bytes(item).decode() for item in QImageReader.supportedImageFormats()}
    if count == 0:
        return Check(tr("Icônes"), ERROR, ICONS_DIR, tr("Les icônes manquent : réinstallez Cafoui."))
    if "svg" not in formats:
        return Check(tr("Icônes"), WARNING, tr("{0} icônes, lecteur SVG absent").format(count),
                     tr("Les boutons s'afficheront sans image (module Qt « svg » manquant)."))
    return Check(tr("Icônes"), OK, tr("{0} icônes").format(count))


def _check_settings() -> Check:
    from qgis.core import QgsApplication

    folder = QgsApplication.qgisSettingsDirPath() or tempfile.gettempdir()
    try:
        os.makedirs(folder, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder):
            pass
    except OSError as error:
        return Check(tr("Dossier des réglages"), ERROR, f"{folder} ({error})",
                     tr("Cafoui ne peut pas enregistrer ses réglages : vérifiez les droits "
                        "d'écriture de ce dossier."))
    return Check(tr("Dossier des réglages"), OK, folder)


def _check_log() -> Check:
    from cafoui.errors import LOG_FILE, log_directory

    path = os.path.join(log_directory(), LOG_FILE)
    detail = path if os.path.exists(path) else tr("{0} (pas encore créé)").format(path)
    return Check(tr("Journal des erreurs"), OK, detail)


def _check_assistant() -> Check:
    try:
        import anthropic
    except ImportError:
        return Check(tr("Kpanlingan (facultatif)"), WARNING, tr("bibliothèque « anthropic » absente"),
                     tr("Pour l'assistant IA : python -m pip install anthropic. Le reste de "
                        "Cafoui fonctionne sans."))
    return Check(tr("Kpanlingan (facultatif)"), OK, f"anthropic {anthropic.__version__}")


def run_checks() -> list:
    """Toutes les vérifications ; ``QgsApplication`` doit déjà exister."""
    checks = [Check(tr("Cafoui"), OK, f"{__version__} — {platform.platform()}"),
              _check_python(), _check_qgis(), _check_libraries()]
    checks += _check_providers()
    for function in (_check_processing, _check_crs, _check_data, _check_icons,
                     _check_settings, _check_log, _check_assistant):
        try:
            checks.append(function())
        except Exception as error:  # un diagnostic ne doit jamais planter
            checks.append(Check(function.__name__.replace("_check_", ""), ERROR, repr(error)))
    return checks


MARKS = {OK: "[ OK ]", WARNING: "[ ! ]", ERROR: "[ X ]"}


def report(checks: list) -> str:
    """Texte lisible du diagnostic."""
    lines = [tr("Diagnostic de Cafoui"), "=" * 20]
    for check in checks:
        line = f"{MARKS[check.status]} {check.label}"
        if check.detail:
            line += f" : {check.detail}"
        lines.append(line)
        if check.advice:
            lines.append(f"       → {check.advice}")
    errors = sum(check.status == ERROR for check in checks)
    warnings = sum(check.status == WARNING for check in checks)
    lines.append("")
    if errors:
        lines.append(tr("{0} problème(s) empêchent Cafoui de fonctionner correctement.")
                     .format(errors))
    else:
        lines.append(tr("Tout est prêt.") + (" " + tr("{0} remarque(s).").format(warnings)
                                            if warnings else ""))
    return "\n".join(lines)


def main() -> int:
    """Affiche le diagnostic ; code de sortie 1 en cas d'erreur."""
    from cafoui.app import create_application

    app = create_application([sys.argv[0]])  # à garder : voir create_application
    checks = run_checks()
    print(report(checks))
    del app
    return 1 if any(check.status == ERROR for check in checks) else 0
