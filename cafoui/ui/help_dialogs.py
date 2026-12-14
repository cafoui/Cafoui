"""Aide hors ligne : guide de démarrage, diagnostic de l'installation, « À propos »."""

import os

from qgis.PyQt.QtCore import Qt, QUrl
from qgis.PyQt.QtGui import QDesktopServices, QFontDatabase
from qgis.PyQt.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
)

from cafoui import __version__, translations
from cafoui.errors import environment_text, log_directory
from cafoui.resources import resource_path
from cafoui.ui.icons import app_icon, full_logo


def guide_path(language: str = None) -> str:
    """Guide dans la langue de l'interface, sinon en français."""
    language = language or translations.current_language()
    path = resource_path("help", f"guide_{language}.html")
    return path if os.path.exists(path) else resource_path("help", "guide_fr.html")


class HelpDialog(QDialog):
    """Guide de démarrage (F1), lu depuis un fichier local : aucune connexion."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Guide de démarrage"))
        self.resize(760, 640)
        layout = QVBoxLayout(self)
        self.browser = QTextBrowser(self)
        self.browser.setOpenExternalLinks(False)
        self.browser.setSource(QUrl.fromLocalFile(guide_path()))
        layout.addWidget(self.browser)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Fermer"))
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)


class DiagnosticDialog(QDialog):
    """Résultat du diagnostic de l'installation, à copier dans une demande d'aide."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Diagnostic de l'installation"))
        self.resize(720, 520)
        layout = QVBoxLayout(self)
        self.text = QPlainTextEdit(self)
        self.text.setReadOnly(True)
        self.text.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        layout.addWidget(self.text)
        row = QHBoxLayout()
        self.copy_button = QPushButton(self.tr("Copier"), self)
        self.copy_button.clicked.connect(self.copy)
        self.log_button = QPushButton(self.tr("Ouvrir le dossier du journal"), self)
        self.log_button.clicked.connect(open_log_folder)
        close_button = QPushButton(self.tr("Fermer"), self)
        close_button.clicked.connect(self.close)
        row.addWidget(self.copy_button)
        row.addWidget(self.log_button)
        row.addStretch(1)
        row.addWidget(close_button)
        layout.addLayout(row)
        self.refresh()

    def refresh(self) -> None:
        from cafoui.diagnostic import report, run_checks

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.text.setPlainText(report(run_checks()))
        finally:
            QApplication.restoreOverrideCursor()

    def copy(self) -> None:
        QApplication.clipboard().setText(self.text.toPlainText())


def open_log_folder() -> bool:
    """Ouvre le dossier du journal dans l'explorateur de fichiers."""
    return QDesktopServices.openUrl(QUrl.fromLocalFile(log_directory()))


class AboutDialog(QDialog):
    """Version, licence (GPL v3) et crédits."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("À propos de CGIS"))
        self.resize(560, 560)
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        logo = QLabel(self)
        logo.setObjectName("logo")
        banner = full_logo(380)
        if banner is not None:
            # Logo complet : symbole, « CGIS », nom complet et slogan.
            logo.setPixmap(banner)
            layout.addWidget(logo, 0, Qt.AlignmentFlag.AlignHCenter)
            title = QLabel(self.tr("<p align=\"center\"><b>Version {0}</b><br>"
                                   "Noël Précieux C. AMOUSSOU (Cafoui), géomaticien</p>")
                           .format(__version__), self)
            layout.addWidget(title)
        else:
            logo.setPixmap(app_icon().pixmap(64, 64))
            header.addWidget(logo, 0, Qt.AlignmentFlag.AlignTop)
            title = QLabel(self.tr("<h2>CGIS {0}</h2><p>Cafoui Système d'Information "
                                   "Géographique</p><p>Le SIG intelligent, made in Bénin</p>"
                                   "<p>Noël Précieux C. AMOUSSOU (Cafoui), géomaticien</p>")
                           .format(__version__), self)
            header.addWidget(title, 1)
            layout.addLayout(header)

        self.browser = QTextBrowser(self)
        self.browser.setOpenExternalLinks(True)
        self.browser.setHtml(self.credits_html())
        layout.addWidget(self.browser)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Fermer"))
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)

    def credits_html(self) -> str:
        parts = [
            "<h3>" + self.tr("Licence") + "</h3>",
            "<p>" + self.tr(
                "CGIS est un logiciel libre : vous pouvez le redistribuer et le modifier "
                "selon les termes de la Licence publique générale GNU, version 3 ou (à votre "
                "choix) toute version ultérieure. Il est distribué dans l'espoir qu'il sera "
                "utile, mais SANS AUCUNE GARANTIE, sans même la garantie implicite de qualité "
                "marchande ou d'adéquation à un usage particulier. Texte de la licence : "
                "<a href=\"https://www.gnu.org/licenses/gpl-3.0.html\">gnu.org/licenses</a>.")
            + "</p>",
            "<h3>" + self.tr("Construit avec") + "</h3><ul>",
            "<li>" + self.tr("QGIS (moteur SIG) — GPL v2 ou ultérieure") + "</li>",
            "<li>" + self.tr("GDAL/OGR, PROJ, GEOS — formats, projections, géométrie") + "</li>",
            "<li>" + self.tr("Qt et PyQt — interface") + "</li>",
            "</ul>",
            "<h3>" + self.tr("Données") + "</h3><ul>",
            "<li>" + self.tr("Limites du Bénin : geoBoundaries (Runfola et al., 2020), "
                             "CC BY 4.0 ; communes : domaine public.") + "</li>",
            "<li>" + self.tr("Fond OpenStreetMap (si utilisé) : © contributeurs "
                             "OpenStreetMap, licence ODbL.") + "</li>",
            "</ul>",
            "<h3>" + self.tr("Kpanlingan") + "</h3>",
            "<p>" + self.tr("L'assistant facultatif utilise l'IA Claude d'Anthropic, par "
                            "Internet. Seule la description du projet est envoyée.") + "</p>",
            "<h3>" + self.tr("Icônes") + "</h3>",
            "<p>" + self.tr("Dessins originaux de CGIS, GPL v3.") + "</p>",
            "<h3>" + self.tr("Versions") + "</h3>",
            f"<p><small>{environment_text()}</small></p>",
        ]
        return "\n".join(parts)
