"""Erreurs imprévues et journal de Cafoui.

Sans précaution, une erreur Python imprévue dans un bouton (un « slot » Qt)
ferme brutalement l'application : PyQt appelle alors ``qFatal``. Ici, on
remplace ``sys.excepthook`` : l'erreur est écrite dans le journal, l'utilisateur
voit un message en français, et Cafoui continue de fonctionner.

Le journal (``cafoui.log``, dans le dossier des réglages) garde aussi les
messages critiques de QGIS. Il tourne : 512 Ko au plus, deux anciennes
versions conservées. Il ne contient aucune donnée des couches, seulement des
messages techniques.
"""

import datetime
import logging
import os
import platform
import sys
import tempfile
import threading
import traceback
from logging.handlers import RotatingFileHandler

from cafoui import __version__

LOGGER_NAME = "cafoui"
LOG_FILE = "cafoui.log"
MAX_BYTES = 512 * 1024
BACKUP_COUNT = 2

logger = logging.getLogger(LOGGER_NAME)


def log_directory() -> str:
    """Dossier du journal : celui des réglages de Cafoui (profil QGIS)."""
    try:
        from qgis.core import QgsApplication

        folder = QgsApplication.qgisSettingsDirPath()
    except ImportError:
        folder = ""
    return folder or tempfile.gettempdir()


def setup_logging(directory: str = None) -> str:
    """Ouvre le journal (une seule fois) ; retourne son chemin."""
    directory = directory or log_directory()
    path = os.path.join(directory, LOG_FILE)
    for handler in logger.handlers:
        if isinstance(handler, RotatingFileHandler) and handler.baseFilename == path:
            return path
    try:
        os.makedirs(directory, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT,
                                      encoding="utf-8")
    except OSError:
        return ""   # dossier non inscriptible : Cafoui marche sans journal
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    return path


def log_path() -> str:
    """Chemin du journal ouvert (chaîne vide s'il n'y en a pas)."""
    for handler in logger.handlers:
        if isinstance(handler, RotatingFileHandler):
            return handler.baseFilename
    return ""


def environment_text() -> str:
    """Versions utiles pour comprendre une erreur (aucune donnée personnelle)."""
    parts = [f"Cafoui {__version__}", f"Python {platform.python_version()}",
             platform.platform()]
    try:
        from qgis.core import Qgis
        from qgis.PyQt.QtCore import QT_VERSION_STR

        parts.insert(1, f"QGIS {Qgis.QGIS_VERSION}")
        parts.insert(2, f"Qt {QT_VERSION_STR}")
    except ImportError:
        pass
    return " — ".join(parts)


def error_report(exc_type, exc, tb) -> str:
    """Rapport d'erreur complet, à copier dans une demande d'aide."""
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = traceback.format_exception(exc_type, exc, tb)
    return f"{stamp}\n{environment_text()}\n\n" + "".join(lines).rstrip()


def short_message(exc_type, exc) -> str:
    """Une ligne lisible : ``ValueError : texte de l'erreur``."""
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else ""
    return f"{exc_type.__name__} : {text}" if text else exc_type.__name__


class ErrorReporter:
    """Attrape les erreurs imprévues (interface et fils d'exécution).

    ``presenter(message, report)`` montre l'erreur à l'utilisateur ; il est
    appelé au plus une fois à la fois (une erreur qui se répète en boucle
    n'ouvre pas des dizaines de fenêtres).
    """

    def __init__(self, presenter=None):
        self.presenter = presenter
        self.count = 0
        self._showing = False
        self._previous_hook = None
        self._previous_thread_hook = None
        self._bridge = None

    def install(self) -> None:
        """À appeler dans le fil principal, une fois l'application Qt créée."""
        self._bridge = _make_bridge(self._present)
        self._previous_hook = sys.excepthook
        self._previous_thread_hook = threading.excepthook
        sys.excepthook = self.handle
        threading.excepthook = self._handle_thread

    def uninstall(self) -> None:
        if self._previous_hook is not None:
            sys.excepthook = self._previous_hook
            threading.excepthook = self._previous_thread_hook

    def _handle_thread(self, args) -> None:
        self.handle(args.exc_type, args.exc_value, args.exc_traceback)

    def handle(self, exc_type, exc, tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        self.count += 1
        report = error_report(exc_type, exc, tb)
        logger.error("Erreur imprévue\n%s", report)
        sys.stderr.write(report + "\n")
        if self.presenter is None or self._showing:
            return
        if threading.current_thread() is not threading.main_thread():
            # Une fenêtre ne s'ouvre que dans le fil principal : le signal de
            # la « passerelle » y est livré par la boucle d'événements de Qt.
            if self._bridge is not None:
                self._bridge.error.emit(short_message(exc_type, exc), report)
            return
        self._present(short_message(exc_type, exc), report)

    def _present(self, message: str, report: str) -> None:
        if self._showing:
            return
        self._showing = True
        try:
            self.presenter(message, report)
        except Exception:  # le message d'erreur ne doit pas lui-même planter
            logger.exception("Affichage de l'erreur impossible")
        finally:
            self._showing = False



def _make_bridge(slot):
    """Objet Qt du fil principal dont le signal transporte une erreur d'un autre fil."""
    from qgis.PyQt.QtCore import QObject, pyqtSignal

    class _Bridge(QObject):
        error = pyqtSignal(str, str)

    bridge = _Bridge()
    bridge.error.connect(slot)
    return bridge


def log_qgis_messages() -> None:
    """Copie les messages critiques de QGIS dans le journal de Cafoui."""
    from qgis.core import Qgis, QgsApplication

    def on_message(message, tag, level):
        if level == Qgis.MessageLevel.Critical:
            logger.warning("QGIS [%s] %s", tag or "-", message)

    QgsApplication.messageLog().messageReceived.connect(on_message)
