"""Exécution des géotraitements en arrière-plan.

Chaque étape d'un travail (``core.geoprocessing.Job``) est confiée au
gestionnaire de tâches de QGIS (``QgsProcessingAlgRunnerTask``) : le calcul
se fait dans un autre fil d'exécution et l'interface reste fluide. Quand une
étape se termine, la suivante démarre avec sa sortie ; à la fin, la couche
résultat est récupérée exactement comme en mode synchrone (``finalize``).
"""

import time

from qgis.core import (
    QgsApplication,
    QgsProcessingAlgRunnerTask,
    QgsProcessingFeedback,
    QgsProject,
)
from qgis.PyQt.QtCore import QObject, QTimer, pyqtSignal

from cafoui.core.geoprocessing import (
    ErrorCollector,
    GeoprocessingError,
    Job,
    create_algorithm,
    finalize,
    intermediate_output,
    new_context,
    step_parameters,
    translate_error,
)
from cafoui.core.i18n import tr


class JobRunner(QObject):
    """Exécute un travail étape par étape dans le gestionnaire de tâches de QGIS."""

    progress = pyqtSignal(float)    # avancement global, de 0 à 100
    finished = pyqtSignal(object)   # JobResult
    failed = pyqtSignal(object)     # GeoprocessingError

    def __init__(self, project: QgsProject = None, parent=None):
        super().__init__(parent)
        self.project = project
        self._job = None
        self._task = None
        self._running = False

    def is_running(self) -> bool:
        return self._running

    def start(self, job: Job) -> None:
        if self._running:
            raise GeoprocessingError(tr("Un traitement est déjà en cours."))
        self._job = job
        self._context = new_context(self.project)
        self._feedback = QgsProcessingFeedback()
        self._index = 0
        self._previous = None
        self._started = time.monotonic()
        self._running = True
        self.progress.emit(0.0)
        self._start_step()

    def cancel(self) -> None:
        if self._running:
            self._feedback.cancel()
            if self._task is not None:
                self._task.cancel()

    # ------------------------------------------------------------------
    def _start_step(self) -> None:
        step = self._job.steps[self._index]
        try:
            self._algorithm = create_algorithm(step.algorithm_id)
        except GeoprocessingError as error:
            self._fail(error)
            return
        self._collector = ErrorCollector(self._feedback)
        self._collector.progressChanged.connect(self._on_step_progress)
        self._task = QgsProcessingAlgRunnerTask(
            self._algorithm, step_parameters(step, self._previous), self._context, self._collector
        )
        self._task.executed.connect(self._on_executed)
        # Une tâche annulée avant d'avoir démarré se termine sans « executed » :
        # on écoute aussi sa fin brutale.
        task = self._task
        self._task.taskTerminated.connect(lambda: self._on_terminated(task))
        QgsApplication.taskManager().addTask(self._task)

    def _on_step_progress(self, value: float) -> None:
        count = len(self._job.steps)
        self.progress.emit((self._index + value / 100.0) / count * 100.0)

    def _on_terminated(self, task) -> None:
        # On laisse d'abord passer « executed » s'il doit arriver (il porte l'erreur exacte).
        def check():
            if self._running and self._task is task:
                self._fail(GeoprocessingError(tr("Traitement annulé."))
                           if self._feedback.isCanceled()
                           else translate_error(" ".join(self._collector.errors)
                                                or tr("erreur inconnue")))
        QTimer.singleShot(0, check)

    def _on_executed(self, ok: bool, results: dict) -> None:
        self._task = None
        if self._feedback.isCanceled():
            self._fail(GeoprocessingError(tr("Traitement annulé.")))
            return
        if not ok:
            self._fail(translate_error(" ".join(self._collector.errors) or tr("erreur inconnue")))
            return
        self._index += 1
        if self._index < len(self._job.steps):
            try:
                self._previous = intermediate_output(self._job, self._context, results)
            except GeoprocessingError as error:
                self._fail(error)
                return
            self._start_step()
            return
        try:
            result = finalize(self._job, self._context, results, time.monotonic() - self._started)
        except GeoprocessingError as error:
            self._fail(error)
            return
        self._running = False
        self.progress.emit(100.0)
        self.finished.emit(result)

    def _fail(self, error: GeoprocessingError) -> None:
        self._running = False
        self._task = None
        self.failed.emit(error)
