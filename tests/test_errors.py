"""Tests des erreurs imprévues : Cafoui continue, l'erreur est journalisée et montrée."""

import logging
import sys
import threading

import pytest
from qgis.PyQt.QtWidgets import QApplication, QPushButton

from cafoui import errors
from cafoui.errors import ErrorReporter, error_report, short_message, setup_logging
from cafoui.ui.error_dialog import ErrorDialog


@pytest.fixture
def reporter(qgis_app):
    shown = []
    reporter = ErrorReporter(lambda message, report: shown.append((message, report)))
    reporter.install()
    reporter.shown = shown
    yield reporter
    reporter.uninstall()


@pytest.fixture
def log_file(tmp_path):
    path = setup_logging(str(tmp_path))
    yield path
    for handler in list(errors.logger.handlers):
        if handler.baseFilename == path:
            errors.logger.removeHandler(handler)
            handler.close()


def _exception():
    try:
        {}["absent"]
    except KeyError:
        return sys.exc_info()


def test_report_and_message():
    exc_type, exc, tb = _exception()
    report = error_report(exc_type, exc, tb)
    assert "Cafoui" in report and "QGIS" in report and "Python" in report
    assert "KeyError" in report and "_exception" in report
    assert short_message(exc_type, exc) == "KeyError : 'absent'"
    assert short_message(RuntimeError, RuntimeError()) == "RuntimeError"


def test_slot_error_does_not_close_cafoui(reporter, log_file):
    button = QPushButton()
    button.clicked.connect(lambda: 1 / 0)
    button.click()                      # sans ErrorReporter : arrêt brutal (qFatal)
    assert reporter.count == 1
    assert reporter.shown[0][0] == "ZeroDivisionError : division by zero"
    assert "Traceback" in reporter.shown[0][1]
    content = open(log_file, encoding="utf-8").read()
    assert "Erreur imprévue" in content and "ZeroDivisionError" in content


def test_thread_error_is_shown_in_main_thread(reporter, qgis_app):
    # pytest pose son propre threading.excepthook pendant le test : on remet le nôtre.
    previous = threading.excepthook
    threading.excepthook = reporter._handle_thread
    try:
        thread = threading.Thread(target=lambda: [][1])
        thread.start()
        thread.join()
    finally:
        threading.excepthook = previous
    assert reporter.count == 1 and reporter.shown == []   # pas encore : autre fil
    qgis_app.processEvents()
    assert reporter.shown and reporter.shown[0][0].startswith("IndexError")


def test_no_window_cascade(qgis_app):
    calls = []
    reporter = ErrorReporter()

    def presenter(message, report):
        calls.append(message)
        # Une seconde erreur pendant l'affichage : journalisée, pas de 2e fenêtre.
        reporter.handle(*_exception())

    reporter.presenter = presenter
    reporter.handle(*_exception())
    assert calls == ["KeyError : 'absent'"] and reporter.count == 2


def test_keyboard_interrupt_is_not_reported(qgis_app, monkeypatch):
    seen = []
    monkeypatch.setattr(sys, "__excepthook__", lambda *args: seen.append(args[0]))
    reporter = ErrorReporter(lambda *args: pytest.fail("pas de fenêtre"))
    reporter.handle(KeyboardInterrupt, KeyboardInterrupt(), None)
    assert seen == [KeyboardInterrupt] and reporter.count == 0


def test_log_rotation(tmp_path, monkeypatch):
    monkeypatch.setattr(errors, "MAX_BYTES", 2000)
    path = setup_logging(str(tmp_path))
    try:
        assert setup_logging(str(tmp_path)) == path        # pas de double ouverture
        for index in range(100):
            errors.logger.info("ligne %d %s", index, "x" * 50)
        files = sorted(p.name for p in tmp_path.iterdir())
        assert files == ["cafoui.log", "cafoui.log.1", "cafoui.log.2"]
    finally:
        for handler in list(errors.logger.handlers):
            if isinstance(handler, logging.Handler) and getattr(handler, "baseFilename", "") \
                    == path:
                errors.logger.removeHandler(handler)
                handler.close()


def test_unwritable_log_folder(tmp_path):
    blocker = tmp_path / "fichier"
    blocker.write_text("x")
    assert setup_logging(str(blocker / "dossier")) == ""


def test_error_dialog(qgis_app, log_file):
    dialog = ErrorDialog("ValueError : bug", "Traceback…\nValueError: bug")
    assert dialog.text() == "Une erreur inattendue s'est produite."
    assert "ValueError : bug" in dialog.informativeText()
    assert "enregistrez votre projet" in dialog.informativeText()
    assert log_file in dialog.informativeText()
    assert dialog.detailedText().startswith("Traceback")
    dialog.copy_report()
    assert QApplication.clipboard().text() == "Traceback…\nValueError: bug"
    dialog.deleteLater()
