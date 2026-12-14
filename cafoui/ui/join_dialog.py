"""Dialogue « Joindre une table » : rattacher un CSV ou un classeur à une couche.

Étapes : choisir la couche et son champ commun, puis le fichier (et la feuille
d'un classeur) ; Cafoui propose la colonne du tableau qui correspond le mieux.
On coche les colonnes à ajouter, puis « Joindre ». Le résultat est une
nouvelle couche temporaire ; le bilan reste affiché dans le dialogue.
"""

import os

from qgis.core import QgsSettings, QgsVectorLayer
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from cafoui.core.i18n import tr, tr_noop
from cafoui.core.joins import JoinError, best_key_column, join_table, read_table, sheet_names
from cafoui.ui.editing import busy
from cafoui.ui.widgets import LayerComboBox

LAST_DIRECTORY_KEY = "cafoui/lastDataDirectory"
TYPE_LABELS = {"integer": tr_noop("entier"), "decimal": tr_noop("décimal"),
               "text": tr_noop("texte")}


class JoinDialog(QDialog):
    """Émet ``layer_ready(couche, message)`` quand la jointure est faite."""

    layer_ready = pyqtSignal(object, str)

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.table = None
        self.setWindowTitle(self.tr("Joindre une table"))
        self.setMinimumWidth(520)

        self.layer_combo = LayerComboBox(project, self)
        self.field_combo = QComboBox(self)
        self.path_edit = QLineEdit(self)
        self.path_edit.setPlaceholderText(self.tr("Fichier CSV, Excel (.xlsx, .xls) ou ODS"))
        browse = QPushButton(self.tr("…"), self)
        browse.setMaximumWidth(32)
        browse.clicked.connect(self.browse)
        path_row = QHBoxLayout()
        path_row.addWidget(self.path_edit)
        path_row.addWidget(browse)
        self.sheet_combo = QComboBox(self)
        self.sheet_label = QLabel(self.tr("Feuille :"), self)
        self.key_combo = QComboBox(self)
        self.columns_list = QListWidget(self)
        self.columns_list.setMinimumHeight(140)
        self.prefix_edit = QLineEdit(self)
        self.prefix_edit.setPlaceholderText(self.tr("facultatif, ex. rgph_"))

        form = QFormLayout()
        form.addRow(self.tr("Couche :"), self.layer_combo)
        form.addRow(self.tr("Champ commun de la couche :"), self.field_combo)
        form.addRow(self.tr("Tableau :"), path_row)
        form.addRow(self.sheet_label, self.sheet_combo)
        form.addRow(self.tr("Colonne correspondante :"), self.key_combo)
        form.addRow(self.tr("Colonnes à ajouter :"), self.columns_list)
        form.addRow(self.tr("Préfixe des nouveaux champs :"), self.prefix_edit)
        hint = QLabel(self.tr("Les accents, majuscules et tirets sont ignorés : « SEME-PODJI » "
                              "correspond à « Sèmè-Podji »."), self)
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #606060;")

        self.report_label = QLabel(self)
        self.report_label.setWordWrap(True)
        self.report_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Fermer"))
        self.join_button = self.buttons.addButton(self.tr("Joindre"),
                                                  QDialogButtonBox.ButtonRole.ActionRole)
        self.join_button.clicked.connect(self.run)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addWidget(self.report_label)
        layout.addWidget(self.buttons)

        self.layer_combo.currentIndexChanged.connect(self._on_layer_changed)
        self.field_combo.currentIndexChanged.connect(self._guess_key)
        self.path_edit.editingFinished.connect(self._on_path_changed)
        self.sheet_combo.currentIndexChanged.connect(self._load_table)
        self.key_combo.currentIndexChanged.connect(self._fill_columns)
        self.refresh_layers()
        self._show_sheets([])
        self._update_buttons()

    # ------------------------------------------------------------------
    def refresh_layers(self, current=None) -> None:
        layers = [layer for layer in self.project.layerTreeRoot().layerOrder()
                  if isinstance(layer, QgsVectorLayer) and layer.isValid()]
        self.layer_combo.set_layers(layers)
        if current is not None:
            self.layer_combo.set_layer(current)
        self._on_layer_changed()

    def _on_layer_changed(self) -> None:
        layer = self.layer_combo.layer()
        self.field_combo.blockSignals(True)
        self.field_combo.clear()
        if layer is not None:
            self.field_combo.addItems(layer.fields().names())
            # Champ de nom par défaut (« nom », « commune »…), sinon le premier.
            for candidate in ("nom", "commune", "name", "code"):
                index = self.field_combo.findText(candidate)
                if index >= 0:
                    self.field_combo.setCurrentIndex(index)
                    break
        self.field_combo.blockSignals(False)
        self._guess_key()

    def browse(self) -> None:
        directory = QgsSettings().value(LAST_DIRECTORY_KEY, os.path.expanduser("~"))
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr("Choisir un tableau"), directory,
            self.tr("Tableaux (*.csv *.txt *.xlsx *.xls *.ods)"))
        if path:
            self.set_path(path)

    def set_path(self, path: str) -> None:
        self.path_edit.setText(path)
        self._on_path_changed()

    def _show_sheets(self, sheets: list) -> None:
        self.sheet_combo.blockSignals(True)
        self.sheet_combo.clear()
        self.sheet_combo.addItems(sheets)
        self.sheet_combo.blockSignals(False)
        self.sheet_combo.setVisible(bool(sheets))
        self.sheet_label.setVisible(bool(sheets))

    def _on_path_changed(self) -> None:
        self.report_label.clear()
        path = self.path_edit.text().strip()
        try:
            self._show_sheets(sheet_names(path) if path else [])
        except JoinError as error:
            self._show_sheets([])
            self._error(str(error))
            return
        self._load_table()

    def _load_table(self) -> None:
        self.table = None
        path = self.path_edit.text().strip()
        if path:
            try:
                with busy():
                    self.table = read_table(path, self.sheet_combo.currentText() or None)
            except JoinError as error:
                self._error(str(error))
        self.key_combo.blockSignals(True)
        self.key_combo.clear()
        if self.table is not None:
            self.key_combo.addItems(self.table.fields)
            self.report_label.setText(self.tr("{0} ligne(s), {1} colonne(s).").format(
                len(self.table.rows), len(self.table.fields)))
            self.report_label.setStyleSheet("")
        self.key_combo.blockSignals(False)
        self._guess_key()

    def _guess_key(self) -> None:
        layer = self.layer_combo.layer()
        if self.table is not None and layer is not None and self.field_combo.currentText():
            best = best_key_column(layer, self.field_combo.currentText(), self.table)
            self.key_combo.blockSignals(True)
            self.key_combo.setCurrentIndex(max(0, self.key_combo.findText(best)))
            self.key_combo.blockSignals(False)
        self._fill_columns()

    def _fill_columns(self) -> None:
        self.columns_list.clear()
        if self.table is not None:
            key = self.key_combo.currentText()
            for name, kind in zip(self.table.fields, self.table.types):
                if name == key:
                    continue
                item = QListWidgetItem(f"{name}  ({tr(TYPE_LABELS[kind])})",
                                       self.columns_list)
                item.setData(Qt.ItemDataRole.UserRole, name)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked)
        self._update_buttons()

    def selected_columns(self) -> list:
        items = [self.columns_list.item(i) for i in range(self.columns_list.count())]
        return [item.data(Qt.ItemDataRole.UserRole) for item in items
                if item.checkState() == Qt.CheckState.Checked]

    def _update_buttons(self) -> None:
        self.join_button.setEnabled(self.table is not None and self.layer_combo.layer() is not None
                                    and self.columns_list.count() > 0)

    def _error(self, text: str) -> None:
        self.report_label.setText(text)
        self.report_label.setStyleSheet("color: #b91c1c;")

    # ------------------------------------------------------------------
    def run(self):
        """Fait la jointure ; retourne ``(couche, bilan)`` ou ``None``."""
        layer = self.layer_combo.layer()
        if layer is None or self.table is None:
            return None
        try:
            with busy():
                result, report = join_table(layer, self.field_combo.currentText(), self.table,
                                            self.key_combo.currentText(),
                                            self.selected_columns(), self.prefix_edit.text())
        except JoinError as error:
            self._error(str(error))
            return None
        self.report_label.setStyleSheet("")
        self.report_label.setText("<br>".join(report.lines()))
        self.layer_ready.emit(result, report.lines()[0])
        return result, report
