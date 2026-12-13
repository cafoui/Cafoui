"""Dialogue « Aller à des coordonnées » : saisie, conversion et déplacement.

On tape un point dans l'une des trois notations (UTM 31N, degrés décimaux,
degrés-minutes-secondes) ; le dialogue l'affiche aussitôt dans les deux autres.
Changer de notation réécrit les champs : le dialogue sert aussi de convertisseur.
Le bouton « Aller » centre la carte sur le point sans fermer le dialogue.
"""

from html import escape

from qgis.core import QgsCoordinateReferenceSystem, QgsPointXY
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)

from cafoui.core.coordinates import (
    CoordinateError,
    format_dms,
    parse_point,
    point_report,
    transform_point,
    utm_crs,
    wgs84_crs,
)
from cafoui.core.formatting import format_number


class CoordinatesDialog(QDialog):
    """Saisie d'un point ; émet ``go_requested(point, scr)`` sur « Aller »."""

    go_requested = pyqtSignal(object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Aller à des coordonnées"))
        self.setMinimumWidth(460)

        self.notation_combo = QComboBox(self)
        self.notation_combo.addItem(self.tr("UTM 31N, en mètres (EPSG:32631)"), "utm")
        self.notation_combo.addItem(self.tr("Degrés décimaux (WGS 84)"), "degrees")
        self.notation_combo.addItem(self.tr("Degrés, minutes, secondes (WGS 84)"), "dms")
        self.x_edit = QLineEdit(self)
        self.y_edit = QLineEdit(self)
        for edit in (self.x_edit, self.y_edit):
            edit.setClearButtonEnabled(True)
        self.x_label = QLabel(self)
        self.y_label = QLabel(self)

        form = QFormLayout()
        form.addRow(self.tr("Notation :"), self.notation_combo)
        form.addRow(self.x_label, self.x_edit)
        form.addRow(self.y_label, self.y_edit)

        self.result_label = QLabel(self)
        self.result_label.setWordWrap(True)
        self.result_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.result_label.setMinimumHeight(72)
        self.warning_label = QLabel(self)
        self.warning_label.setWordWrap(True)
        self.warning_label.setStyleSheet("color: #b45309;")

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Fermer"))
        self.go_button = self.buttons.addButton(self.tr("Aller"),
                                                QDialogButtonBox.ButtonRole.ActionRole)
        self.copy_button = self.buttons.addButton(self.tr("Copier"),
                                                  QDialogButtonBox.ButtonRole.ActionRole)
        self.copy_button.setToolTip(self.tr("Copier le point dans les trois notations"))
        self.go_button.setDefault(True)
        self.buttons.rejected.connect(self.reject)
        self.go_button.clicked.connect(self.go)
        self.copy_button.clicked.connect(self.copy)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.result_label)
        layout.addWidget(self.warning_label)
        layout.addWidget(self.buttons)

        self._notation = "utm"
        # Dernier point écrit par le dialogue lui-même, en pleine précision :
        # passer par les DMS (arrondis au centième de seconde) ne le dégrade pas.
        self._written = None
        self.notation_combo.currentIndexChanged.connect(self._on_notation_changed)
        self.x_edit.textChanged.connect(self.update_result)
        self.y_edit.textChanged.connect(self.update_result)
        self.x_edit.returnPressed.connect(self.go)
        self.y_edit.returnPressed.connect(self.go)
        self._update_labels()
        self.update_result()

    # ------------------------------------------------------------------
    def notation(self) -> str:
        return self.notation_combo.currentData()

    def crs(self) -> QgsCoordinateReferenceSystem:
        return utm_crs() if self.notation() == "utm" else wgs84_crs()

    def _update_labels(self) -> None:
        if self.notation() == "utm":
            self.x_label.setText(self.tr("X (est) :"))
            self.y_label.setText(self.tr("Y (nord) :"))
            self.x_edit.setPlaceholderText(self.tr("ex. 431 250,50"))
            self.y_edit.setPlaceholderText(self.tr("ex. 705 120,30"))
        else:
            self.x_label.setText(self.tr("Longitude :"))
            self.y_label.setText(self.tr("Latitude :"))
            self.x_edit.setPlaceholderText(self.tr("ex. 2,4183 ou 2°25'05\" E"))
            self.y_edit.setPlaceholderText(self.tr("ex. 6,3654 ou 6°21'55\" N"))

    def _on_notation_changed(self) -> None:
        """Réécrit le point saisi dans la nouvelle notation (si lisible)."""
        old_crs = utm_crs() if self._notation == "utm" else wgs84_crs()
        try:
            point = parse_point(self.x_edit.text(), self.y_edit.text(), old_crs)
        except CoordinateError:
            point = None
        self._notation = self.notation()
        self._update_labels()
        if point is not None:
            self.set_point(point, old_crs)
        self.update_result()

    def set_point(self, point: QgsPointXY, crs: QgsCoordinateReferenceSystem) -> None:
        """Remplit les champs avec ``point`` (exprimé dans ``crs``)."""
        try:
            point = transform_point(point, crs, self.crs())
        except CoordinateError:
            return
        notation = self.notation()
        if notation == "utm":
            x_text, y_text = format_number(point.x(), 2), format_number(point.y(), 2)
        elif notation == "degrees":
            x_text, y_text = format_number(point.x(), 6), format_number(point.y(), 6)
        else:
            x_text, y_text = format_dms(point.x(), "lon", 2), format_dms(point.y(), "lat", 2)
        self.x_edit.setText(x_text)
        self.y_edit.setText(y_text)
        self._written = (x_text, y_text, QgsPointXY(point))

    def current_point(self) -> QgsPointXY:
        """Point saisi, dans ``self.crs()`` ; lève ``CoordinateError`` sinon."""
        if self._written and self._written[:2] == (self.x_edit.text(), self.y_edit.text()):
            return QgsPointXY(self._written[2])
        return parse_point(self.x_edit.text(), self.y_edit.text(), self.crs())

    def update_result(self) -> None:
        self.warning_label.clear()
        if not self.x_edit.text().strip() and not self.y_edit.text().strip():
            self.result_label.setText(self.tr("Saisissez un point pour le voir converti."))
            self._enable(False)
            return
        try:
            report = point_report(self.current_point(), self.crs())
        except CoordinateError as error:
            self.result_label.setText(str(error))
            self._enable(False)
            return
        # En HTML, les espaces multiples se fondent : on les rend insécables.
        self.result_label.setText("<br>".join(
            f"<b>{escape(label)}</b> : {escape(value).replace(' ', '&nbsp;')}"
            for label, value in report.lines()))
        if not report.inside_benin:
            self.warning_label.setText(self.tr(
                "Ce point est hors du Bénin : X et Y sont-ils inversés ?"))
        self._enable(True)

    def _enable(self, enabled: bool) -> None:
        self.go_button.setEnabled(enabled)
        self.copy_button.setEnabled(enabled)

    # ------------------------------------------------------------------
    def go(self) -> bool:
        try:
            point = self.current_point()
        except CoordinateError:
            return False
        self.go_requested.emit(point, self.crs())
        return True

    def copy(self) -> str:
        try:
            text = point_report(self.current_point(), self.crs()).text()
        except CoordinateError:
            return ""
        QApplication.clipboard().setText(text)
        return text

