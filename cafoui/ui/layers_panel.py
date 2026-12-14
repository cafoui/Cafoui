"""Panneau « Contenu » : la liste des couches du projet.

On s'appuie sur trois briques de QGIS :
- l'arbre des couches (``QgsLayerTree``), stocké dans le projet ;
- le modèle (``QgsLayerTreeModel``), qui l'expose à Qt ;
- la vue (``QgsLayerTreeView``), qui l'affiche (cases à cocher, glisser-déposer).
La synchronisation avec le canevas est faite par la fenêtre principale.

Un clic droit sur une couche ouvre un menu : Ouvrir la table attributaire,
Symbologie…, Zoomer sur la couche, Exporter…, Renommer, Supprimer.
Un double-clic sur une couche ouvre sa symbologie (F2 pour la renommer).
"""

from qgis.core import QgsLayerTreeModel, QgsMapLayer, QgsProject, QgsVectorLayer
from qgis.gui import QgsLayerTreeView, QgsLayerTreeViewMenuProvider
from qgis.PyQt.QtCore import QEvent, Qt, pyqtSignal
from qgis.PyQt.QtWidgets import QAbstractItemView, QDockWidget, QMenu, QWidget

from cafoui.core.layers import is_basemap
from cafoui.ui.icons import icon


class _MenuProvider(QgsLayerTreeViewMenuProvider):
    """Fournit le menu contextuel de la vue (QGIS appelle createContextMenu)."""

    def __init__(self, panel):
        super().__init__()
        self._panel = panel

    def createContextMenu(self):
        return self._panel.create_context_menu()


class LayersPanel(QDockWidget):
    """Panneau ancrable affichant l'arbre des couches d'un projet."""

    # Émis quand l'utilisateur demande « Zoomer sur la couche ».
    zoom_to_layer_requested = pyqtSignal(QgsMapLayer)
    # Émis quand l'utilisateur demande « Ouvrir la table attributaire ».
    open_table_requested = pyqtSignal(QgsMapLayer)
    # Émis quand l'utilisateur demande « Exporter… ».
    export_requested = pyqtSignal(QgsMapLayer)
    # Émis quand l'utilisateur demande la symbologie (menu ou double-clic).
    style_requested = pyqtSignal(QgsMapLayer)

    def __init__(self, project: QgsProject, parent: QWidget = None):
        super().__init__(parent)
        # self.tr() n'est utilisable qu'après l'appel à super().__init__().
        self.setWindowTitle(self.tr("Contenu"))
        self.setObjectName("LayersPanel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )
        self.project = project
        # Fonction appelée avant de retirer des couches ; retourne False pour annuler.
        self.confirm_removal = lambda layers: True

        self.model = QgsLayerTreeModel(project.layerTreeRoot(), self)
        flags = (
            QgsLayerTreeModel.Flag.AllowNodeReorder
            | QgsLayerTreeModel.Flag.AllowNodeRename
            | QgsLayerTreeModel.Flag.AllowNodeChangeVisibility
            | QgsLayerTreeModel.Flag.ShowLegendAsTree
            | QgsLayerTreeModel.Flag.UseEmbeddedWidgets
        )
        self.model.setFlags(flags)

        self.view = QgsLayerTreeView(self)
        self.view.setModel(self.model)
        self.view.setObjectName("LayersTreeView")
        self.setWidget(self.view)

        # On garde une référence Python au fournisseur de menu.
        self._menu_provider = _MenuProvider(self)
        self.view.setMenuProvider(self._menu_provider)
        # Double-clic : symbologie de la couche (le renommage reste sur F2 et le menu).
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed)
        self.view.doubleClicked.connect(self._on_double_click)
        # F2 sert aussi à parler à Kpanlingan : dans cette liste, il garde son sens
        # habituel (renommer la couche).
        self.view.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if (watched is self.view and event.type() == QEvent.Type.ShortcutOverride
                and event.key() == Qt.Key.Key_F2 and self.view.currentIndex().isValid()):
            event.accept()      # la touche va à la liste, pas au raccourci de la fenêtre
        return super().eventFilter(watched, event)

    def _on_double_click(self, index) -> None:
        layer = self.view.layerForIndex(index)
        if layer is not None and not is_basemap(layer):
            self.style_requested.emit(layer)

    def selected_layers(self) -> list:
        return self.view.selectedLayers()

    def create_context_menu(self):
        """Construit le menu contextuel de la couche courante (ou ``None``)."""
        layer = self.view.currentLayer()
        if layer is None:
            return None
        menu = QMenu(self)
        if isinstance(layer, QgsVectorLayer):
            table = menu.addAction(icon("table"),
                                   self.tr("Ouvrir la table attributaire"))
            table.triggered.connect(lambda: self.open_table_requested.emit(layer))
        if not is_basemap(layer):
            style = menu.addAction(icon("symbology"), self.tr("Symbologie…"))
            style.triggered.connect(lambda: self.style_requested.emit(layer))
        zoom = menu.addAction(icon("zoom_layer"), self.tr("Zoomer sur la couche"))
        zoom.triggered.connect(lambda: self.zoom_to_layer_requested.emit(layer))
        # Un fond de carte couvre le monde entier : zoomer dessus n'a pas de sens.
        zoom.setEnabled(not is_basemap(layer))
        if isinstance(layer, QgsVectorLayer):
            export = menu.addAction(icon("file_save_as"), self.tr("Exporter…"))
            export.triggered.connect(lambda: self.export_requested.emit(layer))
        rename = menu.addAction(self.tr("Renommer"))
        rename.triggered.connect(self.view.defaultActions().renameGroupOrLayer)
        menu.addSeparator()
        remove = menu.addAction(icon("remove_layer"), self.tr("Supprimer"))
        remove.triggered.connect(self.remove_selected_layers)
        return menu

    def remove_selected_layers(self) -> None:
        """Retire les couches sélectionnées du projet (les fichiers ne sont pas touchés)."""
        layers = [layer for layer in (self.selected_layers() or [self.view.currentLayer()])
                  if layer is not None]
        if layers and self.confirm_removal(layers):
            self.project.removeMapLayers([layer.id() for layer in layers])
