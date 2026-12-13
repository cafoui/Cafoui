"""Dialogue « Nouvelle couche » : nom, géométrie, SCR, fichier et champs."""

import os

from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from cafoui.core.attributes import FIELD_TYPES, field_type_label
from cafoui.core.new_layer import (
    GEOMETRY_TYPES,
    FieldSpec,
    NewLayerError,
    check_fields,
    geometry_label,
)
from cafoui.core.project import DEFAULT_CRS_AUTHID
from cafoui.ui.widgets import CrsComboBox


class NewLayerDialog(QDialog):
    """Saisie d'une nouvelle couche ; ``values()`` donne le résultat."""

    def __init__(self, folder: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Nouvelle couche"))
        self.folder = folder
        self._path_edited = False

        self.name_edit = QLineEdit(self)
        self.name_edit.setPlaceholderText(self.tr("ex. bornes, routes, parcelles"))
        self.geometry_combo = QComboBox(self)
        for key in GEOMETRY_TYPES:
            self.geometry_combo.addItem(geometry_label(key), key)
        self.geometry_combo.setCurrentIndex(self.geometry_combo.findData("polygon"))
        self.crs_combo = CrsComboBox(self)
        self.crs_combo.set_authid(DEFAULT_CRS_AUTHID)

        self.path_edit = QLineEdit(self)
        self.path_edit.textEdited.connect(self._on_path_edited)
        browse = QPushButton(self.tr("Parcourir…"), self)
        browse.clicked.connect(self.browse)
        path_row = QWidget(self)
        row = QHBoxLayout(path_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.path_edit, 1)
        row.addWidget(browse)

        self.fields_table = QTableWidget(0, 2, self)
        self.fields_table.setHorizontalHeaderLabels([self.tr("Nom du champ"), self.tr("Type")])
        self.fields_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.fields_table.verticalHeader().setVisible(False)
        self.fields_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        add_button = QPushButton(self.tr("Ajouter un champ"), self)
        add_button.clicked.connect(lambda: self.add_field_row())
        self.remove_button = QPushButton(self.tr("Retirer"), self)
        self.remove_button.clicked.connect(self.remove_selected_row)
        buttons_row = QHBoxLayout()
        buttons_row.addWidget(add_button)
        buttons_row.addWidget(self.remove_button)
        buttons_row.addStretch(1)

        self.error_label = QLabel(self)
        self.error_label.setStyleSheet("color: #b00020;")
        self.error_label.setWordWrap(True)

        form = QFormLayout()
        form.addRow(self.tr("Nom :"), self.name_edit)
        form.addRow(self.tr("Géométrie :"), self.geometry_combo)
        form.addRow(self.tr("Système de coordonnées :"), self.crs_combo)
        form.addRow(self.tr("Fichier (GeoPackage) :"), path_row)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("Créer"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Annuler"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(QLabel(self.tr("Champs (facultatifs, modifiables plus tard) :"), self))
        layout.addWidget(self.fields_table)
        layout.addLayout(buttons_row)
        layout.addWidget(self.error_label)
        layout.addWidget(self.buttons)
        self.resize(520, 480)

        self.name_edit.textChanged.connect(self._on_name_changed)
        self.add_field_row("nom", "text")
        self._on_name_changed()

    # ------------------------------------------------------------------
    def _on_name_changed(self, *args) -> None:
        """Le fichier suit le nom tant que l'utilisateur ne l'a pas choisi lui-même."""
        if not self._path_edited:
            name = self.name_edit.text().strip() or self.tr("nouvelle_couche")
            self.path_edit.setText(os.path.join(self.folder, f"{name}.gpkg"))

    def _on_path_edited(self, *args) -> None:
        self._path_edited = True

    def browse(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, self.tr("Enregistrer la couche dans"), self.path_edit.text(),
            self.tr("GeoPackage") + " (*.gpkg)",
            options=QFileDialog.Option.DontConfirmOverwrite)  # on ajoute, on n'écrase pas
        if path:
            if not path.lower().endswith(".gpkg"):
                path += ".gpkg"
            self.path_edit.setText(path)
            self._path_edited = True

    def add_field_row(self, name: str = "", type_key: str = "text") -> None:
        row = self.fields_table.rowCount()
        self.fields_table.insertRow(row)
        editor = QLineEdit(name, self.fields_table)
        editor.setFrame(False)
        self.fields_table.setCellWidget(row, 0, editor)
        combo = QComboBox(self.fields_table)
        for key in FIELD_TYPES:
            combo.addItem(field_type_label(key), key)
        combo.setCurrentIndex(combo.findData(type_key))
        self.fields_table.setCellWidget(row, 1, combo)
        if not name:
            editor.setFocus()

    def remove_selected_row(self) -> None:
        row = self.fields_table.currentRow()
        if row >= 0:
            self.fields_table.removeRow(row)

    # ------------------------------------------------------------------
    def fields(self) -> list:
        """Champs saisis ; les lignes laissées vides sont ignorées."""
        specs = []
        for row in range(self.fields_table.rowCount()):
            name = self.fields_table.cellWidget(row, 0).text().strip()
            if name:
                specs.append(FieldSpec(name, self.fields_table.cellWidget(row, 1).currentData()))
        return specs

    def values(self) -> dict:
        return {
            "name": self.name_edit.text().strip(),
            "geometry": self.geometry_combo.currentData(),
            "crs_authid": self.crs_combo.authid(),
            "path": self.path_edit.text().strip(),
            "fields": self.fields(),
        }

    def error(self) -> str:
        """Premier problème de la saisie, ou chaîne vide."""
        values = self.values()
        if not values["name"]:
            return self.tr("Donnez un nom à la couche.")
        if not values["path"].lower().endswith(".gpkg"):
            return self.tr("Le fichier doit être un GeoPackage (.gpkg).")
        try:
            check_fields(values["fields"])
        except NewLayerError as error:
            return str(error)
        return ""

    def accept(self) -> None:
        message = self.error()
        self.error_label.setText(message)
        if not message:
            super().accept()
