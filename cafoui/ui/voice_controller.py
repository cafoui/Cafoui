"""Kpanlingan à la voix : « Appuyer pour parler » (F2), réponse écrite et parlée.

Déroulement :

1. F2 (ou le bouton du ruban) ouvre le micro ; l'écoute s'arrête seule après
   un court silence, ou au second appui. Jamais d'écoute permanente.
2. Le son est transcrit en texte sur ce PC (Vosk, ou faster-whisper), dans un
   fil séparé pour ne pas figer la fenêtre.
3. Le texte passe par l'interpréteur local (``cafoui.voice.commands``) :
   l'ordre devient un plan Kpanlingan ordinaire, affiché dans le panneau.
   Phrase inconnue → elle est confiée à Kpanlingan en ligne s'il est configuré.
4. Toute action qui modifie ou supprime des données attend « oui » (« Tu confirmes ? »).
5. Chaque réponse est écrite dans le panneau ET dite à voix haute (Piper ou
   voix du système), si la voix est activée dans les Préférences.

Micro, bibliothèques ou modèles absents : message clair, rien ne plante.
"""

import os
import queue

from qgis.core import Qgis
from qgis.PyQt.QtCore import QObject, Qt, QThread, pyqtSignal
from qgis.PyQt.QtWidgets import QApplication

from cafoui.assistant import credentials
from cafoui.assistant.plan import FAILED
from cafoui.voice import commands
from cafoui.voice.audio import AudioUnavailable, Recorder
from cafoui.voice.settings import VoiceSettings
from cafoui.voice.stt import RecognizerUnavailable, create_recognizer
from cafoui.voice.tts import SpeakerUnavailable, create_speaker, speakable


class _TranscribeThread(QThread):
    """Transcrit un enregistrement sans bloquer l'interface."""

    def __init__(self, recognizer, audio: bytes, parent=None):
        super().__init__(parent)
        self.recognizer = recognizer
        self.audio = audio
        self.text = ""
        self.error = None

    def run(self) -> None:
        try:
            self.text = self.recognizer.transcribe(self.audio)
        except Exception as error:  # noqa: BLE001 - rapporté en français à l'utilisateur
            self.error = error


class SpeechWorker(QThread):
    """Dit les phrases une à une, dans son propre fil (pyttsx3 l'exige).

    La voix est créée au premier message ; si aucune voix n'est disponible,
    ``unavailable`` est émis une seule fois et les réponses restent écrites.
    """

    unavailable = pyqtSignal(str)

    def __init__(self, speaker_factory, parent=None):
        super().__init__(parent)
        self._factory = speaker_factory
        self._queue = queue.Queue()
        self._speaker = None
        self._failed = False
        self._voice = None

    def say(self, text: str, settings: VoiceSettings) -> None:
        self._queue.put((text, settings.voice, settings.volume, settings.rate))
        if not self.isRunning():
            self.start()

    def interrupt(self) -> None:
        """Vide la file et coupe la phrase en cours (avant d'écouter le micro)."""
        try:
            while True:
                self._queue.get_nowait()
        except queue.Empty:
            pass
        if self._speaker is not None:
            self._speaker.stop()

    def shutdown(self) -> None:
        self.interrupt()
        self._queue.put(None)
        self.wait(5000)

    def run(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            text, voice, volume, rate = item
            if self._failed:
                continue
            try:
                if self._speaker is None or voice != self._voice:
                    self._speaker = self._factory(voice)
                    self._voice = voice
                self._speaker.say(text, volume=volume, rate=rate)
            except SpeakerUnavailable as error:
                self._failed = True
                self.unavailable.emit(str(error))
            except Exception as error:  # noqa: BLE001 - haut-parleur absent, pilote…
                self._failed = True
                self.unavailable.emit(self.tr("La voix ne fonctionne pas : {0}").format(error))


class VoiceController(QObject):
    """Relie micro, reconnaissance, interpréteur, panneau Kpanlingan et voix."""

    listening_changed = pyqtSignal(bool)
    _audio_ready = pyqtSignal(bytes)          # émis depuis le fil du pilote audio

    def __init__(self, panel, project, notify=None, recognizer_factory=None,
                 speaker_factory=None, recorder_factory=None, parent=None):
        super().__init__(parent)
        self.panel = panel
        self.project = project
        self.notify = notify or (lambda text, level: None)
        self._recognizer_factory = recognizer_factory or create_recognizer
        self._recorder_factory = recorder_factory or Recorder
        self.settings = VoiceSettings.load()
        self.speech = SpeechWorker(speaker_factory or create_speaker, self)
        self.speech.unavailable.connect(self._on_speech_unavailable)
        self._recognizer = None
        self._recorder = None
        self._transcriber = None
        self.pending = None                   # ordre en attente de « oui »
        self._waiting_online = False
        self._voice_plan = None               # plan lancé à la voix (résultats dits)
        self.spoken = []                      # dernières phrases dites (utile aux tests)
        self._audio_ready.connect(self._on_audio)
        panel.plan_ready.connect(self._on_online_plan)
        panel.request_failed.connect(self._on_online_failed)
        panel.step_finished.connect(self._on_step_finished)

    # ------------------------------------------------------------------
    # Parler
    # ------------------------------------------------------------------
    def reload_settings(self) -> None:
        self.settings = VoiceSettings.load()

    def say(self, text: str, spoken: bool = True) -> None:
        """Répond par écrit et, si la voix est activée, à voix haute."""
        self.panel.show_voice_answer(text)
        self.spoken.append(text)
        del self.spoken[:-20]
        if spoken and self.settings.speech_enabled:
            self.speech.say(speakable(text), self.settings)

    def _on_speech_unavailable(self, message: str) -> None:
        self.notify(message, Qgis.MessageLevel.Warning)

    # ------------------------------------------------------------------
    # Écouter
    # ------------------------------------------------------------------
    def is_listening(self) -> bool:
        return self._recorder is not None

    def toggle_listening(self) -> bool:
        """F2 : commence à écouter, ou arrête l'écoute en cours."""
        if self.is_listening():
            self._recorder.stop()
            return False
        return self.start_listening()

    def start_listening(self) -> bool:
        if self._transcriber is not None and self._transcriber.isRunning():
            return False
        self.speech.interrupt()               # ne pas s'écouter soi-même
        try:
            if self._recognizer is None:
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    self._recognizer = self._recognizer_factory(self.settings.stt_engine)
                finally:
                    QApplication.restoreOverrideCursor()
            recorder = self._recorder_factory(self._audio_ready.emit)
            recorder.start()
        except (RecognizerUnavailable, AudioUnavailable) as error:
            self._report_unavailable(str(error))
            return False
        except Exception as error:  # noqa: BLE001 - modèle abîmé, pilote…
            self._report_unavailable(self.tr("La reconnaissance vocale ne démarre pas : {0}")
                                     .format(error))
            return False
        self._recorder = recorder
        self.panel.show()
        self.panel.raise_()
        self.panel.show_voice_answer(self.tr("Je t'écoute… (parle, puis fais une pause ; F2 "
                                             "pour arrêter)"))
        self.notify(self.tr("Kpanlingan t'écoute…"), Qgis.MessageLevel.Info)
        self.listening_changed.emit(True)
        return True

    def _report_unavailable(self, message: str) -> None:
        self.panel.show()
        self.panel.show_voice_answer(message)
        self.notify(message, Qgis.MessageLevel.Warning)
        self.listening_changed.emit(False)

    def _on_audio(self, audio: bytes) -> None:
        self._recorder = None
        self.listening_changed.emit(False)
        if not audio:
            self.say(self.tr("Je n'ai rien entendu. Appuie sur F2 et parle près du micro."))
            return
        self.panel.show_voice_answer(self.tr("Je réfléchis…"))
        self._transcriber = _TranscribeThread(self._recognizer, audio, self)
        self._transcriber.finished.connect(self._on_transcribed)
        self._transcriber.start()

    def _on_transcribed(self) -> None:
        thread, self._transcriber = self._transcriber, None
        if thread is None:
            return
        if thread.error is not None:
            self.say(self.tr("La reconnaissance vocale a échoué : {0}").format(thread.error))
            return
        if not thread.text:
            self.say(self.tr("Je n'ai pas compris. Peux-tu répéter ?"))
            return
        self.handle_text(thread.text)

    # ------------------------------------------------------------------
    # Comprendre et agir
    # ------------------------------------------------------------------
    def handle_text(self, text: str) -> None:
        """Traite une phrase transcrite (même chemin que si elle avait été écrite)."""
        self.panel.show()
        self.panel.show_voice_heard(text)
        order = commands.interpret(text, self.project)
        if self.pending is not None:
            pending, self.pending = self.pending, None
            if order.kind == commands.YES:
                self._execute(pending)
                return
            if order.kind == commands.NO:
                self.say(self.tr("D'accord, j'annule : rien n'a été modifié."))
                return
            # Autre phrase : l'ordre en attente est abandonné, on traite la nouvelle.
        if order.kind in (commands.YES, commands.NO):
            self.say(self.tr("Il n'y a rien à confirmer pour le moment."))
        elif order.kind == commands.PLAN:
            self.panel.show_plan(order.plan)
            if order.needs_confirmation:
                self.pending = order
                self.say(order.message)
            else:
                self.say(order.message)
                self._execute(order)
        elif order.kind == commands.REMOVE_LAYER:
            self.pending = order
            self.say(order.message)
        elif order.kind == commands.HELP:
            self.say(order.message)
        elif order.kind == commands.ERROR:
            self.say(order.message)
        elif self._online_available() and not self.panel.is_busy():
            self._waiting_online = True
            self.panel.request_edit.setPlainText(text)
            self.say(self.tr("Je ne connais pas cet ordre ; je demande à Kpanlingan en ligne."))
            if not self.panel.send_request():
                self._waiting_online = False
        else:
            self.say(order.message + " " + commands.help_message())

    @staticmethod
    def _online_available() -> bool:
        return credentials.has_saved_key() or bool(os.environ.get("ANTHROPIC_API_KEY"))

    def _execute(self, order) -> None:
        if order.kind == commands.REMOVE_LAYER:
            layer = self.project.mapLayer(order.layer_id)
            if layer is None:
                self.say(self.tr("Cette couche n'est plus dans la carte."))
                return
            if hasattr(layer, "isEditable") and layer.isEditable():
                self.say(self.tr("La couche « {0} » est en cours de modification : enregistre "
                                 "ou annule d'abord ses modifications.").format(layer.name()))
                return
            name = layer.name()
            self.project.removeMapLayer(order.layer_id)
            self.say(self.tr("La couche « {0} » a été retirée de la carte.").format(name))
            return
        if order.plan is not self.panel.plan:
            self.panel.show_plan(order.plan)
        self._voice_plan = order.plan
        self.panel.run_all()

    def _on_step_finished(self, number: int) -> None:
        """Résultat d'une étape d'un plan lancé à la voix : dit à voix haute."""
        plan = self.panel.plan
        if self._voice_plan is None or self._voice_plan is not plan:
            return
        if 1 <= number <= len(self.panel.step_widgets):
            text = self.panel.step_widgets[number - 1].state_label.text()
            if text:
                self.say(text)
        if plan.steps[number - 1].status == FAILED or self.panel._next_pending() is None:
            self._voice_plan = None

    def _on_online_plan(self, plan) -> None:
        if not self._waiting_online:
            return
        self._waiting_online = False
        if plan.is_executable():
            self.pending = commands.VoiceOrder(commands.PLAN, plan.message, plan=plan,
                                               needs_confirmation=True)
            self.say(self.tr("{0} Je lance ce plan ? Dis « oui » ou « non ».")
                     .format(plan.message))
        else:
            self.say(plan.message or self.tr("Kpanlingan n'a pas pu préparer de plan."))

    def _on_online_failed(self, text: str) -> None:
        if self._waiting_online:
            self._waiting_online = False
            self.say(text)

    def shutdown(self) -> None:
        if self._recorder is not None:
            self._recorder.on_done = lambda audio: None
            self._recorder.stop()
            self._recorder = None
        if self._transcriber is not None:
            self._transcriber.wait(10000)
        self.speech.shutdown()
