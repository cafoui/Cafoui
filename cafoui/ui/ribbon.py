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
    QScrollArea,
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
QToolButton#RibbonSmallButton { padding: 0px 3px; }
"""

LARGE_ICON = QSize(32, 32)
SMALL_ICON = QSize(16, 16)


class _RibbonButton(QToolButton):
    """Grand bouton du ruban, toujours à sa taille naturelle.

    Le texte n'est donc jamais tronqué (« No…au ») : si la fenêtre est trop
    étroite, c'est l'onglet qui défile (voir ``_TabScroll``).
    """

    MIN_WIDTH = 64

    def __init__(self, parent: QWidget = None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(max(hint.width(), self.MIN_WIDTH), hint.height())

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()


class RibbonGroup(QFrame):
    """Groupe de boutons avec un titre en bas (ex. « Navigation »)."""

    def __init__(self, title: str, parent: QWidget = None):
        super().__init__(parent)
        self.setObjectName("RibbonGroup")
        self._buttons = QHBoxLayout()
        self._buttons.setContentsMargins(0, 0, 0, 0)
        self._buttons.setSpacing(2)
        self._actions = []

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
        button = _RibbonButton(self)
        button.setDefaultAction(action)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        button.setIconSize(LARGE_ICON)
        button.setAutoRaise(True)
        self._buttons.addWidget(button)
        self._actions.append(action)
        return button

    def add_small_actions(self, actions) -> list:
        """Ajoute une colonne de petits boutons (3 au plus), icône à gauche du texte.

        Pour les commandes secondaires : le ruban reste assez court pour les
        écrans de portable (1366 pixels de large).
        """
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        buttons = []
        for action in actions:
            button = QToolButton(self)
            button.setObjectName("RibbonSmallButton")
            button.setDefaultAction(action)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setIconSize(SMALL_ICON)
            button.setAutoRaise(True)
            button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
            # Trois petits boutons ≈ la hauteur d'un grand.
            button.setFixedHeight(max(SMALL_ICON.height(), button.fontMetrics().height()) + 4)
            column.addWidget(button)
            buttons.append(button)
            self._actions.append(action)
        column.addStretch(1)
        self._buttons.addLayout(column)
        return buttons

    def actions_list(self) -> list:
        """Retourne les actions des boutons du groupe, dans l'ordre."""
        return list(self._actions)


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


class _TabScroll(QScrollArea):
    """Zone défilante horizontale autour d'un onglet trop large pour la fenêtre.

    Sa hauteur suit celle de l'onglet, plus la barre de défilement seulement
    quand elle est nécessaire. La molette fait défiler de gauche à droite.
    """

    def __init__(self, tab: QWidget, parent: QWidget = None):
        super().__init__(parent)
        self.setWidget(tab)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._needs_bar = False

    def _bar_needed(self) -> bool:
        return self.widget().minimumSizeHint().width() > self.viewport().width()

    def sizeHint(self) -> QSize:
        hint = self.widget().sizeHint()
        bar = self.horizontalScrollBar().sizeHint().height() if self._bar_needed() else 0
        return QSize(hint.width(), hint.height() + bar)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.sizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        needed = self._bar_needed()
        if needed != self._needs_bar:
            self._needs_bar = needed
            self.updateGeometry()

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta()
        step = delta.y() or delta.x()
        bar = self.horizontalScrollBar()
        bar.setValue(bar.value() - step)
        event.accept()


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
        self.addTab(_TabScroll(tab, self), title)
        self._tabs[key] = tab
        return tab

    def tab(self, key: str) -> RibbonTab:
        return self._tabs[key]

    def tab_at(self, index: int) -> RibbonTab:
        """Onglet à la position ``index`` (sans la zone défilante qui l'entoure)."""
        return self.widget(index).widget()

    def show_tab(self, key: str) -> None:
        """Affiche l'onglet ``key``."""
        self.setCurrentWidget(self._tabs[key].parentWidget().parentWidget())

    def tab_titles(self) -> list:
        return [self.tabText(i) for i in range(self.count())]
