"""Dialogue « Aller à une commune » : recherche tolérante (accents, tirets, casse)."""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)

from cafoui.core.benin import communes, find_communes


class CommuneDialog(QDialog):
    """Choix d'une commune du Bénin ; ``selected`` contient son nom officiel."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Aller à une commune"))
        self.selected = ""
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(self.tr("Nom de la commune (les accents ne sont pas obligatoires) :"),
                                self))
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText(self.tr("ex. Djougou, Seme, Abomey…"))
        self.search_edit.setClearButtonEnabled(True)
        layout.addWidget(self.search_edit)
        self.results = QListWidget(self)
        self.results.setMinimumHeight(220)
        layout.addWidget(self.results)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("Aller"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Annuler"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.search_edit.textChanged.connect(self.update_results)
        self.search_edit.returnPressed.connect(self.accept)
        self.results.itemDoubleClicked.connect(lambda _item: self.accept())
        self.update_results("")

    def update_results(self, text: str) -> None:
        self.results.clear()
        matches = find_communes(text, limit=77) if text.strip() else list(communes())
        for commune in matches:
            item = QListWidgetItem(f"{commune.name}  ({commune.department})", self.results)
            item.setData(Qt.ItemDataRole.UserRole, commune.name)
        if self.results.count():
            self.results.setCurrentRow(0)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            self.results.count() > 0)

    def accept(self) -> None:
        item = self.results.currentItem()
        if item is None:
            return
        self.selected = item.data(Qt.ItemDataRole.UserRole)
        super().accept()
