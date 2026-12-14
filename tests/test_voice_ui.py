"""Tests de Kpanlingan à la voix dans la fenêtre (tâche B).

Micro, reconnaissance et voix sont simulés : on vérifie le chemin complet
« F2 → son → texte → ordre → exécution → réponse écrite et parlée ».
"""

import sys
from pathlib import Path

import pytest
from qgis.core import QgsProject
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QTimer

from cafoui.assistant.plan import DONE
from cafoui.core.layers import LoadedLayer
from cafoui.ui.main_window import MainWindow
from cafoui.voice import commands
from cafoui.voice.audio import AudioUnavailable
from cafoui.voice.tts import SpeakerUnavailable
from tests import data_factory as factory
from tests.test_assistant_ui import _wait, wait_steps


class FakeRecognizer:
    def __init__(self, text):
        self.text = text
        self.received = []

    def transcribe(self, audio):
        self.received.append(audio)
        return self.text


class FakeRecorder:
    """Micro simulé : « entend » un peu de son juste après le démarrage."""

    def __init__(self, on_done):
        self.on_done = on_done

    def start(self):
        QTimer.singleShot(0, lambda: self.on_done(b"\x10\x00" * 1600))

    def stop(self):
        pass


class FakeSpeaker:
    said = []

    def say(self, text, volume=100, rate=100):
        FakeSpeaker.said.append((text, volume, rate))

    def stop(self):
        pass


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    win.show()
    win.add_loaded_layers([LoadedLayer(factory.memory_parcels())])
    win.add_loaded_layers([LoadedLayer(factory.memory_points(crs_authid="EPSG:32631",
                                                             name="écoles"))])
    FakeSpeaker.said = []
    win.voice.speech._factory = lambda voice: FakeSpeaker()
    win.voice.settings.speech_enabled = True
    qgis_app.processEvents()
    yield win
    win.ask_lose_temporary = lambda layers: True
    win.assistant_panel.shutdown()
    win.voice.shutdown()
    sip.delete(win)
    qgis_app.processEvents()


def use_fake_voice(win, text):
    recognizer = FakeRecognizer(text)
    win.voice._recognizer = None
    win.voice._recognizer_factory = lambda engine: recognizer
    win.voice._recorder_factory = FakeRecorder
    return recognizer


def wait_heard(win, qgis_app):
    """Attend la transcription (fil séparé) puis l'exécution du plan."""
    for _ in range(50):
        qgis_app.processEvents()
        if win.voice._transcriber is None and not win.voice.is_listening():
            break
        if win.voice._transcriber is not None:
            win.voice._transcriber.wait(200)
    qgis_app.processEvents()
    wait_steps(win.assistant_panel)


def wait_speech(win, count=1):
    for _ in range(50):
        if len(FakeSpeaker.said) >= count:
            return
        win.voice.speech.wait(20)
        _wait([], lambda: False, timeout_ms=20)


def test_talk_action(window):
    action = window.action_talk
    assert action.text() == "Appuyer pour parler"
    assert action.shortcut().toString() == "F2"
    assert action.isCheckable() and not action.isChecked()


def test_push_to_talk_zoom_on_commune(window, qgis_app):
    recognizer = use_fake_voice(window, "Zoome sur Cotonou")
    window.action_talk.trigger()                        # comme un appui sur F2
    wait_heard(window, qgis_app)
    assert recognizer.received                           # le son a bien été transcrit
    plan = window.assistant_panel.plan
    assert [step.operation for step in plan.steps] == ["commune", "zoom"]
    assert all(step.status == DONE for step in plan.steps)
    assert window.project.mapLayersByName("Commune de Cotonou")
    assert not window.action_talk.isChecked()            # l'écoute est terminée
    # Réponse écrite…
    assert "Cotonou" in window.assistant_panel.voice_label.text()
    assert "Zoome sur Cotonou" in window.assistant_panel.voice_label.text()
    # … et dite à voix haute.
    wait_speech(window)
    assert FakeSpeaker.said and "Cotonou" in FakeSpeaker.said[0][0]
    assert "«" not in FakeSpeaker.said[0][0]


def test_buffer_by_voice(window, qgis_app):
    window.voice.handle_text("Fais un tampon de cinq cents mètres autour des écoles")
    wait_steps(window.assistant_panel)
    plan = window.assistant_panel.plan
    assert plan.steps[0].operation == "buffer"
    assert plan.steps[0].arguments["distance"] == 500
    assert plan.steps[0].status == DONE
    assert any("Tampon" in layer.name() or "tampon" in layer.name()
               for layer in window.project.mapLayers().values())
    for layer in list(window.project.mapLayers().values()):
        if layer.name() not in ("parcelles", "écoles"):
            window.project.removeMapLayer(layer.id())


def test_export_map_pdf_by_voice(window, qgis_app, tmp_path):
    target = tmp_path / "carte.pdf"
    window.assistant_panel.ask_path = lambda kind, suggested: str(target)
    window.voice.handle_text("Exporte la carte en PDF")
    wait_steps(window.assistant_panel)
    assert window.assistant_panel.plan.steps[0].status == DONE
    assert target.is_file() and target.stat().st_size > 0


def test_remove_layer_asks_confirmation(window):
    voice = window.voice
    voice.handle_text("Supprime la couche des écoles")
    assert voice.pending is not None
    assert "Tu confirmes ?" in voice.spoken[-1]
    assert window.project.mapLayersByName("écoles")       # rien n'est fait avant « oui »
    voice.handle_text("non")
    assert voice.pending is None
    assert window.project.mapLayersByName("écoles")
    assert "annule" in voice.spoken[-1]
    voice.handle_text("supprime la couche des écoles")
    voice.handle_text("oui")
    assert not window.project.mapLayersByName("écoles")
    assert "retirée" in voice.spoken[-1]


def test_repair_asks_confirmation(window):
    voice = window.voice
    voice.handle_text("Répare la couche des parcelles")
    assert voice.pending is not None
    assert window.assistant_panel.plan.steps[0].status == "pending"
    voice.handle_text("Zoome sur les parcelles")        # autre ordre : la réparation est abandonnée
    assert voice.pending is None
    assert window.assistant_panel.plan.steps[0].operation == "zoom"


def test_unknown_phrase_without_assistant_key(window, monkeypatch):
    monkeypatch.setattr(type(window.voice), "_online_available", staticmethod(lambda: False))
    window.voice.handle_text("chante-moi une chanson")
    assert not window.assistant_panel.is_busy()
    assert "Ouvre la couche des communes" in window.voice.spoken[-1]   # exemples proposés
    window.voice.handle_text("oui")
    assert "rien à confirmer" in window.voice.spoken[-1]


def test_missing_recognition_model_is_reported(window, monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "vosk", None)
    messages = []
    window.voice.notify = lambda text, level: messages.append(text)
    window.voice._recognizer = None
    window.action_talk.trigger()
    assert not window.voice.is_listening()
    assert not window.action_talk.isChecked()
    assert messages and "Vosk" in messages[0]
    assert "Vosk" in window.assistant_panel.voice_label.text()


def test_missing_microphone_is_reported(window):
    def no_microphone(on_done):
        class Recorder:
            def start(self):
                raise AudioUnavailable("Aucun micro n'est branché ou activé sur ce PC.")
        return Recorder()
    window.voice._recognizer_factory = lambda engine: FakeRecognizer("")
    window.voice._recognizer = None
    window.voice._recorder_factory = no_microphone
    assert window.voice.toggle_listening() is False
    assert "micro" in window.assistant_panel.voice_label.text()


def test_silence_is_reported(window, qgis_app):
    class SilentRecorder(FakeRecorder):
        def start(self):
            QTimer.singleShot(0, lambda: self.on_done(b""))
    use_fake_voice(window, "")
    window.voice._recorder_factory = SilentRecorder
    window.toggle_voice()
    wait_heard(window, qgis_app)
    assert "rien entendu" in window.voice.spoken[-1]


def test_no_voice_means_written_answers_only(window):
    def no_voice(voice):
        raise SpeakerUnavailable("Aucune voix n'est disponible.")
    messages = []
    window.voice.notify = lambda text, level: messages.append(text)
    window.voice.speech._factory = no_voice
    window.voice.handle_text("aide")
    for _ in range(50):
        if messages:
            break
        _wait([window.voice.speech.unavailable], lambda: bool(messages), timeout_ms=100)
    assert messages == ["Aucune voix n'est disponible."]
    assert commands.help_message() in window.assistant_panel.voice_label.text()


def test_speech_can_be_disabled(window):
    window.voice.settings.speech_enabled = False
    window.voice.handle_text("aide")
    assert window.voice.spoken                        # réponse écrite
    assert not window.voice.speech.isRunning() or not FakeSpeaker.said


def test_guide_mentions_voice():
    root = Path(__file__).resolve().parents[1]
    guide = (root / "cafoui" / "resources" / "help" / "guide_fr.html").read_text("utf-8")
    assert "F2" in guide and "download_models.py" in guide


def test_shortcuts_work_from_any_ribbon_tab(window, qgis_app):
    """F2 (parler) et Ctrl+K marchent même si l'onglet Kpanlingan n'est pas affiché ;
    dans la liste des couches, F2 garde son sens habituel : renommer."""
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtTest import QTest
    from qgis.PyQt.QtWidgets import QApplication

    calls = []
    window.voice.toggle_listening = lambda: calls.append(1) or False
    QApplication.setActiveWindow(window)
    window.canvas.setFocus()
    qgis_app.processEvents()
    QTest.keyClick(window.canvas, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    assert window.assistant_panel.isVisible()
    QTest.keyClick(window.canvas, Qt.Key.Key_F2)
    assert calls == [1]
    view = window.layers_panel.view
    view.setFocus()
    view.setCurrentIndex(view.model().index(0, 0))
    QTest.keyClick(view, Qt.Key.Key_F2)
    assert calls == [1]
    assert view.state() == view.State.EditingState
    QTest.keyClick(view.focusWidget() or view, Qt.Key.Key_Escape)
