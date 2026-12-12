"""Dialogue d'ajout d'un CSV de points (colonnes X/Y).

Les valeurs sont pré-remplies par les détections de ``core/csv_xy.py`` ;
l'utilisateur peut tout corriger en voyant un aperçu du fichier.
"""

import os

from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from cafoui.core.csv_xy import CsvXyParams, guess_params, read_preview
from cafoui.core.layers import LayerLoadError
from cafoui.ui.widgets import CrsComboBox


class CsvXyDialog(QDialog):
    """Paramétrage d'un CSV de points avant son ajout à la carte."""

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path
        self.setWindowTitle(self.tr("Ajouter des points XY (CSV)"))
        self.resize(640, 480)

        guessed = guess_params(path)
        self._encoding = guessed.encoding

        self.delimiter_combo = QComboBox(self)
        for label, value in ((self.tr("Point-virgule ( ; )"), ";"),
                             (self.tr("Virgule ( , )"), ","),
                             (self.tr("Tabulation"), "\t"),
                             (self.tr("Barre verticale ( | )"), "|")):
            self.delimiter_combo.addItem(label, value)
        self.delimiter_combo.setCurrentIndex(self.delimiter_combo.findData(guessed.delimiter))

        self.decimal_combo = QComboBox(self)
        self.decimal_combo.addItem(self.tr("Virgule (2,41)"), True)
        self.decimal_combo.addItem(self.tr("Point (2.41)"), False)
        self.decimal_combo.setCurrentIndex(0 if guessed.decimal_comma else 1)

        self.x_combo = QComboBox(self)
        self.y_combo = QComboBox(self)
        self.crs_combo = CrsComboBox(self)
        self.crs_combo.set_authid(guessed.crs_authid)

        self.preview = QTableWidget(self)
        self.preview.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)

        form = QFormLayout()
        form.addRow(self.tr("Fichier :"), QLabel(os.path.basename(path)))
        form.addRow(self.tr("Séparateur de colonnes :"), self.delimiter_combo)
        form.addRow(self.tr("Séparateur décimal :"), self.decimal_combo)
        form.addRow(self.tr("Colonne X (longitude, est) :"), self.x_combo)
        form.addRow(self.tr("Colonne Y (latitude, nord) :"), self.y_combo)
        form.addRow(self.tr("Système de coordonnées :"), self.crs_combo)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("Ajouter"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Annuler"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(QLabel(self.tr("Aperçu des premières lignes :")))
        layout.addWidget(self.preview)
        layout.addWidget(buttons)

        self._refresh(guessed.x_field, guessed.y_field)
        self.delimiter_combo.currentIndexChanged.connect(lambda _index: self._refresh())

    def _refresh(self, x_field: str = None, y_field: str = None) -> None:
        """Relit le fichier avec le séparateur choisi et met à jour l'aperçu."""
        x_field = x_field or self.x_combo.currentText()
        y_field = y_field or self.y_combo.currentText()
        try:
            fields, rows, _delimiter, _encoding = read_preview(
                self.path, self.delimiter_combo.currentData()
            )
        except LayerLoadError:
            fields, rows = [], []

        for combo, wanted in ((self.x_combo, x_field), (self.y_combo, y_field)):
            combo.clear()
            combo.addItems(fields)
            if wanted in fields:
                combo.setCurrentText(wanted)

        self.preview.clear()
        self.preview.setColumnCount(len(fields))
        self.preview.setRowCount(len(rows))
        self.preview.setHorizontalHeaderLabels(fields)
        for row_index, row in enumerate(rows):
            for column_index, value in enumerate(row[:len(fields)]):
                self.preview.setItem(row_index, column_index, QTableWidgetItem(value))
        self.preview.resizeColumnsToContents()

    def params(self) -> CsvXyParams:
        """Retourne les paramètres choisis."""
        return CsvXyParams(
            path=self.path,
            x_field=self.x_combo.currentText(),
            y_field=self.y_combo.currentText(),
            crs_authid=self.crs_combo.authid(),
            delimiter=self.delimiter_combo.currentData(),
            decimal_comma=self.decimal_combo.currentData(),
            encoding=self._encoding,
        )

    def accept(self) -> None:
        params = self.params()
        if not params.x_field or not params.y_field:
            QMessageBox.warning(self, self.windowTitle(),
                                self.tr("Choisissez les colonnes X et Y."))
            return
        if params.x_field == params.y_field:
            QMessageBox.warning(self, self.windowTitle(),
                                self.tr("Les colonnes X et Y doivent être différentes."))
            return
        super().accept()
