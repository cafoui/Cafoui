"""Saisie d'une expression QGIS, avec aide en français.

Utilisé par la calculatrice de champs et la sélection par expression :
- liste des champs (double-clic pour insérer) ;
- boutons d'opérateurs ;
- liste courte de fonctions décrites en français ;
- vérification en direct et aperçu du résultat sur la première entité ;
- bouton « Éditeur avancé… » ouvrant le générateur d'expressions de QGIS.
"""

from qgis.core import QgsExpression, QgsVectorLayer
from qgis.gui import QgsExpressionBuilderDialog
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QTextCursor
from qgis.PyQt.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from cafoui.core.attributes import FieldEditError, check_expression, preview_expression
from cafoui.core.formatting import format_value

OPERATORS = ["+", "-", "*", "/", "=", "<>", "<", ">", "(", ")", "||", "AND", "OR", "NOT"]


class ExpressionWidget(QWidget):
    """Zone d'expression avec champs, opérateurs, fonctions et vérification."""

    validity_changed = pyqtSignal(bool)

    def __init__(self, layer: QgsVectorLayer, parent=None, preview: bool = True):
        super().__init__(parent)
        self.layer = layer
        self._preview = preview
        self._valid = False

        self.editor = QPlainTextEdit(self)
        self.editor.setPlaceholderText(self.tr('Exemple : "population" / "superficie"'))
        self.editor.setMaximumHeight(90)
        self.editor.textChanged.connect(self.validate)

        self.fields_list = QListWidget(self)
        for name in layer.fields().names():
            QListWidgetItem(name, self.fields_list)
        self.fields_list.itemDoubleClicked.connect(
            lambda item: self.insert(QgsExpression.quotedColumnRef(item.text()))
        )
        self.fields_list.setToolTip(self.tr("Double-cliquer pour insérer le champ"))
        self.fields_list.setMinimumHeight(120)

        self.functions_list = QListWidget(self)
        for text, description in self._functions():
            item = QListWidgetItem(description, self.functions_list)
            item.setData(Qt.ItemDataRole.UserRole, text)
        self.functions_list.itemDoubleClicked.connect(
            lambda item: self.insert(item.data(Qt.ItemDataRole.UserRole))
        )
        self.functions_list.setToolTip(self.tr("Double-cliquer pour insérer la fonction"))
        self.functions_list.setMinimumHeight(120)

        operators = QGridLayout()
        for index, operator in enumerate(OPERATORS):
            button = QToolButton(self)
            button.setText(operator)
            button.setMinimumWidth(36)
            button.clicked.connect(lambda _checked=False, op=operator: self.insert(f" {op} "))
            operators.addWidget(button, index // 7, index % 7)

        self.advanced_button = QPushButton(self.tr("Éditeur avancé…"), self)
        self.advanced_button.setToolTip(
            self.tr("Ouvrir le générateur d'expressions complet de QGIS")
        )
        self.advanced_button.clicked.connect(self.open_advanced_editor)

        self.status_label = QLabel(self)
        self.status_label.setWordWrap(True)

        lists = QHBoxLayout()
        fields_box = QVBoxLayout()
        fields_box.addWidget(QLabel(self.tr("Champs")))
        fields_box.addWidget(self.fields_list)
        functions_box = QVBoxLayout()
        functions_box.addWidget(QLabel(self.tr("Fonctions")))
        functions_box.addWidget(self.functions_list)
        lists.addLayout(fields_box, 1)
        lists.addLayout(functions_box, 2)

        bottom = QHBoxLayout()
        bottom.addLayout(operators)
        bottom.addStretch(1)
        bottom.addWidget(self.advanced_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.editor)
        layout.addLayout(bottom)
        layout.addLayout(lists, 1)
        layout.addWidget(self.status_label)
        self.validate()

    def _functions(self) -> list:
        """Fonctions proposées : (texte inséré, description en français)."""
        return [
            ("round(", self.tr("round(valeur, décimales) — arrondit un nombre")),
            ("abs(", self.tr("abs(valeur) — valeur absolue")),
            ("to_int(", self.tr("to_int(valeur) — convertit en nombre entier")),
            ("to_real(", self.tr("to_real(valeur) — convertit en nombre décimal")),
            ("to_string(", self.tr("to_string(valeur) — convertit en texte")),
            ("upper(", self.tr("upper(texte) — met en MAJUSCULES")),
            ("lower(", self.tr("lower(texte) — met en minuscules")),
            ("title(", self.tr("title(texte) — Majuscule À Chaque Mot")),
            ("trim(", self.tr("trim(texte) — retire les espaces au début et à la fin")),
            ("concat(", self.tr("concat(a, b, …) — met des textes bout à bout")),
            ("replace(", self.tr("replace(texte, avant, après) — remplace un morceau de texte")),
            ("substr(", self.tr("substr(texte, début, longueur) — extrait un morceau de texte")),
            ("length(", self.tr("length(texte) — nombre de caractères")),
            ("coalesce(", self.tr("coalesce(a, b, …) — première valeur non vide")),
            ("if(", self.tr("if(condition, si vrai, si faux) — choisit selon une condition")),
            ("now()", self.tr("now() — date et heure actuelles")),
            ("@row_number", self.tr("@row_number — numéro de ligne (1, 2, 3…)")),
        ]

    # ------------------------------------------------------------------
    def expression(self) -> str:
        return self.editor.toPlainText().strip()

    def set_expression(self, text: str) -> None:
        self.editor.setPlainText(text)

    def insert(self, text: str) -> None:
        cursor = self.editor.textCursor()
        cursor.insertText(text)
        self.editor.setTextCursor(cursor)
        self.editor.setFocus()

    def is_valid(self) -> bool:
        return self._valid

    def validate(self) -> bool:
        """Vérifie l'expression et affiche le résultat (ou l'erreur)."""
        text = self.expression()
        valid = False
        if not text:
            self.status_label.setText(self.tr("Saisissez une expression."))
            self.status_label.setStyleSheet("color: #606060;")
        else:
            try:
                if self._preview:
                    value = preview_expression(self.layer, text)
                    self.status_label.setText(
                        self.tr("✔ Expression correcte — aperçu sur la première entité : {0}")
                        .format(format_value(value) if value is not None else self.tr("(aucune entité)"))
                    )
                else:
                    check_expression(self.layer, text)
                    self.status_label.setText(self.tr("✔ Expression correcte"))
                self.status_label.setStyleSheet("color: #1b6b3a;")
                valid = True
            except FieldEditError as error:
                self.status_label.setText("✖ " + str(error))
                self.status_label.setStyleSheet("color: #b00020;")
        if valid != self._valid:
            self._valid = valid
            self.validity_changed.emit(valid)
        self._valid = valid
        return valid

    def open_advanced_editor(self) -> None:
        dialog = QgsExpressionBuilderDialog(self.layer, self.expression(), self)
        dialog.setWindowTitle(self.tr("Éditeur d'expressions avancé"))
        if dialog.exec():
            self.set_expression(dialog.expressionText())
            self.editor.moveCursor(QTextCursor.MoveOperation.End)
