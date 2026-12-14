"""Dialogues liés aux champs : ajout, suppression, sélection par expression, calculatrice."""

from dataclasses import dataclass

from qgis.core import QgsVectorLayer
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from cafoui.core.attributes import (
    DEFAULT_LENGTH,
    DEFAULT_PRECISION,
    FIELD_TYPES,
    SELECT_MODES,
    FieldEditError,
    field_type_label,
    geometry_shortcuts,
    select_mode_label,
    validate_field_name,
)
from cafoui.core.i18n import tr
from cafoui.ui.expression_widget import ExpressionWidget


def _buttons(dialog: QDialog, ok_text: str) -> QDialogButtonBox:
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, dialog
    )
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText(ok_text)
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Annuler"))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons


class FieldDefinitionWidget(QWidget):
    """Saisie d'un nouveau champ : nom, type, longueur, précision ; vérifiée en direct."""

    def __init__(self, layer: QgsVectorLayer, parent=None):
        super().__init__(parent)
        self.layer = layer
        self.name_edit = QLineEdit(self)
        self.type_combo = QComboBox(self)
        for type_key in FIELD_TYPES:
            self.type_combo.addItem(field_type_label(type_key), type_key)
        self.length_spin = QSpinBox(self)
        self.length_spin.setRange(1, 254)
        self.precision_spin = QSpinBox(self)
        self.precision_spin.setRange(0, 15)
        self.error_label = QLabel(self)
        self.error_label.setStyleSheet("color: #b00020;")
        self.error_label.setWordWrap(True)

        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.addRow(self.tr("Nom :"), self.name_edit)
        form.addRow(self.tr("Type :"), self.type_combo)
        form.addRow(self.tr("Longueur :"), self.length_spin)
        form.addRow(self.tr("Décimales :"), self.precision_spin)
        form.addRow(self.error_label)

        self.type_combo.currentIndexChanged.connect(self._on_type_changed)
        self._on_type_changed()

    def _on_type_changed(self) -> None:
        type_key = self.type_combo.currentData()
        self.length_spin.setValue(DEFAULT_LENGTH[type_key] or 1)
        self.precision_spin.setValue(DEFAULT_PRECISION[type_key])
        self.length_spin.setEnabled(type_key in ("text", "integer", "decimal"))
        self.precision_spin.setEnabled(type_key == "decimal")

    def error(self) -> str:
        """Message d'erreur sur le nom saisi, ou chaîne vide s'il est valide."""
        try:
            validate_field_name(self.layer, self.name_edit.text())
        except FieldEditError as error:
            return str(error)
        return ""

    def values(self) -> dict:
        type_key = self.type_combo.currentData()
        return {
            "name": self.name_edit.text().strip(),
            "type_key": type_key,
            "length": self.length_spin.value() if self.length_spin.isEnabled() else 0,
            "precision": self.precision_spin.value(),
        }


class AddFieldDialog(QDialog):
    """Ajout d'un champ à une couche."""

    def __init__(self, layer: QgsVectorLayer, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Ajouter un champ à « {0} »").format(layer.name()))
        self.definition = FieldDefinitionWidget(layer, self)
        layout = QVBoxLayout(self)
        layout.addWidget(self.definition)
        layout.addWidget(_buttons(self, self.tr("Ajouter")))

    def values(self) -> dict:
        return self.definition.values()

    def accept(self) -> None:
        error = self.definition.error()
        self.definition.error_label.setText(error)
        if not error:
            super().accept()


class DeleteFieldsDialog(QDialog):
    """Choix des champs à supprimer (liste à cocher)."""

    def __init__(self, layer: QgsVectorLayer, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Supprimer des champs de « {0} »").format(layer.name()))
        self.list_widget = QListWidget(self)
        primary_keys = set(layer.primaryKeyAttributes())
        for index, field in enumerate(layer.fields()):
            item = QListWidgetItem(field.name(), self.list_widget)
            item.setCheckState(Qt.CheckState.Unchecked)
            if index in primary_keys:
                # L'identifiant d'un GeoPackage (fid) ne se supprime pas.
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                item.setToolTip(self.tr("Identifiant de la couche : ne peut pas être supprimé"))
        warning = QLabel(self.tr("Les valeurs de ces champs seront perdues à l'enregistrement."))
        warning.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.list_widget)
        layout.addWidget(warning)
        layout.addWidget(_buttons(self, self.tr("Supprimer")))

    def selected_names(self) -> list:
        items = [self.list_widget.item(i) for i in range(self.list_widget.count())]
        return [item.text() for item in items if item.checkState() == Qt.CheckState.Checked]


class SelectByExpressionDialog(QDialog):
    """Sélection des entités qui vérifient une expression."""

    def __init__(self, layer: QgsVectorLayer, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Sélectionner par expression — {0}").format(layer.name()))
        self.resize(620, 480)
        self.expression_widget = ExpressionWidget(layer, self, preview=False)
        self.mode_combo = QComboBox(self)
        for mode in SELECT_MODES:
            self.mode_combo.addItem(select_mode_label(mode), mode)
        form = QFormLayout()
        form.addRow(self.tr("Mode :"), self.mode_combo)
        self.buttons = _buttons(self, self.tr("Sélectionner"))
        ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.setEnabled(self.expression_widget.is_valid())
        self.expression_widget.validity_changed.connect(ok.setEnabled)
        layout = QVBoxLayout(self)
        layout.addWidget(self.expression_widget, 1)
        layout.addLayout(form)
        layout.addWidget(self.buttons)

    def expression(self) -> str:
        return self.expression_widget.expression()

    def mode(self) -> str:
        return self.mode_combo.currentData()


@dataclass
class CalculationRequest:
    """Ce que l'utilisateur a demandé dans la calculatrice."""

    expression: str
    only_selected: bool
    target_field: str = ""          # champ existant à mettre à jour
    new_field: dict = None          # ou définition d'un nouveau champ


class FieldCalculatorDialog(QDialog):
    """Calculatrice de champs : nouveau champ ou mise à jour d'un champ existant."""

    def __init__(self, layer: QgsVectorLayer, parent=None):
        super().__init__(parent)
        self.layer = layer
        self.setWindowTitle(self.tr("Calculatrice de champs — {0}").format(layer.name()))
        self.resize(720, 760)

        # Cible : nouveau champ ou champ existant.
        self.new_radio = QRadioButton(self.tr("Créer un nouveau champ"), self)
        self.update_radio = QRadioButton(self.tr("Mettre à jour un champ existant"), self)
        group = QButtonGroup(self)
        group.addButton(self.new_radio)
        group.addButton(self.update_radio)
        self.new_radio.setChecked(True)
        self.definition = FieldDefinitionWidget(layer, self)
        self.existing_combo = QComboBox(self)
        self.existing_combo.addItems(layer.fields().names())
        self.existing_combo.setEnabled(False)
        self.new_radio.toggled.connect(self.definition.setEnabled)
        self.update_radio.toggled.connect(self.existing_combo.setEnabled)

        target_box = QGroupBox(self.tr("Résultat"), self)
        target_layout = QVBoxLayout(target_box)
        target_layout.addWidget(self.new_radio)
        target_layout.addWidget(self.definition)
        target_layout.addWidget(self.update_radio)
        target_layout.addWidget(self.existing_combo)

        # Portée du calcul.
        selected = layer.selectedFeatureCount()
        self.only_selected_check = QCheckBox(
            self.tr("Seulement les entités sélectionnées ({0})").format(selected), self
        )
        self.only_selected_check.setChecked(selected > 0)
        self.only_selected_check.setEnabled(selected > 0)

        # Expression, avec raccourcis géométriques adaptés à la couche.
        self.expression_widget = ExpressionWidget(layer, self)
        self.shortcuts_combo = QComboBox(self)
        self.shortcuts_combo.addItem(self.tr("Raccourcis géométriques…"), "")
        for label, expression in geometry_shortcuts(layer):
            self.shortcuts_combo.addItem(label, expression)
        self.shortcuts_combo.setVisible(self.shortcuts_combo.count() > 1)
        self.shortcuts_combo.activated.connect(self._on_shortcut)

        expression_box = QGroupBox(self.tr("Expression"), self)
        expression_layout = QVBoxLayout(expression_box)
        expression_layout.addWidget(self.shortcuts_combo)
        expression_layout.addWidget(self.expression_widget)

        self.buttons = _buttons(self, self.tr("Calculer"))
        ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.setEnabled(False)
        self.expression_widget.validity_changed.connect(ok.setEnabled)

        layout = QVBoxLayout(self)
        layout.addWidget(target_box)
        layout.addWidget(self.only_selected_check)
        layout.addWidget(expression_box, 1)
        layout.addWidget(self.buttons)

    def _on_shortcut(self, index: int) -> None:
        expression = self.shortcuts_combo.itemData(index)
        if expression:
            self.expression_widget.set_expression(expression)
            # Une mesure géométrique est un nombre décimal.
            if self.new_radio.isChecked():
                self.definition.type_combo.setCurrentIndex(
                    self.definition.type_combo.findData("decimal")
                )
        self.shortcuts_combo.setCurrentIndex(0)

    def request(self) -> CalculationRequest:
        request = CalculationRequest(
            expression=self.expression_widget.expression(),
            only_selected=self.only_selected_check.isChecked(),
        )
        if self.new_radio.isChecked():
            request.new_field = self.definition.values()
        else:
            request.target_field = self.existing_combo.currentText()
        return request

    def accept(self) -> None:
        if self.new_radio.isChecked():
            error = self.definition.error()
            self.definition.error_label.setText(error)
            if error:
                return
        if not self.expression_widget.validate():
            return
        super().accept()
