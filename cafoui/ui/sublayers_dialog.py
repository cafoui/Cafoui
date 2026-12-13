"""Choix des couches à ouvrir dans un fichier qui en contient plusieurs (GeoPackage, GPX, KML)."""

import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from cafoui.core.layers import checked_by_default, sublayer_label


class SublayersDialog(QDialog):
    """Liste à cocher des couches d'un fichier (cochées par défaut, sauf les
    points des traces d'un GPX, redondants avec les traces)."""

    def __init__(self, path: str, details: list, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Choisir les couches à ajouter"))
        self.resize(420, 360)

        label = QLabel(self.tr("Le fichier « {0} » contient plusieurs couches :")
                       .format(os.path.basename(path)))
        label.setWordWrap(True)

        self.list_widget = QListWidget(self)
        for detail in details:
            text = sublayer_label(detail, path)
            count = detail.featureCount()
            if count >= 0:
                text = self.tr("{0}  ({1} entités)").format(text, count)
            item = QListWidgetItem(text, self.list_widget)
            item.setData(Qt.ItemDataRole.UserRole, detail.name())
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if checked_by_default(detail, path)
                               else Qt.CheckState.Unchecked)

        toggle = QPushButton(self.tr("Tout cocher / décocher"), self)
        toggle.clicked.connect(self._toggle_all)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("Ajouter"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Annuler"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(label)
        layout.addWidget(self.list_widget)
        layout.addWidget(toggle)
        layout.addWidget(buttons)

    def _items(self):
        return [self.list_widget.item(i) for i in range(self.list_widget.count())]

    def _toggle_all(self) -> None:
        items = self._items()
        all_checked = all(item.checkState() == Qt.CheckState.Checked for item in items)
        state = Qt.CheckState.Unchecked if all_checked else Qt.CheckState.Checked
        for item in items:
            item.setCheckState(state)

    def selected_names(self) -> list:
        return [item.data(Qt.ItemDataRole.UserRole) for item in self._items()
                if item.checkState() == Qt.CheckState.Checked]
