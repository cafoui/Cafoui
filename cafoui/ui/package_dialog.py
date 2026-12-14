"""Dialogue « Paquet du projet » : le projet et ses données dans un dossier (module 18b)."""

import os

from qgis.core import QgsSettings
from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from cafoui.core.package import PackageError, package_project, safe_name
from cafoui.ui.editing import busy

PACKAGE_DIRECTORY_KEY = "cafoui/last_package_dir"


class PackageDialog(QDialog):
    """Choix du nom et du dossier ; « Créer » fabrique le paquet et affiche le bilan."""

    created = pyqtSignal(object)   # PackageReport

    def __init__(self, project, canvas=None, parent=None):
        super().__init__(parent)
        self.project = project
        self.canvas = canvas
        self.report = None
        self.setWindowTitle(self.tr("Paquet du projet"))
        self.setMinimumWidth(520)

        intro = QLabel(self.tr(
            "Copie le projet et toutes ses données dans un seul dossier, à emporter sur une "
            "clé USB ou à envoyer : il s'ouvre sur un autre PC, sans Internet. Les couches "
            "temporaires y sont enregistrées."), self)
        intro.setWordWrap(True)
        self.name_edit = QLineEdit(self)
        base = os.path.splitext(os.path.basename(project.fileName()))[0]
        self.name_edit.setText(base or self.tr("projet_cafoui"))
        self.folder_edit = QLineEdit(self)
        self.folder_edit.setText(QgsSettings().value(PACKAGE_DIRECTORY_KEY,
                                                     os.path.expanduser("~")))
        browse = QPushButton(self.tr("…"), self)
        browse.clicked.connect(self.browse)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(browse)
        self.zip_check = QCheckBox(self.tr("Créer aussi une archive ZIP (pour l'envoyer)"), self)
        self.report_label = QLabel(self)
        self.report_label.setWordWrap(True)

        form = QFormLayout()
        form.addRow(self.tr("Nom du paquet :"), self.name_edit)
        form.addRow(self.tr("Dans le dossier :"), folder_row)
        form.addRow(self.zip_check)

        self.buttons = QDialogButtonBox(self)
        self.create_button = self.buttons.addButton(self.tr("Créer le paquet"),
                                                    QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.addButton(self.tr("Fermer"), QDialogButtonBox.ButtonRole.RejectRole)
        self.buttons.accepted.connect(self.run)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addWidget(self.report_label)
        layout.addWidget(self.buttons)

    def browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, self.tr("Dossier du paquet"),
                                                  self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)

    def target_folder(self) -> str:
        return os.path.join(self.folder_edit.text().strip(),
                            safe_name(self.name_edit.text().strip()))

    def run(self):
        """Crée le paquet ; retourne le bilan, ou ``None`` en cas d'erreur."""
        parent = self.folder_edit.text().strip()
        if not parent or not os.path.isdir(parent):
            self._error(self.tr("Choisissez un dossier existant."))
            return None
        extent = crs = None
        if self.canvas is not None:
            extent = self.canvas.extent()
            crs = self.canvas.mapSettings().destinationCrs()
        try:
            with busy():
                report = package_project(self.project, parent, self.name_edit.text(),
                                         self.zip_check.isChecked(), extent, crs)
        except (PackageError, OSError) as error:
            self._error(str(error))
            return None
        QgsSettings().setValue(PACKAGE_DIRECTORY_KEY, parent)
        self.report = report
        self.report_label.setStyleSheet("")
        self.report_label.setText("<br>".join(report.lines()))
        self.create_button.setEnabled(False)
        self.created.emit(report)
        return report

    def _error(self, text: str) -> None:
        self.report_label.setStyleSheet("color: #b91c1c;")
        self.report_label.setText(text)
