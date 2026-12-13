"""Contrôleur des actions attributaires, partagé par le ruban et les tables.

Il enchaîne les fonctions du cœur (``core/attributes.py``) avec les
dialogues et les messages. Les questions posées à l'utilisateur passent par
des méthodes dédiées (``ask_*``), que les tests peuvent remplacer.
"""

import contextlib

from qgis.core import Qgis, QgsVectorLayer
from qgis.PyQt.QtCore import QObject, Qt, pyqtSignal
from qgis.PyQt.QtWidgets import QApplication, QMessageBox

from cafoui.core.attributes import (
    FieldEditError,
    add_field,
    calculate_field,
    delete_fields,
    discard_edits,
    has_pending_changes,
    invert_selection,
    save_edits,
    select_by_expression,
    start_editing,
)

from cafoui.ui.field_dialogs import (
    AddFieldDialog,
    CalculationRequest,
    DeleteFieldsDialog,
    FieldCalculatorDialog,
    SelectByExpressionDialog,
)

SAVE, DISCARD, CANCEL = "save", "discard", "cancel"

@contextlib.contextmanager
def busy():
    """Curseur d'attente pendant un travail long fait dans la fenêtre (ex. 200 000 valeurs)."""
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        yield
    finally:
        QApplication.restoreOverrideCursor()



class EditingController(QObject):
    """Actions sur les attributs d'une couche, avec dialogues et messages."""

    # (texte, niveau Qgis.MessageLevel) : affiché dans la barre de messages.
    message = pyqtSignal(str, object)
    # Émis quand l'état de modification d'une couche peut avoir changé.
    state_changed = pyqtSignal()

    def __init__(self, parent_widget, canvas):
        super().__init__(parent_widget)
        self.parent_widget = parent_widget
        self.canvas = canvas

    def _error(self, error: Exception) -> None:
        self.message.emit(str(error), Qgis.MessageLevel.Critical)

    # ------------------------------------------------------------------
    # Questions à l'utilisateur (remplaçables dans les tests)
    # ------------------------------------------------------------------
    def ask_save_changes(self, layers: list) -> str:
        """Demande que faire des modifications en cours : SAVE, DISCARD ou CANCEL."""
        names = ", ".join(f"« {layer.name()} »" for layer in layers)
        box = QMessageBox(self.parent_widget)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(self.tr("Modifications non enregistrées"))
        box.setText(self.tr("Des modifications de {0} ne sont pas enregistrées.").format(names))
        save = box.addButton(self.tr("Enregistrer"), QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton(self.tr("Abandonner"), QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(self.tr("Annuler"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save)
        box.exec()
        if box.clickedButton() is save:
            return SAVE
        if box.clickedButton() is discard:
            return DISCARD
        return CANCEL

    def ask_confirm_discard(self, layer: QgsVectorLayer) -> bool:
        answer = QMessageBox.question(
            self.parent_widget, self.tr("Abandonner les modifications"),
            self.tr("Abandonner toutes les modifications non enregistrées de « {0} » ?")
            .format(layer.name()),
        )
        return answer == QMessageBox.StandardButton.Yes

    def ask_add_field(self, layer: QgsVectorLayer):
        dialog = AddFieldDialog(layer, self.parent_widget)
        return dialog.values() if dialog.exec() else None

    def ask_delete_fields(self, layer: QgsVectorLayer):
        dialog = DeleteFieldsDialog(layer, self.parent_widget)
        return dialog.selected_names() if dialog.exec() else None

    def ask_select_expression(self, layer: QgsVectorLayer):
        dialog = SelectByExpressionDialog(layer, self.parent_widget)
        return (dialog.expression(), dialog.mode()) if dialog.exec() else None

    def ask_calculation(self, layer: QgsVectorLayer):
        dialog = FieldCalculatorDialog(layer, self.parent_widget)
        return dialog.request() if dialog.exec() else None

    # ------------------------------------------------------------------
    # Session de modification
    # ------------------------------------------------------------------
    def toggle_editing(self, layer: QgsVectorLayer) -> bool:
        """Ouvre ou ferme la session de modification ; retourne l'état final."""
        if layer.isEditable():
            self.stop_editing(layer)
        else:
            try:
                start_editing(layer)
            except FieldEditError as error:
                self._error(error)
        self.state_changed.emit()
        return layer.isEditable()

    def stop_editing(self, layer: QgsVectorLayer) -> bool:
        """Ferme la session ; demande quoi faire s'il reste des modifications."""
        if not layer.isEditable():
            return True
        if not has_pending_changes(layer):
            discard_edits(layer)
            self.state_changed.emit()
            return True
        return self.resolve_pending_changes([layer])

    def save(self, layer: QgsVectorLayer, stop_editing: bool = False) -> bool:
        try:
            save_edits(layer, stop_editing)
        except FieldEditError as error:
            self._error(error)
            return False
        finally:
            self.state_changed.emit()
        self.message.emit(self.tr("Modifications de « {0} » enregistrées.").format(layer.name()),
                          Qgis.MessageLevel.Success)
        return True

    def discard(self, layer: QgsVectorLayer, confirm: bool = True) -> bool:
        if not has_pending_changes(layer):
            discard_edits(layer, stop_editing=False)
            return True
        if confirm and not self.ask_confirm_discard(layer):
            return False
        discard_edits(layer, stop_editing=False)
        self.state_changed.emit()
        return True

    def resolve_pending_changes(self, layers: list) -> bool:
        """Règle les modifications en cours avant une fermeture.

        Retourne ``False`` si l'utilisateur annule (il faut alors ne rien fermer).
        """
        pending = [layer for layer in layers if has_pending_changes(layer)]
        if not pending:
            for layer in layers:
                discard_edits(layer)
            return True
        answer = self.ask_save_changes(pending)
        if answer == CANCEL:
            return False
        for layer in pending:
            if answer == SAVE and not self.save(layer, stop_editing=True):
                return False
            if answer == DISCARD:
                discard_edits(layer)
        for layer in layers:
            discard_edits(layer)  # ferme les sessions restées ouvertes sans modification
        self.state_changed.emit()
        return True

    # ------------------------------------------------------------------
    # Champs et calculs
    # ------------------------------------------------------------------
    def add_field(self, layer: QgsVectorLayer) -> None:
        values = self.ask_add_field(layer)
        if values is None:
            return
        try:
            add_field(layer, values["name"], values["type_key"],
                      values["length"], values["precision"])
        except FieldEditError as error:
            self._error(error)
            return
        self.state_changed.emit()
        self.message.emit(
            self.tr("Champ « {0} » ajouté. Pensez à enregistrer.").format(values["name"]),
            Qgis.MessageLevel.Info,
        )

    def delete_fields(self, layer: QgsVectorLayer) -> None:
        names = self.ask_delete_fields(layer)
        if not names:
            return
        try:
            delete_fields(layer, names)
        except FieldEditError as error:
            self._error(error)
            return
        self.state_changed.emit()
        self.message.emit(
            self.tr("{0} champ(s) supprimé(s). Pensez à enregistrer.").format(len(names)),
            Qgis.MessageLevel.Info,
        )

    def calculate(self, layer: QgsVectorLayer) -> None:
        request = self.ask_calculation(layer)
        if request is not None:
            self.run_calculation(layer, request)

    def run_calculation(self, layer: QgsVectorLayer, request: CalculationRequest):
        """Exécute un calcul : crée le champ si besoin, puis calcule ses valeurs."""
        try:
            if request.new_field:
                spec = request.new_field
                add_field(layer, spec["name"], spec["type_key"], spec["length"], spec["precision"])
                target = spec["name"]
            else:
                target = request.target_field
            with busy():
                result = calculate_field(layer, target, request.expression,
                                         request.only_selected)
        except FieldEditError as error:
            self._error(error)
            return None
        finally:
            self.state_changed.emit()
        if result.failed:
            details = "\n".join(result.first_errors)
            self.message.emit(
                self.tr("{0} entité(s) calculée(s), {1} en erreur :\n{2}")
                .format(result.updated, result.failed, details),
                Qgis.MessageLevel.Warning,
            )
        else:
            self.message.emit(
                self.tr("{0} entité(s) calculée(s) dans « {1} ». Pensez à enregistrer.")
                .format(result.updated, target),
                Qgis.MessageLevel.Success,
            )
        layer.triggerRepaint()
        return result

    # ------------------------------------------------------------------
    # Sélection
    # ------------------------------------------------------------------
    def select_by_expression(self, layer: QgsVectorLayer) -> None:
        answer = self.ask_select_expression(layer)
        if answer is None:
            return
        expression, mode = answer
        try:
            count = select_by_expression(layer, expression, mode)
        except FieldEditError as error:
            self._error(error)
            return
        self.message.emit(self.tr("{0} entité(s) sélectionnée(s).").format(count),
                          Qgis.MessageLevel.Info)

    def invert_selection(self, layer: QgsVectorLayer) -> None:
        invert_selection(layer)

    def clear_selection(self, layer: QgsVectorLayer) -> None:
        layer.removeSelection()

    def zoom_to_selection(self, layer: QgsVectorLayer) -> None:
        if layer.selectedFeatureCount():
            self.canvas.zoomToSelected(layer)
            self.canvas.refresh()
        else:
            self.message.emit(self.tr("Aucune entité sélectionnée."), Qgis.MessageLevel.Info)
