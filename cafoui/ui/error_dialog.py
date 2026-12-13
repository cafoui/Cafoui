"""Boîte de dialogue des erreurs imprévues : message en français et rapport à copier."""

from qgis.PyQt.QtWidgets import QApplication, QMessageBox

from cafoui.errors import log_path


class ErrorDialog(QMessageBox):
    """« Une erreur inattendue s'est produite » : Cafoui continue de fonctionner."""

    def __init__(self, message: str, report: str, parent=None):
        super().__init__(parent)
        self.report = report
        self.setIcon(QMessageBox.Icon.Critical)
        self.setWindowTitle(self.tr("Erreur inattendue"))
        self.setText(self.tr("Une erreur inattendue s'est produite."))
        lines = [self.tr("Erreur : {0}").format(message), "",
                 self.tr("Cafoui continue de fonctionner, mais par prudence enregistrez "
                         "votre projet. Si l'erreur se répète, copiez le rapport et "
                         "joignez-le à votre demande d'aide.")]
        path = log_path()
        if path:
            lines += ["", self.tr("Journal : {0}").format(path)]
        self.setInformativeText("\n".join(lines))
        self.setDetailedText(report)
        self.copy_button = self.addButton(self.tr("Copier le rapport"),
                                          QMessageBox.ButtonRole.ActionRole)
        self.copy_button.clicked.connect(self.copy_report)
        self.addButton(self.tr("Fermer"), QMessageBox.ButtonRole.RejectRole)

    def copy_report(self) -> None:
        QApplication.clipboard().setText(self.report)


def show_error(parent, message: str, report: str) -> None:
    """Présentation utilisée par ``ErrorReporter`` dans l'application."""
    ErrorDialog(message, report, parent).exec()
