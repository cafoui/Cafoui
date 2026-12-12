"""Fenêtre principale de Cafoui.

Disposition :
- en haut, le ruban (onglets Carte, Insérer, Analyse, Édition, Mise en page, Kpanlingan) ;
- au centre, le canevas de carte (``QgsMapCanvas``) ;
- à gauche, le panneau « Contenu » ;
- en bas, la barre d'état : coordonnées du curseur, échelle et SCR.
"""

from qgis.core import QgsCoordinateReferenceSystem, QgsPointXY, QgsProject
from qgis.gui import (
    QgsLayerTreeMapCanvasBridge,
    QgsMapCanvas,
    QgsMapToolPan,
    QgsMapToolZoom,
    QgsProjectionSelectionDialog,
    QgsScaleComboBox,
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QKeySequence
from qgis.PyQt.QtWidgets import QLabel, QMainWindow, QToolButton

try:  # Qt 6 (QGIS 4) : les actions sont dans QtGui.
    from qgis.PyQt.QtGui import QAction, QActionGroup
except ImportError:  # Qt 5 (QGIS 3) : elles sont dans QtWidgets.
    from qgis.PyQt.QtWidgets import QAction, QActionGroup

from cafoui import APP_NAME
from cafoui.core.formatting import format_coordinates
from cafoui.core.project import benin_extent, configure_project, new_project
from cafoui.ui.icons import icon
from cafoui.ui.layers_panel import LayersPanel
from cafoui.ui.ribbon import Ribbon


class MainWindow(QMainWindow):
    """Fenêtre principale : ruban, canevas, panneau Contenu, barre d'état."""

    def __init__(self, project: QgsProject = None, parent=None):
        super().__init__(parent)
        self.project = project if project is not None else QgsProject.instance()
        configure_project(self.project)

        self.setObjectName("MainWindow")
        self.resize(1280, 800)

        self._create_canvas()
        self._create_layers_panel()
        self._create_actions()
        self._create_ribbon()
        self._create_status_bar()
        self._connect_signals()

        self._on_project_crs_changed()
        self.zoom_to_benin()
        self._reset_extent_history()
        self.action_pan.trigger()
        self._update_title()

    # ------------------------------------------------------------------
    # Construction de l'interface
    # ------------------------------------------------------------------
    def _create_canvas(self) -> None:
        self.canvas = QgsMapCanvas(self)
        self.canvas.setObjectName("MapCanvas")
        self.canvas.setCanvasColor(QColor("white"))
        self.canvas.enableAntiAliasing(True)
        # Le rendu en parallèle garde l'interface fluide pendant le dessin.
        self.canvas.setParallelRenderingEnabled(True)
        self.setCentralWidget(self.canvas)

        # Les outils de carte définissent le comportement de la souris.
        self.tool_pan = QgsMapToolPan(self.canvas)
        self.tool_zoom_in = QgsMapToolZoom(self.canvas, False)
        self.tool_zoom_out = QgsMapToolZoom(self.canvas, True)

    def _create_layers_panel(self) -> None:
        self.layers_panel = LayersPanel(self.project, self)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.layers_panel)
        # Le « pont » répercute l'ordre et la visibilité des couches de
        # l'arbre (panneau Contenu) sur le canevas.
        self.layer_tree_bridge = QgsLayerTreeMapCanvasBridge(
            self.project.layerTreeRoot(), self.canvas, self
        )

    def _make_action(self, text, icon_name, tooltip=None, slot=None,
                     checkable=False, shortcut=None) -> QAction:
        """Crée une action du ruban."""
        action = QAction(icon(icon_name), text, self)
        action.setToolTip(tooltip or text)
        action.setCheckable(checkable)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        if slot is not None:
            action.triggered.connect(slot)
        return action

    def _future_action(self, text, icon_name, module_number) -> QAction:
        """Crée une action grisée, prévue pour un module ultérieur."""
        action = self._make_action(text, icon_name)
        action.setEnabled(False)
        action.setToolTip(
            self.tr("{0} — disponible au module {1}").format(text, module_number)
        )
        return action

    def _create_actions(self) -> None:
        # Projet
        self.action_new_project = self._make_action(
            self.tr("Nouveau"), "mActionFileNew.svg",
            self.tr("Nouveau projet (vide la carte)"), self.new_project, shortcut="Ctrl+N",
        )

        # Outils de navigation : un seul peut être actif à la fois.
        self.action_pan = self._make_action(
            self.tr("Déplacer"), "mActionPan.svg",
            self.tr("Déplacer la carte (cliquer-glisser)"),
            lambda: self.canvas.setMapTool(self.tool_pan), checkable=True,
        )
        self.action_zoom_in = self._make_action(
            self.tr("Zoom avant"), "mActionZoomIn.svg",
            self.tr("Zoom avant (cliquer ou tracer un rectangle)"),
            lambda: self.canvas.setMapTool(self.tool_zoom_in), checkable=True,
        )
        self.action_zoom_out = self._make_action(
            self.tr("Zoom arrière"), "mActionZoomOut.svg",
            self.tr("Zoom arrière (cliquer ou tracer un rectangle)"),
            lambda: self.canvas.setMapTool(self.tool_zoom_out), checkable=True,
        )
        self.map_tools_group = QActionGroup(self)
        for action in (self.action_pan, self.action_zoom_in, self.action_zoom_out):
            self.map_tools_group.addAction(action)
        self.tool_pan.setAction(self.action_pan)
        self.tool_zoom_in.setAction(self.action_zoom_in)
        self.tool_zoom_out.setAction(self.action_zoom_out)

        self.action_full_extent = self._make_action(
            self.tr("Étendue totale"), "mActionZoomFullExtent.svg",
            self.tr("Afficher toutes les couches (ou le Bénin si la carte est vide)"),
            self.zoom_full,
        )
        self.action_zoom_previous = self._make_action(
            self.tr("Précédente"), "mActionZoomLast.svg",
            self.tr("Revenir à l'étendue précédente"), self.canvas.zoomToPreviousExtent,
        )
        self.action_zoom_next = self._make_action(
            self.tr("Suivante"), "mActionZoomNext.svg",
            self.tr("Aller à l'étendue suivante"), self.canvas.zoomToNextExtent,
        )
        self.action_zoom_previous.setEnabled(False)
        self.action_zoom_next.setEnabled(False)

        # Affichage : afficher ou masquer le panneau Contenu.
        self.action_show_contents = self.layers_panel.toggleViewAction()
        self.action_show_contents.setIcon(icon("mIconLayerTree.svg"))
        self.action_show_contents.setText(self.tr("Contenu"))
        self.action_show_contents.setToolTip(self.tr("Afficher ou masquer le panneau Contenu"))

    def _create_ribbon(self) -> None:
        self.ribbon = Ribbon(self)
        future = self._future_action

        # Onglet Carte
        tab = self.ribbon.add_tab("map", self.tr("Carte"))
        group = tab.add_group(self.tr("Projet"))
        group.add_action(self.action_new_project)
        group = tab.add_group(self.tr("Navigation"))
        for action in (self.action_pan, self.action_zoom_in, self.action_zoom_out,
                       self.action_full_extent, self.action_zoom_previous,
                       self.action_zoom_next):
            group.add_action(action)
        group = tab.add_group(self.tr("Interroger"))
        group.add_action(future(self.tr("Identifier"), "mActionIdentify.svg", 2))
        group = tab.add_group(self.tr("Affichage"))
        group.add_action(self.action_show_contents)

        # Onglet Insérer
        tab = self.ribbon.add_tab("insert", self.tr("Insérer"))
        group = tab.add_group(self.tr("Données"))
        group.add_action(future(self.tr("Ajouter des données"), "mActionAddLayer.svg", 2))
        group.add_action(future(self.tr("Fond de carte"), "mActionAddXyzLayer.svg", 2))

        # Onglet Analyse
        tab = self.ribbon.add_tab("analysis", self.tr("Analyse"))
        group = tab.add_group(self.tr("Géotraitement"))
        for text in (self.tr("Tampon"), self.tr("Intersection"), self.tr("Découpe"),
                     self.tr("Union"), self.tr("Fusion"), self.tr("Reprojection")):
            group.add_action(future(text, "processingAlgorithm.svg", 4))
        group = tab.add_group(self.tr("Statistiques"))
        group.add_action(future(self.tr("Statistiques"), "processingAlgorithm.svg", 4))

        # Onglet Édition
        tab = self.ribbon.add_tab("edit", self.tr("Édition"))
        group = tab.add_group(self.tr("Données attributaires"))
        group.add_action(future(self.tr("Table attributaire"), "mActionOpenTable.svg", 3))
        group.add_action(future(self.tr("Calculatrice de champs"), "mActionCalculateField.svg", 3))
        group.add_action(future(self.tr("Modifier"), "mActionToggleEditing.svg", 3))

        # Onglet Mise en page
        tab = self.ribbon.add_tab("layout", self.tr("Mise en page"))
        group = tab.add_group(self.tr("Carte"))
        group.add_action(future(self.tr("Nouvelle mise en page"), "mActionNewLayout.svg", 5))
        group = tab.add_group(self.tr("Exporter"))
        group.add_action(future(self.tr("PDF"), "mActionSaveAsPDF.svg", 5))
        group.add_action(future(self.tr("PNG"), "mActionSaveMapAsImage.svg", 5))

        # Onglet Kpanlingan
        tab = self.ribbon.add_tab("assistant", self.tr("Kpanlingan"))
        group = tab.add_group(self.tr("Assistant"))
        group.add_action(future(self.tr("Demander à Kpanlingan"), "mActionHelpContents.svg", 6))

        # Le « menu widget » de QMainWindow est placé tout en haut : idéal pour un ruban.
        self.setMenuWidget(self.ribbon)

    def _create_status_bar(self) -> None:
        status = self.statusBar()

        self.coordinates_label = QLabel(self)
        self.coordinates_label.setObjectName("CoordinatesLabel")
        self.coordinates_label.setMinimumWidth(300)
        self.coordinates_label.setToolTip(self.tr("Coordonnées du curseur"))
        status.addPermanentWidget(self.coordinates_label)

        status.addPermanentWidget(QLabel(self.tr("Échelle"), self))
        self.scale_combo = QgsScaleComboBox(self)
        self.scale_combo.setObjectName("ScaleCombo")
        self.scale_combo.setToolTip(self.tr("Échelle de la carte (modifiable)"))
        self.scale_combo.setMinimumWidth(130)
        status.addPermanentWidget(self.scale_combo)

        self.crs_button = QToolButton(self)
        self.crs_button.setObjectName("CrsButton")
        self.crs_button.setAutoRaise(True)
        self.crs_button.setToolTip(self.tr("Système de coordonnées de la carte (cliquer pour changer)"))
        self.crs_button.clicked.connect(self.choose_crs)
        status.addPermanentWidget(self.crs_button)

    def _connect_signals(self) -> None:
        self.canvas.xyCoordinates.connect(self._on_cursor_moved)
        self.canvas.scaleChanged.connect(self._on_canvas_scale_changed)
        self.scale_combo.scaleChanged.connect(self._on_scale_entered)
        self.canvas.zoomLastStatusChanged.connect(self.action_zoom_previous.setEnabled)
        self.canvas.zoomNextStatusChanged.connect(self.action_zoom_next.setEnabled)
        self.project.crsChanged.connect(self._on_project_crs_changed)
        self.project.fileNameChanged.connect(self._update_title)
        self.project.isDirtyChanged.connect(self._update_title)

    # ------------------------------------------------------------------
    # Commandes
    # ------------------------------------------------------------------
    def new_project(self) -> None:
        """Vide le projet et revient à la vue d'ensemble du Bénin."""
        new_project(self.project)
        self.zoom_to_benin()
        self._reset_extent_history()
        self._update_title()

    def zoom_to_benin(self) -> None:
        self.canvas.setExtent(benin_extent(self.canvas.mapSettings().destinationCrs()))
        self.canvas.refresh()

    def _reset_extent_history(self) -> None:
        """Démarre l'historique « Précédente / Suivante » à l'étendue courante.

        Le canevas de QGIS n'enregistre l'historique qu'après cet appel
        (QGIS le fait à chaque ouverture de projet).
        """
        self.canvas.clearExtentHistory()

    def zoom_full(self) -> None:
        if self.project.count() > 0:
            self.canvas.zoomToFullExtent()
        else:
            self.zoom_to_benin()

    def choose_crs(self) -> None:
        """Ouvre le sélecteur de SCR de QGIS (fonctionne hors ligne)."""
        dialog = QgsProjectionSelectionDialog(self)
        dialog.setWindowTitle(self.tr("Système de coordonnées de la carte"))
        dialog.setCrs(self.project.crs())
        if dialog.exec():
            self.set_crs(dialog.crs())

    def set_crs(self, crs: QgsCoordinateReferenceSystem) -> None:
        """Change le SCR de la carte en conservant la zone affichée."""
        if crs.isValid():
            self.project.setCrs(crs)

    # ------------------------------------------------------------------
    # Réactions aux signaux
    # ------------------------------------------------------------------
    def _on_project_crs_changed(self) -> None:
        crs = self.project.crs()
        # Le canevas reprojette lui-même l'étendue courante dans le nouveau SCR.
        self.canvas.setDestinationCrs(crs)
        self.crs_button.setText(self.tr("SCR : {0}").format(crs.authid()))
        self.crs_button.setToolTip(crs.description())
        self.coordinates_label.clear()
        self.canvas.refresh()

    def _on_cursor_moved(self, point: QgsPointXY) -> None:
        geographic = self.canvas.mapSettings().destinationCrs().isGeographic()
        self.coordinates_label.setText(format_coordinates(point.x(), point.y(), geographic))

    def _on_canvas_scale_changed(self, scale: float) -> None:
        # On bloque les signaux pour éviter une boucle canevas ↔ liste d'échelles.
        self.scale_combo.blockSignals(True)
        self.scale_combo.setScale(scale)
        self.scale_combo.blockSignals(False)

    def _on_scale_entered(self, scale: float) -> None:
        if scale > 0:
            self.canvas.zoomScale(scale)

    def _update_title(self, *args) -> None:
        name = self.project.baseName() or self.tr("Sans titre")
        dirty = "*" if self.project.isDirty() else ""
        self.setWindowTitle(f"{name}{dirty} — {APP_NAME}")
