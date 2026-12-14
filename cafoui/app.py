"""Initialisation de l'application : QGIS est utilisé comme moteur, sans son interface.

``QgsApplication`` est une ``QApplication`` enrichie : elle charge les
fournisseurs de données (GDAL/OGR, PROJ…) et la base des projections.
Il doit en exister une seule, créée avant toute fenêtre.
"""

import os
import sys

from qgis.core import QgsApplication
from qgis.PyQt.QtCore import QLocale, QTimer, QTranslator

from cafoui import APP_NAME, DISPLAY_NAME, __version__


def _configure_prefix_path() -> None:
    """Indique à QGIS où se trouve son installation.

    Sous Windows, ``QGIS_PREFIX_PATH`` est définie par le shell OSGeo4W ou par
    ``lancer_cafoui.bat`` ; à défaut, on la déduit de l'emplacement du module
    ``qgis``. Sous Linux, la valeur par défaut (``/usr``) suffit.
    """
    prefix = os.environ.get("QGIS_PREFIX_PATH")
    if not prefix:
        import qgis

        from cafoui.diagnostic import guess_prefix_path

        prefix = guess_prefix_path(qgis.__file__, os.name == "nt")
    if prefix:
        QgsApplication.setPrefixPath(prefix, True)


def _install_translations(app: QgsApplication) -> None:
    """Installe la langue de l'interface (français par défaut).

    La locale reste française (Bénin) : elle sert au formatage des nombres.
    On charge aussi, s'il est installé, le fichier de traduction de QGIS,
    utilisé par ses boîtes de dialogue (ex. choix du SCR) ; son absence n'est
    pas une erreur. Les traductions de Cafoui : voir ``cafoui/translations.py``.
    """
    from cafoui import translations

    QLocale.setDefault(QLocale(QLocale.Language.French, QLocale.Country.Benin))
    language = translations.current_language()
    # Dialogues de QGIS : en français, sauf si l'interface est en anglais
    # (langue d'origine de QGIS). Le fon et le yoruba n'y existent pas encore.
    if language != "en":
        translator = QTranslator(app)
        if translator.load("qgis_fr", QgsApplication.i18nPath()):
            app.installTranslator(translator)
    translations.install(app, language)


def _init_editor_widgets() -> None:
    """Enregistre les widgets d'édition de QGIS (texte, date, case à cocher…).

    La table attributaire en a besoin pour modifier une cellule. L'interface
    de QGIS le fait elle-même au démarrage ; une application autonome doit
    le faire explicitement.
    """
    from qgis.gui import QgsGui

    registry = QgsGui.editorWidgetRegistry()
    if not registry.factories():
        registry.initEditors()


def create_application(argv=None) -> QgsApplication:
    """Crée et initialise l'application QGIS autonome (une seule fois).

    L'appelant doit garder la valeur renvoyée tant qu'il utilise QGIS : sinon
    Python détruit l'application aussitôt (PyQt6 plante alors au premier usage).
    """
    existing = QgsApplication.instance()
    if existing is not None:
        return existing

    _configure_prefix_path()
    args = list(argv) if argv is not None else list(sys.argv)
    try:
        app = QgsApplication(args, True)  # Qt 6 : arguments en texte (str)
    except TypeError:
        # Qt 5 : les arguments doivent être des octets (bytes).
        app = QgsApplication([arg.encode() for arg in args], True)
    app.setApplicationName(APP_NAME)          # clé des réglages : ne pas changer
    app.setApplicationDisplayName(DISPLAY_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(APP_NAME)
    app.initQgis()
    from cafoui.ui.icons import app_icon  # après QgsApplication : QIcon a besoin de Qt
    app.setWindowIcon(app_icon())
    _install_translations(app)
    _init_editor_widgets()
    return app


def main() -> int:
    """Lance Cafoui et retourne le code de sortie.

    Options : ``--diagnostic`` (vérifie l'installation), ``--version``,
    ``--langue <code>`` (ex. ``--langue en`` ; pour cette fois seulement).
    """
    arguments = sys.argv[1:]
    if "--langue" in arguments:
        from cafoui.translations import ENVIRONMENT_VARIABLE

        index = arguments.index("--langue")
        if index + 1 < len(arguments):
            os.environ[ENVIRONMENT_VARIABLE] = arguments[index + 1]
    if "--version" in sys.argv[1:]:
        print(f"{DISPLAY_NAME} {__version__}")
        return 0
    if "--diagnostic" in sys.argv[1:]:
        from cafoui.diagnostic import main as diagnostic

        return diagnostic()
    app = create_application(sys.argv)

    # Écran de démarrage : logo, version, barre de chargement.
    from cafoui.core.i18n import tr
    from cafoui.ui.splash import SplashScreen

    splash = SplashScreen()
    splash.show()
    splash.step(15, tr("Moteur SIG prêt"))

    # Import tardif : les modules d'interface ont besoin de l'application.
    splash.step(35, tr("Chargement de l'interface…"))
    from cafoui.ui.main_window import MainWindow

    from cafoui import errors
    from cafoui.ui.error_dialog import show_error

    errors.setup_logging()
    errors.log_qgis_messages()
    errors.logger.info("Démarrage — %s", errors.environment_text())

    splash.step(70, tr("Préparation de la carte…"))
    window = MainWindow()
    splash.step(100, tr("Prêt"))
    # Une erreur imprévue ne ferme plus Cafoui : message, journal, et on continue.
    reporter = errors.ErrorReporter(
        lambda message, report, parent=window: show_error(parent, message, report))
    reporter.install()
    window.show()
    splash.finish(window)
    del splash
    # Accueil (tâche C) juste après l'écran de démarrage, une fois la fenêtre affichée.
    QTimer.singleShot(300, window.welcome)
    code = app.exec()
    reporter.uninstall()
    # Le Python de QGIS exige de détruire les fenêtres avant exitQgis() ;
    # le rapporteur garde une référence à la fenêtre, on le libère d'abord.
    del reporter, window
    app.exitQgis()
    return code
