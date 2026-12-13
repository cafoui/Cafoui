"""Panneau « Kpanlingan » : demande en français, plan proposé, exécution contrôlée.

Déroulement :

1. l'utilisateur écrit sa demande et clique sur « Préparer le plan » ;
2. la demande part vers l'IA dans un fil secondaire (l'interface reste
   fluide) ; Cafoui vérifie le plan reçu (une correction possible par l'IA) ;
3. le plan s'affiche, étape par étape, en français. **Rien n'est exécuté sans
   un clic** : « Exécuter » sur une étape, ou « Tout exécuter » ;
4. « Modifier » ouvre l'outil habituel (panneau Géotraitement) déjà rempli ;
   son résultat est repris dans le plan.
"""

import os

from qgis.core import Qgis, QgsSettings
from qgis.PyQt.QtCore import Qt, QThread, pyqtSignal
from qgis.PyQt.QtGui import QKeySequence
from qgis.PyQt.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QShortcut,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from cafoui.assistant import credentials
from cafoui.assistant.client import (
    AnthropicTransport,
    AssistantError,
    AssistantUnavailable,
    Conversation,
)
from cafoui.assistant.executor import (
    StepCancelled,
    StepError,
    execute_step,
    finish_job,
    step_job,
    tool_values,
)
from cafoui.assistant.plan import (
    DONE,
    FAILED,
    GEOPROCESSING_OPERATIONS,
    PENDING,
    RUNNING,
    SKIPPED,
    describe_step,
)
from cafoui.core.formatting import format_value
from cafoui.ui.geoprocessing_runner import JobRunner
from cafoui.ui.icons import icon

LAST_DIRECTORY_KEY = "cafoui/assistant/last_dir"
HANDED_OFF = "handed_off"  # étape confiée au panneau Géotraitement
_ORPHAN_THREADS = []

_STATUS_STYLE = {
    PENDING: ("", "#505050"),
    RUNNING: ("⏳", "#505050"),
    DONE: ("✔", "#1b6b3a"),
    FAILED: ("✖", "#b00020"),
    SKIPPED: ("—", "#808080"),
    HANDED_OFF: ("✎", "#505050"),
}


class _ExchangeThread(QThread):
    """Appel réseau dans un fil secondaire : l'interface ne se fige pas."""

    def __init__(self, conversation, parent=None):
        super().__init__(parent)
        self.conversation = conversation
        self.error = None

    def run(self):
        self.error = None
        try:
            self.conversation.exchange()
        except Exception as error:  # transmis au fil principal
            self.error = error


class StepWidget(QFrame):
    """Une étape du plan : description, explication, état et boutons."""

    def __init__(self, step, parent=None):
        super().__init__(parent)
        self.step = step
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        self.title_label = QLabel(self)
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)
        self.explanation_label = QLabel(step.explanation, self)
        self.explanation_label.setWordWrap(True)
        self.explanation_label.setStyleSheet("color: #606060;")
        self.explanation_label.setVisible(bool(step.explanation))
        layout.addWidget(self.explanation_label)
        self.state_label = QLabel(self)
        self.state_label.setWordWrap(True)
        layout.addWidget(self.state_label)
        self.buttons_row = QWidget(self)
        buttons = QHBoxLayout(self.buttons_row)
        buttons.setContentsMargins(0, 0, 0, 0)
        self.run_button = QPushButton(icon("run"), self.tr("Exécuter"), self)
        self.edit_button = QPushButton(self.tr("Modifier"), self)
        self.edit_button.setToolTip(self.tr("Ouvrir l'outil, déjà rempli, pour ajuster "
                                            "les paramètres avant d'exécuter"))
        self.remove_button = QPushButton(self.tr("Retirer"), self)
        buttons.addWidget(self.run_button)
        buttons.addWidget(self.edit_button)
        buttons.addWidget(self.remove_button)
        buttons.addStretch(1)
        layout.addWidget(self.buttons_row)
        self.edit_button.setVisible(step.operation in GEOPROCESSING_OPERATIONS
                                    or step.operation == "statistics")
        self.refresh()

    def refresh(self, message: str = None) -> None:
        step = self.step
        symbol, color = _STATUS_STYLE.get(step.status, ("", "#505050"))
        self.title_label.setText(f"<b>{step.number}.</b> {describe_step(step)}")
        if step.error:
            text, color = "✖ " + step.error, "#b00020"
        elif message is not None:
            text = f"{symbol} {message}".strip()
        else:
            text = {
                RUNNING: self.tr("⏳ En cours…"),
                SKIPPED: self.tr("— Retirée du plan"),
                HANDED_OFF: self.tr("✎ Ouverte dans le panneau Géotraitement : "
                                    "son résultat sera repris ici."),
            }.get(step.status, self.state_label.text() if step.status != PENDING else "")
        self.state_label.setText(text)
        self.state_label.setStyleSheet(f"color: {color};")
        self.state_label.setVisible(bool(text))
        can_run = not step.error and step.status in (PENDING, FAILED, HANDED_OFF)
        self.run_button.setEnabled(can_run)
        self.edit_button.setEnabled(can_run)
        self.remove_button.setEnabled(step.status in (PENDING, FAILED, HANDED_OFF))
        self.buttons_row.setVisible(step.status not in (DONE, SKIPPED))


class AssistantPanel(QDockWidget):
    """Panneau de l'assistant Kpanlingan."""

    message = pyqtSignal(str, object)          # texte, niveau Qgis.MessageLevel
    zoom_requested = pyqtSignal(object)        # couche
    open_tool_requested = pyqtSignal(str, dict, bool)  # outil, valeurs, entités sélectionnées
    plan_ready = pyqtSignal(object)
    request_failed = pyqtSignal(str)
    step_finished = pyqtSignal(int)

    def __init__(self, project, transport_factory=None, parent=None):
        super().__init__(parent)
        self.setObjectName("AssistantPanel")
        self.setWindowTitle(self.tr("Kpanlingan"))
        self.project = project
        self._transport_factory = transport_factory or self._create_transport
        self.conversation = Conversation(self._transport_factory)
        self.plan = None
        self.outputs = {}
        self.step_widgets = []
        self._running_all = False
        self._current_step = None
        self._handed_off = None
        self.runner = JobRunner(project, self)
        self.runner.finished.connect(self._on_job_finished)
        self.runner.failed.connect(self._on_job_failed)
        self._thread = _ExchangeThread(self.conversation, self)
        self._thread.finished.connect(self._on_exchange_done)
        self._build_ui()

    # ------------------------------------------------------------------
    # Interface
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        content = QWidget(self)
        layout = QVBoxLayout(content)

        intro = QLabel(self.tr(
            "Décrivez en français l'analyse à faire. Kpanlingan propose un plan ; "
            "rien n'est exécuté sans votre accord."), content)
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.request_edit = QPlainTextEdit(content)
        self.request_edit.setPlaceholderText(self.tr(
            "ex. Fais un tampon de 500 m autour des écoles et garde seulement ce qui "
            "est dans la commune d'Abomey, puis donne la superficie totale."))
        self.request_edit.setMaximumHeight(70)
        layout.addWidget(self.request_edit)
        shortcut = QShortcut(QKeySequence("Ctrl+Return"), self.request_edit)
        shortcut.activated.connect(self.send_request)

        buttons = QHBoxLayout()
        self.send_button = QPushButton(self.tr("Préparer le plan"), content)
        self.send_button.setToolTip(self.tr("Envoyer la demande (Ctrl+Entrée)"))
        self.send_button.clicked.connect(self.send_request)
        self.new_button = QPushButton(self.tr("Nouvelle conversation"), content)
        self.new_button.clicked.connect(self.reset)
        self.settings_button = QPushButton(self.tr("Réglages…"), content)
        self.settings_button.clicked.connect(self.open_settings)
        buttons.addWidget(self.send_button)
        buttons.addWidget(self.new_button)
        buttons.addStretch(1)
        buttons.addWidget(self.settings_button)
        layout.addLayout(buttons)

        self.busy_bar = QProgressBar(content)
        self.busy_bar.setRange(0, 0)  # animation « en cours »
        self.busy_bar.setMaximumHeight(8)
        self.busy_bar.setTextVisible(False)
        self.busy_bar.hide()
        layout.addWidget(self.busy_bar)

        self.status_label = QLabel(content)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self.message_label = QLabel(content)
        self.message_label.setWordWrap(True)
        self.message_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.message_label)

        # Échange vocal (F2) : ce qui a été entendu et ce que Kpanlingan répond.
        self.voice_label = QLabel(content)
        self.voice_label.setObjectName("voiceLabel")
        self.voice_label.setWordWrap(True)
        self.voice_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.voice_label.setStyleSheet(
            "background: #eef6f0; border: 1px solid #cfe5d6; border-radius: 4px; padding: 4px;")
        self.voice_label.hide()
        layout.addWidget(self.voice_label)
        self._voice_heard = ""

        self.steps_container = QWidget(content)
        self.steps_layout = QVBoxLayout(self.steps_container)
        self.steps_layout.setContentsMargins(0, 0, 0, 0)
        self.steps_layout.addStretch(1)
        layout.addWidget(self.steps_container)

        self.run_all_button = QPushButton(icon("run"), self.tr("Tout exécuter"),
                                          content)
        self.run_all_button.setToolTip(self.tr(
            "Exécuter les étapes restantes dans l'ordre ; arrêt à la première erreur"))
        self.run_all_button.clicked.connect(self.run_all)
        self.run_all_button.hide()
        layout.addWidget(self.run_all_button)

        self.result_table = QTableWidget(content)
        self.result_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.result_table.verticalHeader().hide()
        self.result_table.horizontalHeader().setStretchLastSection(True)
        self.result_table.setMaximumHeight(200)
        self.result_table.hide()
        layout.addWidget(self.result_table)
        self.copy_button = QPushButton(icon("copy"), self.tr("Copier le tableau"),
                                       content)
        self.copy_button.clicked.connect(self.copy_table)
        self.copy_button.hide()
        layout.addWidget(self.copy_button)

        privacy = QLabel(self.tr(
            "Nécessite Internet. Seule la description du projet (noms des couches et des "
            "champs, types, nombres d'entités) est envoyée : aucune donnée géographique "
            "ni valeur attributaire ne quitte cet ordinateur."), content)
        privacy.setWordWrap(True)
        privacy.setStyleSheet("color: #707070; font-size: 8pt;")
        layout.addWidget(privacy)
        layout.addStretch(1)
        # Tout le panneau défile si la colonne est trop basse pour le plan.
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        self.setWidget(scroll)

    # ------------------------------------------------------------------
    # Échange vocal
    # ------------------------------------------------------------------
    def show_voice_heard(self, text: str) -> None:
        """Affiche la phrase entendue au micro."""
        self._voice_heard = text
        self.voice_label.setText(self.tr("🎤 Tu as dit : « {0} »").format(text))
        self.voice_label.show()

    def show_voice_answer(self, text: str) -> None:
        """Affiche la réponse de Kpanlingan (elle est aussi dite à voix haute)."""
        lines = []
        if self._voice_heard:
            lines.append(self.tr("🎤 Tu as dit : « {0} »").format(self._voice_heard))
        lines.append(self.tr("🔊 Kpanlingan : {0}").format(text))
        self.voice_label.setText("\n".join(lines))
        self.voice_label.show()

    def _set_status(self, text: str, color: str = "#505050") -> None:
        self.status_label.setText(text)
        self.status_label.setStyleSheet(f"color: {color};")

    def _set_busy(self, busy: bool) -> None:
        self.busy_bar.setVisible(busy)
        self.send_button.setEnabled(not busy)
        self.new_button.setEnabled(not busy)

    def is_busy(self) -> bool:
        return self._thread.isRunning() or self.runner.is_running()

    # ------------------------------------------------------------------
    # Clé et réglages
    # ------------------------------------------------------------------
    @staticmethod
    def _create_transport():
        try:
            key = credentials.load_api_key()
        except credentials.CredentialsError as error:
            raise AssistantUnavailable(str(error)) from None
        return AnthropicTransport(api_key=key or None)

    def ask_master_password(self) -> str:
        """Demande le mot de passe principal (chaîne vide : annulé)."""
        password, accepted = QInputDialog.getText(
            self, self.tr("Kpanlingan"),
            self.tr("Mot de passe principal (il protège votre clé API sur ce PC) :"),
            QLineEdit.EchoMode.Password)
        return password if accepted else ""

    def _ensure_unlocked(self) -> bool:
        if not credentials.has_saved_key() or credentials.is_unlocked():
            return True
        password = self.ask_master_password()
        if not password:
            return False
        if not credentials.unlock(password):
            self._set_status(self.tr("✖ Mot de passe principal incorrect."), "#b00020")
            return False
        return True

    def open_settings(self) -> None:
        dialog = AssistantSettingsDialog(self)
        dialog.exec()
        if dialog.changed:
            self.conversation._transport = None  # nouvelle clé au prochain appel

    # ------------------------------------------------------------------
    # Demande → plan
    # ------------------------------------------------------------------
    def reset(self) -> None:
        """Nouvelle conversation : oublie l'historique et le plan."""
        if self.is_busy():
            return
        self.conversation.reset()
        self.show_plan(None)
        self._set_status("")
        self.request_edit.clear()

    def clear_plan(self) -> None:
        """Projet fermé ou changé : le plan et la conversation ne valent plus."""
        if self.runner.is_running():
            self.runner.cancel()
        self.conversation.reset()
        self.show_plan(None)
        self._set_status("")

    def shutdown(self) -> None:
        """Fermeture de Cafoui : attend brièvement la fin d'un appel en cours."""
        if self.runner.is_running():
            self.runner.cancel()
        if self._thread.isRunning():
            self._thread.finished.disconnect(self._on_exchange_done)
            if not self._thread.wait(5000):
                # L'appel réseau traîne : on garde le fil en vie jusqu'à la sortie
                # (détruire un QThread actif ferait planter l'application).
                self._thread.setParent(None)
                _ORPHAN_THREADS.append(self._thread)

    def send_request(self) -> bool:
        if self.is_busy():
            return False
        if not self._ensure_unlocked():
            return False
        try:
            self.conversation.start(self.request_edit.toPlainText(), self.project)
        except AssistantError as error:
            self._set_status("✖ " + str(error), "#b00020")
            return False
        self._set_status(self.tr("Kpanlingan prépare un plan…"))
        self._set_busy(True)
        self._thread.start()
        return True

    def _on_exchange_done(self) -> None:
        error = self._thread.error
        if error is not None:
            self._set_busy(False)
            text = str(error) if isinstance(error, AssistantError) else \
                self.tr("Erreur inattendue : {0}").format(error)
            self._set_status("✖ " + text, "#b00020")
            self.request_failed.emit(text)
            return
        try:
            plan = self.conversation.finish(self.project)
        except AssistantError as error:
            self._set_busy(False)
            self._set_status("✖ " + str(error), "#b00020")
            self.request_failed.emit(str(error))
            return
        if plan is None:  # une étape était fausse : l'IA corrige son plan
            self._set_status(self.tr("Kpanlingan vérifie et corrige son plan…"))
            self._thread.start()
            return
        self._set_busy(False)
        self.request_edit.clear()
        self.show_plan(plan)
        self.plan_ready.emit(plan)

    def show_plan(self, plan) -> None:
        self.plan = plan
        self.outputs = {}
        self._running_all = False
        self._handed_off = None
        for widget in self.step_widgets:
            widget.setParent(None)
            widget.deleteLater()
        self.step_widgets = []
        self.result_table.hide()
        self.copy_button.hide()
        if plan is None:
            self.message_label.clear()
            self.run_all_button.hide()
            return
        if plan.kind == "question":
            self.message_label.setText(self.tr("❓ {0}").format(plan.message))
            self._set_status(self.tr("Répondez dans la zone de texte, puis « Préparer le plan »."))
        elif plan.kind == "impossible":
            self.message_label.setText(plan.message)
            self._set_status(self.tr("Kpanlingan ne peut pas faire cette analyse avec les "
                                     "outils de CGIS."), "#8a5300")
        else:
            self.message_label.setText(plan.message)
            if plan.errors():
                self._set_status(self.tr("⚠ Certaines étapes sont incorrectes : reformulez la "
                                         "demande ou exécutez les autres."), "#8a5300")
            else:
                self._set_status(self.tr("Relisez le plan, puis exécutez les étapes."))
        for step in plan.steps:
            widget = StepWidget(step, self.steps_container)
            widget.run_button.clicked.connect(lambda _c=False, n=step.number: self.run_step(n))
            widget.edit_button.clicked.connect(lambda _c=False, n=step.number: self.edit_step(n))
            widget.remove_button.clicked.connect(
                lambda _c=False, n=step.number: self.remove_step(n))
            self.steps_layout.insertWidget(self.steps_layout.count() - 1, widget)
            self.step_widgets.append(widget)
        self._update_run_all()

    def _update_run_all(self) -> None:
        pending = self._next_pending() is not None
        self.run_all_button.setVisible(bool(self.plan and self.plan.steps))
        self.run_all_button.setEnabled(pending and not self.runner.is_running())

    def _next_pending(self):
        if self.plan is None:
            return None
        for step in self.plan.steps:
            if step.status == PENDING and not step.error:
                return step
        return None

    # ------------------------------------------------------------------
    # Exécution
    # ------------------------------------------------------------------
    def ask_path(self, kind: str, suggested: str) -> str:
        """Demande où enregistrer un fichier (``kind`` : pdf, png, gpkg…)."""
        filters = {
            "pdf": self.tr("Document PDF (*.pdf)"),
            "png": self.tr("Image PNG (*.png)"),
            "gpkg": self.tr("GeoPackage (*.gpkg)"),
            "shp": self.tr("Shapefile (*.shp)"),
            "geojson": self.tr("GeoJSON (*.geojson)"),
            "gpx": self.tr("GPS (*.gpx)"),
            "kml": self.tr("KML (*.kml)"),
            "tif": self.tr("GeoTIFF (*.tif)"),
        }
        directory = QgsSettings().value(LAST_DIRECTORY_KEY, os.path.expanduser("~"))
        path, _ = QFileDialog.getSaveFileName(
            self, self.tr("Enregistrer"), os.path.join(directory, f"{suggested}.{kind}"),
            filters.get(kind, "*"))
        if path:
            QgsSettings().setValue(LAST_DIRECTORY_KEY, os.path.dirname(path))
        return path

    def _widget(self, number: int) -> StepWidget:
        return self.step_widgets[number - 1]

    def run_all(self) -> None:
        self._running_all = True
        self._run_next()

    def _run_next(self) -> None:
        step = self._next_pending()
        if step is None:
            self._running_all = False
            self._update_run_all()
            return
        self.run_step(step.number)

    def run_step(self, number: int) -> bool:
        """Exécute l'étape ``number`` ; les géotraitements tournent en arrière-plan."""
        if self.plan is None or self.runner.is_running():
            return False
        step = self.plan.steps[number - 1]
        if step.error or step.status not in (PENDING, FAILED, HANDED_OFF):
            return False
        if self._handed_off == number:
            self._handed_off = None
        step.status = RUNNING
        self._current_step = step
        self._widget(number).refresh()
        self._update_run_all()
        try:
            job = step_job(step, self.project, self.outputs)
            if job is not None:
                self.runner.start(job)
                return True
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                result = execute_step(step, self.project, self.outputs, self.ask_path)
            finally:
                QApplication.restoreOverrideCursor()
        except StepCancelled:
            step.status = PENDING
            self._running_all = False
            self._widget(number).refresh(self.tr("Annulée : aucun fichier choisi."))
            self._update_run_all()
            return False
        except StepError as error:
            self._fail(step, str(error))
            return False
        self._succeed(step, result)
        return True

    def _on_job_finished(self, job_result) -> None:
        step = self._current_step
        if step is None:
            return
        try:
            result = finish_job(step, job_result, self.project, self.outputs)
        except StepError as error:
            self._fail(step, str(error))
            return
        self._succeed(step, result)

    def _on_job_failed(self, error) -> None:
        if self._current_step is not None:
            self._fail(self._current_step, str(error))

    def _succeed(self, step, result) -> None:
        step.status = DONE
        self._current_step = None
        self._widget(step.number).refresh(result.message)
        self.message.emit(result.message, Qgis.MessageLevel.Success)
        if result.table is not None:
            self._show_table(*result.table)
        if result.zoom_layer is not None:
            self.zoom_requested.emit(result.zoom_layer)
        self.step_finished.emit(step.number)
        self._update_run_all()
        if self._running_all:
            self._run_next()

    def _fail(self, step, text: str) -> None:
        step.status = FAILED
        self._current_step = None
        self._running_all = False
        self._widget(step.number).refresh(text)
        self._widget(step.number).state_label.setStyleSheet("color: #b00020;")
        self._set_status(self.tr("✖ L'étape {0} a échoué.").format(step.number), "#b00020")
        self.step_finished.emit(step.number)
        self._update_run_all()

    def remove_step(self, number: int) -> None:
        step = self.plan.steps[number - 1]
        if step.status in (PENDING, FAILED, HANDED_OFF):
            if self._handed_off == number:
                self._handed_off = None
            step.status = SKIPPED
            self._widget(number).refresh()
            self._update_run_all()

    def edit_step(self, number: int) -> bool:
        """Ouvre l'outil correspondant, déjà rempli ; son résultat sera repris ici."""
        step = self.plan.steps[number - 1]
        if step.error or step.status not in (PENDING, FAILED, HANDED_OFF):
            return False
        try:
            if step.operation == "statistics":
                values = {"input": tool_values(step, self.project, self.outputs)["input"],
                          "field": step.arguments.get("expression"),
                          "category": step.arguments.get("category_field", "")}
            else:
                values = tool_values(step, self.project, self.outputs)
        except StepError as error:
            self._widget(number).refresh(str(error))
            return False
        tool_key = step.operation
        step.status = HANDED_OFF if step.operation != "statistics" else SKIPPED
        self._handed_off = step.number if step.operation != "statistics" else None
        self._widget(number).refresh(
            None if step.status == HANDED_OFF
            else self.tr("Ouverte dans le panneau Géotraitement."))
        self._update_run_all()
        self.open_tool_requested.emit(tool_key, values,
                                      bool(step.arguments.get("only_selected")))
        return True

    def on_manual_result(self, job_result) -> None:
        """Résultat d'un outil ouvert par « Modifier » : il remplace l'étape."""
        if self._handed_off is None or self.plan is None:
            return
        step = self.plan.steps[self._handed_off - 1]
        self._handed_off = None
        self.outputs[step.number] = job_result.layer
        step.status = DONE
        self._widget(step.number).refresh(
            self.tr("Faite dans le panneau Géotraitement : « {0} ».").format(
                job_result.layer.name()))
        self.step_finished.emit(step.number)
        self._update_run_all()

    # ------------------------------------------------------------------
    # Tableau de statistiques
    # ------------------------------------------------------------------
    def _show_table(self, headers, rows) -> None:
        table = self.result_table
        table.clear()
        table.setColumnCount(len(headers))
        table.setRowCount(len(rows))
        table.setHorizontalHeaderLabels([str(h) for h in headers])
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                shown = round(value, 3) if isinstance(value, float) else value
                item = QTableWidgetItem(format_value(shown))
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight
                                          | Qt.AlignmentFlag.AlignVCenter)
                table.setItem(r, c, item)
        table.resizeColumnsToContents()
        table.show()
        self.copy_button.show()

    def table_text(self) -> str:
        table = self.result_table
        lines = ["\t".join(table.horizontalHeaderItem(c).text()
                           for c in range(table.columnCount()))]
        for r in range(table.rowCount()):
            lines.append("\t".join(table.item(r, c).text() for c in range(table.columnCount())))
        return "\n".join(lines)

    def copy_table(self) -> None:
        QApplication.clipboard().setText(self.table_text())
        self.message.emit(self.tr("Tableau copié : collez-le dans un tableur."),
                          Qgis.MessageLevel.Info)


class AssistantSettingsDialog(QDialog):
    """Réglages de Kpanlingan : clé API chiffrée."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Réglages de Kpanlingan"))
        self.changed = False
        layout = QVBoxLayout(self)
        info = QLabel(self.tr(
            "Kpanlingan utilise l'IA Claude d'Anthropic, par Internet. Il faut une clé API, "
            "à créer sur console.anthropic.com (compte Anthropic, usage payant : quelques "
            "centimes par demande).\n\nLa clé est chiffrée dans la base d'authentification de "
            "QGIS, protégée par un mot de passe principal (le même que celui de QGIS s'il est "
            "installé sur ce PC).\n\nSans clé enregistrée ici, Kpanlingan utilise une "
            "connexion faite avec « ant auth login », ou la variable ANTHROPIC_API_KEY."),
            self)
        info.setWordWrap(True)
        layout.addWidget(info)

        form = QFormLayout()
        self.key_edit = QLineEdit(self)
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("sk-ant-…")
        form.addRow(self.tr("Clé API"), self.key_edit)
        self.password_edit = QLineEdit(self)
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow(self.tr("Mot de passe principal"), self.password_edit)
        self.confirm_edit = QLineEdit(self)
        self.confirm_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow(self.tr("Confirmer le mot de passe"), self.confirm_edit)
        layout.addLayout(form)
        self._first_password = not credentials.master_password_exists()
        self.confirm_edit.setVisible(self._first_password)
        form.labelForField(self.confirm_edit).setVisible(self._first_password)
        if credentials.is_unlocked():
            self.password_edit.setEnabled(False)
            self.password_edit.setPlaceholderText(self.tr("déjà saisi"))
        elif self._first_password:
            self.password_edit.setPlaceholderText(self.tr("à choisir (6 caractères au moins)"))

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        buttons = QDialogButtonBox(self)
        self.save_button = buttons.addButton(self.tr("Enregistrer la clé"),
                                             QDialogButtonBox.ButtonRole.AcceptRole)
        self.forget_button = buttons.addButton(self.tr("Oublier la clé"),
                                               QDialogButtonBox.ButtonRole.DestructiveRole)
        close = buttons.addButton(self.tr("Fermer"), QDialogButtonBox.ButtonRole.RejectRole)
        self.save_button.clicked.connect(self.save)
        self.forget_button.clicked.connect(self.forget)
        close.clicked.connect(self.reject)
        layout.addWidget(buttons)
        self._update_state()

    def _update_state(self) -> None:
        saved = credentials.has_saved_key()
        self.forget_button.setEnabled(saved)
        if saved:
            self.status_label.setText(self.tr("✔ Une clé est enregistrée (chiffrée)."))
        else:
            self.status_label.setText(self.tr("Aucune clé enregistrée dans CGIS."))

    def save(self) -> bool:
        password = self.password_edit.text()
        if self._first_password and not credentials.is_unlocked():
            if len(password) < 6:
                self.status_label.setText(self.tr("✖ Le mot de passe principal doit faire "
                                                  "au moins 6 caractères."))
                return False
            if password != self.confirm_edit.text():
                self.status_label.setText(self.tr("✖ Les deux mots de passe diffèrent."))
                return False
        try:
            credentials.save_api_key(self.key_edit.text(), password)
        except credentials.CredentialsError as error:
            self.status_label.setText("✖ " + str(error))
            return False
        self.changed = True
        self.key_edit.clear()
        self.password_edit.clear()
        self.confirm_edit.clear()
        self._update_state()
        return True

    def forget(self) -> None:
        credentials.forget_api_key()
        self.changed = True
        self._update_state()
