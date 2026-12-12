"""Panneau « Contenu » : la liste des couches du projet.

On s'appuie sur trois briques de QGIS :
- l'arbre des couches (``QgsLayerTree``), stocké dans le projet ;
- le modèle (``QgsLayerTreeModel``), qui l'expose à Qt ;
- la vue (``QgsLayerTreeView``), qui l'affiche (cases à cocher, glisser-déposer).
La synchronisation avec le canevas est faite par la fenêtre principale.
"""

from qgis.core import QgsLayerTreeModel, QgsProject
from qgis.gui import QgsLayerTreeView
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QDockWidget, QWidget


class LayersPanel(QDockWidget):
    """Panneau ancrable affichant l'arbre des couches d'un projet."""

    def __init__(self, project: QgsProject, parent: QWidget = None):
        super().__init__(parent)
        # self.tr() n'est utilisable qu'après l'appel à super().__init__().
        self.setWindowTitle(self.tr("Contenu"))
        self.setObjectName("LayersPanel")
        self.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea | Qt.DockWidgetArea.RightDockWidgetArea
        )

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
