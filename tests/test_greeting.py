"""Tests de l'accueil au démarrage et des Préférences (tâche C)."""

import pytest
from qgis.core import QgsProject, QgsSettings
from qgis.PyQt import sip

from cafoui.ui.main_window import MainWindow
from cafoui.ui.preferences_dialog import PreferencesDialog
from cafoui.voice.greeting import greeting_message, salutation
from cafoui.voice.settings import PREFIX, VoiceSettings


@pytest.fixture(autouse=True)
def clean_voice_settings():
    """Les tests n'abîment pas les préférences réelles de l'utilisateur."""
    settings = QgsSettings()
    saved = {key: settings.value(PREFIX + key) for key in VoiceSettings().__dict__
             if settings.contains(PREFIX + key)}
    settings.remove(PREFIX.rstrip("/"))
    yield
    settings.remove(PREFIX.rstrip("/"))
    for key, value in saved.items():
        settings.setValue(PREFIX + key, value)


# ----------------------------------------------------------------------
# Message selon l'heure
# ----------------------------------------------------------------------
@pytest.mark.parametrize("hour, word", [
    (5, "Bonjour"), (8, "Bonjour"), (11, "Bonjour"),
    (12, "Bon après-midi"), (15, "Bon après-midi"), (17, "Bon après-midi"),
    (18, "Bonsoir"), (23, "Bonsoir"), (0, "Bonsoir"), (4, "Bonsoir"),
])
def test_salutation(hour, word):
    assert salutation(hour) == word


def test_greeting_message():
    assert greeting_message(20, "Noël") == (
        "Bonsoir Noël, bonne arrivée sur CGIS. Que veux-tu cartographier aujourd'hui ?")
    assert greeting_message(9, "") == (
        "Bonjour, bonne arrivée sur CGIS. Que veux-tu cartographier aujourd'hui ?")
    assert greeting_message(13, "  Awa   Kpossou ").startswith("Bon après-midi Awa Kpossou,")
    assert greeting_message(first_name="Noël").split(" ")[0] in ("Bonjour", "Bon", "Bonsoir")


# ----------------------------------------------------------------------
# Préférences enregistrées
# ----------------------------------------------------------------------
def test_settings_round_trip(qgis_app):
    default = VoiceSettings.load()
    assert default == VoiceSettings()          # rien d'enregistré : valeurs par défaut
    VoiceSettings(speech_enabled=False, greeting_enabled=True, spoken_greeting=False,
                  volume=35, rate=130, voice="piper:fr_FR-tom-medium", stt_engine="whisper",
                  first_name="Noël", first_name_asked=True).save()
    loaded = VoiceSettings.load()
    assert loaded.speech_enabled is False and loaded.spoken_greeting is False
    assert (loaded.volume, loaded.rate) == (35, 130)
    assert loaded.voice == "piper:fr_FR-tom-medium"
    assert loaded.stt_engine == "whisper"
    assert loaded.first_name == "Noël" and loaded.first_name_asked


def test_settings_are_bounded(qgis_app):
    settings = QgsSettings()
    settings.setValue(PREFIX + "volume", 250)
    settings.setValue(PREFIX + "rate", "abc")
    settings.setValue(PREFIX + "stt_engine", "inconnu")
    loaded = VoiceSettings.load()
    assert loaded.volume == 100 and loaded.rate == 100 and loaded.stt_engine == "vosk"


# ----------------------------------------------------------------------
# Fenêtre : accueil et dialogue
# ----------------------------------------------------------------------
class FakeSpeaker:
    said = []

    def say(self, text, volume=100, rate=100):
        FakeSpeaker.said.append(text)

    def stop(self):
        pass


@pytest.fixture
def window(qgis_app):
    win = MainWindow(QgsProject())
    FakeSpeaker.said = []
    win.voice.speech._factory = lambda voice: FakeSpeaker()
    yield win
    win.voice.shutdown()
    sip.delete(win)
    qgis_app.processEvents()


def wait_said(win, count=1):
    for _ in range(100):
        if len(FakeSpeaker.said) >= count:
            return
        win.voice.speech.wait(20)


def test_first_launch_asks_name_once(window):
    asked = []
    window.ask_first_name = lambda: asked.append(1) or "Noël"
    message = window.welcome(hour=20)
    assert message == "Bonsoir Noël, bonne arrivée sur CGIS. Que veux-tu cartographier aujourd'hui ?"
    assert asked == [1]
    settings = VoiceSettings.load()
    assert settings.first_name == "Noël" and settings.first_name_asked
    # Écrit (panneau Kpanlingan) et dit à voix haute.
    assert message in window.assistant_panel.voice_label.text()
    wait_said(window)
    assert FakeSpeaker.said and "Bonsoir Noël" in FakeSpeaker.said[0]
    # Lancement suivant : le prénom n'est plus demandé.
    assert window.welcome(hour=8).startswith("Bonjour Noël,")
    assert asked == [1]


def test_name_refused_still_welcomes(window):
    window.ask_first_name = lambda: ""
    assert window.welcome(hour=14).startswith("Bon après-midi, bonne arrivée")
    assert VoiceSettings.load().first_name_asked     # on ne redemande pas à chaque fois


def test_greeting_can_be_disabled_or_silent(window):
    VoiceSettings(greeting_enabled=False, first_name_asked=True).save()
    assert window.welcome(hour=9) == ""
    VoiceSettings(spoken_greeting=False, first_name="Awa", first_name_asked=True).save()
    assert window.welcome(hour=9).startswith("Bonjour Awa")
    window.voice.speech.wait(100)
    assert FakeSpeaker.said == []                     # écrit seulement


def test_preferences_dialog(qgis_app):
    tried = []
    dialog = PreferencesDialog(VoiceSettings(first_name="Noël"),
                               try_voice=lambda text, values: tried.append((text, values)),
                               voices=[("piper:fr_FR-siwis-medium", "Piper — Siwis (femme)"),
                                       ("system:fr", "Système — French")])
    assert dialog.name_edit.text() == "Noël"
    assert dialog.voice_combo.count() == 3            # Automatique + 2 voix
    dialog.name_edit.setText("  Awa ")
    dialog.speech_check.setChecked(False)
    dialog.spoken_greeting_check.setChecked(False)
    dialog.volume_slider.setValue(40)
    dialog.rate_slider.setValue(120)
    dialog.voice_combo.setCurrentIndex(2)
    dialog.engine_combo.setCurrentIndex(1)
    assert dialog.volume_label.text() == "40 %"
    dialog.try_voice()
    assert tried[0][0] == "Bonjour Awa, je suis Kpanlingan."
    assert tried[0][1].volume == 40 and tried[0][1].rate == 120
    dialog.accept()
    saved = VoiceSettings.load()
    assert saved.first_name == "Awa" and saved.speech_enabled is False
    assert saved.spoken_greeting is False
    assert (saved.volume, saved.rate) == (40, 120)
    assert saved.voice == "system:fr" and saved.stt_engine == "whisper"
    assert "download_models.py" in dialog.models_label.text() or "Vosk" in \
        dialog.models_label.text()


def test_preferences_keep_uninstalled_voice(qgis_app):
    dialog = PreferencesDialog(VoiceSettings(voice="piper:fr_FR-tom-medium"), voices=[])
    assert dialog.voice_combo.currentData() == "piper:fr_FR-tom-medium"
    assert "absente" in dialog.voice_combo.currentText()


def test_preferences_in_ribbon(window, monkeypatch):
    assert window.action_preferences.text() == "Préférences"
    monkeypatch.setattr(PreferencesDialog, "exec", lambda self: self.reject() or 0)
    assert window.open_preferences() is False
