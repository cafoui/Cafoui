"""Dialogue « Nouvelle parcelle » : saisie des bornes et aperçu immédiat des calculs."""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QApplication,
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
    QTableWidgetItem,
    QVBoxLayout,
)

from cafoui.core.formatting import format_number
from cafoui.core.land import (
    LandError,
    Marker,
    format_area_haca,
    parcel_report,
    parse_markers,
    parse_number,
)


class ParcelDialog(QDialog):
    """Saisie d'une parcelle par ses bornes (coordonnées UTM 31N, en mètres)."""

    def __init__(self, existing_numbers=(), suggested_number: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Nouvelle parcelle"))
        self.resize(520, 560)
        self.existing_numbers = set(existing_numbers)
        self.markers = []
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.number_edit = QLineEdit(suggested_number, self)
        self.owner_edit = QLineEdit(self)
        self.notes_edit = QLineEdit(self)
        form.addRow(self.tr("N° de parcelle"), self.number_edit)
        form.addRow(self.tr("Propriétaire (facultatif)"), self.owner_edit)
        form.addRow(self.tr("Observations (facultatif)"), self.notes_edit)
        layout.addLayout(form)

        help_label = QLabel(self.tr(
            "Bornes dans l'ordre du contour, en UTM 31N (EPSG:32631), en mètres. "
            "Vous pouvez coller trois colonnes depuis un tableur (nom, X, Y)."), self)
        help_label.setWordWrap(True)
        layout.addWidget(help_label)

        self.table = QTableWidget(0, 3, self)
        self.table.setHorizontalHeaderLabels([self.tr("Borne"), self.tr("X (m)"), self.tr("Y (m)")])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        self.add_button = QPushButton(self.tr("Ajouter une borne"), self)
        self.remove_button = QPushButton(self.tr("Supprimer"), self)
        self.paste_button = QPushButton(self.tr("Coller"), self)
        self.paste_button.setToolTip(self.tr("Remplacer les bornes par le contenu du "
                                             "presse-papiers (copié d'un tableur)"))
        self.import_button = QPushButton(self.tr("Importer un fichier…"), self)
        for button in (self.add_button, self.remove_button, self.paste_button,
                       self.import_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.add_button.clicked.connect(self.add_row)
        self.remove_button.clicked.connect(self.remove_rows)
        self.paste_button.clicked.connect(self.paste)
        self.import_button.clicked.connect(self.import_file)

        self.summary_label = QLabel(self)
        self.summary_label.setWordWrap(True)
        self.summary_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.summary_label)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        self.ok_button = self.button_box.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setText(self.tr("Ajouter la parcelle"))
        self.button_box.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Annuler"))
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

        self.table.itemChanged.connect(self.update_summary)
        self.number_edit.textChanged.connect(self.update_summary)
        self.update_summary()

    # ------------------------------------------------------------------
    def set_markers(self, markers: list) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for marker in markers:
            row = self.table.rowCount()
            self.table.insertRow(row)
            for column, value in enumerate((marker.name, format_number(marker.x, 3),
                                            format_number(marker.y, 3))):
                self.table.setItem(row, column, QTableWidgetItem(value))
        self.table.blockSignals(False)
        self.update_summary()

    def set_text(self, text: str) -> bool:
        """Remplit le tableau à partir d'un texte (collé ou lu dans un fichier)."""
        try:
            markers = parse_markers(text)
        except LandError as error:
            self._show_error(str(error))
            return False
        self.set_markers(markers)
        return True

    def paste(self) -> bool:
        return self.set_text(QApplication.clipboard().text())

    def ask_import_path(self) -> str:
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr("Importer des bornes"), "",
            self.tr("Texte ou CSV") + " (*.csv *.txt);;" + self.tr("Tous les fichiers") + " (*)")
        return path

    def import_file(self) -> bool:
        path = self.ask_import_path()
        if not path:
            return False
        try:
            with open(path, encoding="utf-8-sig") as handle:
                text = handle.read()
        except UnicodeDecodeError:
            with open(path, encoding="latin-1") as handle:
                text = handle.read()
        except OSError as error:
            self._show_error(self.tr("Lecture impossible : {0}").format(error))
            return False
        return self.set_text(text)

    def add_row(self) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(f"B{row + 1}"))
        self.table.setCurrentCell(row, 1)

    def remove_rows(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
        self.update_summary()

    # ------------------------------------------------------------------
    def table_markers(self) -> list:
        """Bornes du tableau (les lignes vides sont ignorées)."""
        markers = []
        for row in range(self.table.rowCount()):
            cells = [self.table.item(row, c).text().strip() if self.table.item(row, c) else ""
                     for c in range(3)]
            if not any(cells):
                continue
            name = cells[0] or f"B{row + 1}"
            try:
                markers.append(Marker(name, parse_number(cells[1]), parse_number(cells[2])))
            except ValueError:
                raise LandError(self.tr("Borne {0} : coordonnées manquantes ou illisibles.")
                                .format(name)) from None
        return markers

    def _show_error(self, text: str) -> None:
        self.summary_label.setText("✖ " + text)
        self.summary_label.setStyleSheet("color: #b00020;")
        self.ok_button.setEnabled(False)

    def update_summary(self, *args) -> bool:
        """Recalcule l'aperçu ; retourne vrai si la parcelle peut être ajoutée."""
        self.markers = []
        try:
            markers = self.table_markers()
            if not markers:
                raise LandError(self.tr("Saisissez au moins 3 bornes."))
            report = parcel_report(markers)
        except LandError as error:
            self._show_error(str(error))
            return False
        self.markers = markers
        place = (self.tr("{0} ({1})").format(report.commune, report.department)
                 if report.commune else self.tr("hors des limites communales connues"))
        self.summary_label.setText(self.tr(
            "Surface : {0} ({1} m²)\nPérimètre : {2} m — {3} bornes\nCommune : {4}").format(
            format_area_haca(report.area), format_number(report.area, 2),
            format_number(report.perimeter, 2), len(markers), place))
        self.summary_label.setStyleSheet("color: #1b6b3a;")
        number = self.number_edit.text().strip()
        if not number:
            self.ok_button.setEnabled(False)
            return False
        if number in self.existing_numbers:
            self._show_error(self.tr("La parcelle n° {0} existe déjà.").format(number))
            return False
        self.ok_button.setEnabled(True)
        return True

    def accept(self) -> None:
        if self.update_summary():
            super().accept()

    @property
    def number(self) -> str:
        return self.number_edit.text().strip()

    @property
    def owner(self) -> str:
        return self.owner_edit.text().strip()

    @property
    def notes(self) -> str:
        return self.notes_edit.text().strip()

