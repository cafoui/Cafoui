"""Ruban à onglets.

Organisation : Ruban → onglets (``RibbonTab``) → groupes (``RibbonGroup``)
→ boutons. Chaque bouton affiche une ``QAction`` : l'action porte le texte,
l'icône, l'infobulle et l'état (actif, coché) ; le bouton se met à jour
automatiquement quand l'action change. La même action peut ainsi servir
dans le ruban, un menu contextuel ou un raccourci clavier.
"""

from qgis.PyQt.QtCore import QSize, Qt
from qgis.PyQt.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

# Feuille de style légère, propre à Cafoui.
RIBBON_STYLE = """
QTabWidget#Ribbon::pane { border-top: 1px solid #c8c8c8; background: #fafafa; }
QTabBar::tab { padding: 5px 14px; }
QTabBar::tab:selected { color: #1b6b3a; border-bottom: 2px solid #1b6b3a; }
QFrame#RibbonGroup { border-right: 1px solid #dcdcdc; }
QLabel#RibbonGroupTitle { color: #606060; font-size: 8pt; }
QToolButton { padding: 2px; }
"""

LARGE_ICON = QSize(32, 32)


class RibbonGroup(QFrame):
    """Groupe de boutons avec un titre en bas (ex. « Navigation »)."""

    def __init__(self, title: str, parent: QWidget = None):
        super().__init__(parent)
        self.setObjectName("RibbonGroup")
        self._buttons = QHBoxLayout()
        self._buttons.setContentsMargins(0, 0, 0, 0)
        self._buttons.setSpacing(2)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("RibbonGroupTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 2, 6, 2)
        layout.setSpacing(1)
        layout.addLayout(self._buttons)
        layout.addStretch(1)
        layout.addWidget(self.title_label)

    def title(self) -> str:
        return self.title_label.text()

    def add_action(self, action) -> QToolButton:
        """Ajoute un grand bouton (icône au-dessus du texte) pour ``action``."""
        button = QToolButton(self)
        button.setDefaultAction(action)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        button.setIconSize(LARGE_ICON)
        button.setAutoRaise(True)
        button.setMinimumWidth(64)
        self._buttons.addWidget(button)
        return button

    def actions_list(self) -> list:
        """Retourne les actions des boutons du groupe, dans l'ordre."""
        return [
            self._buttons.itemAt(i).widget().defaultAction()
            for i in range(self._buttons.count())
        ]


class RibbonTab(QWidget):
    """Contenu d'un onglet : une rangée de groupes alignés à gauche."""

    def __init__(self, parent: QWidget = None):
        super().__init__(parent)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(2, 2, 2, 2)
        self._layout.setSpacing(0)
        self._layout.addStretch(1)
        self._groups = []

    def add_group(self, title: str) -> RibbonGroup:
        group = RibbonGroup(title, self)
        # On insère avant l'espace extensible final pour garder les groupes à gauche.
        self._layout.insertWidget(self._layout.count() - 1, group)
        self._groups.append(group)
        return group

    def groups(self) -> list:
        return list(self._groups)


class Ribbon(QTabWidget):
    """Le ruban : un ensemble d'onglets thématiques."""

    def __init__(self, parent: QWidget = None):
        super().__init__(parent)
        self.setObjectName("Ribbon")
        self.setDocumentMode(False)
        self.setStyleSheet(RIBBON_STYLE)
        # Le ruban ne prend que la hauteur dont il a besoin.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._tabs = {}

    def add_tab(self, key: str, title: str) -> RibbonTab:
        """Ajoute un onglet. ``key`` est un identifiant interne stable, non traduit."""
        tab = RibbonTab(self)
        tab.setObjectName(f"RibbonTab_{key}")
        self.addTab(tab, title)
        self._tabs[key] = tab
        return tab

    def tab(self, key: str) -> RibbonTab:
        return self._tabs[key]

    def tab_titles(self) -> list:
        return [self.tabText(i) for i in range(self.count())]
