"""Préférences de Kpanlingan : prénom, voix, accueil, volume, vitesse, reconnaissance.

Tout est enregistré dans les réglages (QSettings) : rien ne part sur Internet.
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QVBoxLayout,
)

from cafoui.voice import models
from cafoui.voice.settings import MAX_RATE, MIN_RATE, VoiceSettings
from cafoui.voice.tts import available_voices


class PreferencesDialog(QDialog):
    """Réglages de la voix et de l'accueil.

    ``try_voice(texte, réglages)`` est appelé par « Essayer la voix » (fourni par
    la fenêtre principale) ; ``voices`` remplace la liste des voix (tests).
    """

    def __init__(self, settings: VoiceSettings, try_voice=None, voices=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Préférences"))
        self.settings = settings
        self._try_voice = try_voice
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.name_edit = QLineEdit(settings.first_name, self)
        self.name_edit.setPlaceholderText(self.tr("ex. Noël"))
        form.addRow(self.tr("Ton prénom :"), self.name_edit)
        layout.addLayout(form)

        welcome = QGroupBox(self.tr("Accueil au démarrage"), self)
        welcome_layout = QVBoxLayout(welcome)
        self.greeting_check = QCheckBox(self.tr("Souhaiter la bienvenue à l'ouverture"), welcome)
        self.greeting_check.setChecked(settings.greeting_enabled)
        self.spoken_greeting_check = QCheckBox(self.tr("Dire la bienvenue à voix haute"), welcome)
        self.spoken_greeting_check.setChecked(settings.spoken_greeting)
        welcome_layout.addWidget(self.greeting_check)
        welcome_layout.addWidget(self.spoken_greeting_check)
        layout.addWidget(welcome)

        voice = QGroupBox(self.tr("Voix de Kpanlingan"), self)
        voice_form = QFormLayout(voice)
        self.speech_check = QCheckBox(self.tr("Kpanlingan répond à voix haute"), voice)
        self.speech_check.setChecked(settings.speech_enabled)
        voice_form.addRow(self.speech_check)
        self.voice_combo = QComboBox(voice)
        self.voice_combo.addItem(self.tr("Automatique (meilleure voix installée)"), "")
        for code, label in (available_voices() if voices is None else voices):
            self.voice_combo.addItem(label, code)
        index = self.voice_combo.findData(settings.voice)
        if index < 0 and settings.voice:          # voix enregistrée mais désinstallée
            self.voice_combo.addItem(self.tr("{0} (absente)").format(settings.voice),
                                     settings.voice)
            index = self.voice_combo.count() - 1
        self.voice_combo.setCurrentIndex(max(0, index))
        voice_form.addRow(self.tr("Voix :"), self.voice_combo)
        self.volume_slider, self.volume_label = self._slider(0, 100, settings.volume, "%")
        voice_form.addRow(self.tr("Volume :"), self._row(self.volume_slider, self.volume_label))
        self.rate_slider, self.rate_label = self._slider(MIN_RATE, MAX_RATE, settings.rate, "%")
        voice_form.addRow(self.tr("Vitesse :"), self._row(self.rate_slider, self.rate_label))
        self.try_button = QPushButton(self.tr("Essayer la voix"), voice)
        self.try_button.clicked.connect(self.try_voice)
        self.try_button.setEnabled(try_voice is not None)
        voice_form.addRow(self.try_button)
        layout.addWidget(voice)

        listening = QGroupBox(self.tr("Reconnaissance vocale (F2)"), self)
        listening_form = QFormLayout(listening)
        self.engine_combo = QComboBox(listening)
        self.engine_combo.addItem(self.tr("Vosk : rapide et léger (recommandé)"), "vosk")
        self.engine_combo.addItem(self.tr("Whisper : plus précis, plus lourd"), "whisper")
        self.engine_combo.setCurrentIndex(max(0, self.engine_combo.findData(settings.stt_engine)))
        listening_form.addRow(self.tr("Moteur :"), self.engine_combo)
        self.models_label = QLabel(self._models_text(), listening)
        self.models_label.setWordWrap(True)
        self.models_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.models_label.setStyleSheet("color: #606060;")
        listening_form.addRow(self.models_label)
        layout.addWidget(listening)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _slider(self, low, high, value, unit):
        slider = QSlider(Qt.Orientation.Horizontal, self)
        slider.setRange(low, high)
        slider.setSingleStep(5)
        slider.setPageStep(10)
        slider.setValue(value)
        label = QLabel(f"{value} {unit}", self)
        label.setMinimumWidth(48)
        slider.valueChanged.connect(lambda v: label.setText(f"{v} {unit}"))
        return slider, label

    @staticmethod
    def _row(*widgets):
        row = QHBoxLayout()
        for widget in widgets:
            row.addWidget(widget)
        return row

    def _models_text(self) -> str:
        directory = models.models_dir()
        vosk = models.vosk_model_path()
        voices = models.piper_voices()
        lines = [self.tr("Modèles : {0}").format(directory),
                 self.tr("Vosk : {0}").format(self.tr("installé") if vosk else self.tr("absent")),
                 self.tr("Voix Piper : {0}").format(
                     ", ".join(key for key, _ in voices) if voices else self.tr("aucune"))]
        if not vosk or not voices:
            lines.append(self.tr("Pour les installer : python scripts/download_models.py"))
        return "\n".join(lines)

    def values(self) -> VoiceSettings:
        """Réglages tels qu'ils sont dans le dialogue (sans les enregistrer)."""
        return VoiceSettings(
            speech_enabled=self.speech_check.isChecked(),
            greeting_enabled=self.greeting_check.isChecked(),
            spoken_greeting=self.spoken_greeting_check.isChecked(),
            volume=self.volume_slider.value(),
            rate=self.rate_slider.value(),
            voice=self.voice_combo.currentData() or "",
            stt_engine=self.engine_combo.currentData() or "vosk",
            first_name=" ".join(self.name_edit.text().split()),
            first_name_asked=True,
        )

    def try_voice(self) -> None:
        if self._try_voice is not None:
            values = self.values()
            name = values.first_name
            text = self.tr("Bonjour {0}, je suis Kpanlingan.").format(name) if name else \
                self.tr("Bonjour, je suis Kpanlingan.")
            self._try_voice(text, values)

    def accept(self) -> None:
        self.settings = self.values()
        self.settings.save()
        super().accept()
