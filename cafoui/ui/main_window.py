"""Fenêtre principale de Cafoui.

Disposition :
- en haut, le ruban (onglets Carte, Insérer, Analyse, Édition, Mise en page, Foncier,
  Kpanlingan) ;
- au centre, une barre de messages puis le canevas de carte (``QgsMapCanvas``) ;
- à gauche, le panneau « Contenu » ; à droite, les panneaux « Identification » et
  « Géotraitement » ;
- en bas de la carte, le panneau « Table attributaire » (un onglet par couche) ;
- en bas, la barre d'état : attribution du fond de carte, coordonnées, échelle, SCR.
"""

import os
import re

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsGeometry,
    QgsMapLayer,
    QgsPointXY,
    QgsProject,
    QgsSettings,
    QgsVectorLayer,
)
from qgis.gui import (
    QgsLayerTreeMapCanvasBridge,
    QgsMapCanvas,
    QgsMapCanvasSnappingUtils,
    QgsMapToolEmitPoint,
    QgsMapToolPan,
    QgsMapToolZoom,
    QgsMessageBar,
    QgsProjectionSelectionDialog,
    QgsScaleComboBox,
    QgsVertexMarker,
)
from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QColor, QKeySequence
from qgis.PyQt.QtWidgets import (
    QFileDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

try:  # Qt 6 (QGIS 4) : les actions sont dans QtGui.
    from qgis.PyQt.QtGui import QAction, QActionGroup
except ImportError:  # Qt 5 (QGIS 3) : elles sont dans QtWidgets.
    from qgis.PyQt.QtWidgets import QAction, QActionGroup

from cafoui import DISPLAY_NAME, translations
from cafoui.core.attributes import set_before_editing, start_editing, undo_last
from cafoui.core.benin import (
    BOUNDARIES_PROPERTY,
    COMMUNES_LAYER,
    DEPARTMENTS_LAYER,
    BoundariesError,
    commune_geometry,
    load_boundaries,
)
from cafoui.core.coordinates import CoordinateError, transform_point
from cafoui.core.csv_xy import load_csv_xy
from cafoui.core.digitizing import (
    DigitizingError,
    add_drawn_feature,
    check_drawable,
    delete_selected,
    geometry_kind,
    set_snapping,
    snapping_enabled,
)
from cafoui.core.new_layer import NewLayerError, create_layer
from cafoui.core.land import (
    MARKERS_PROPERTY,
    PARCELS_PROPERTY,
    LandError,
    add_parcel,
    export_register,
    find_overlaps,
    new_markers_layer,
    new_parcels_layer,
    overlaps_layer,
    parcel_register,
    style_overlaps,
)
from cafoui.core.formatting import format_coordinates, format_number
from cafoui.core.i18n import tr
from cafoui.core.layers import (
    LayerLoadError,
    add_layer,
    export_layer,
    file_kind,
    is_basemap,
    is_supported_file,
    layer_extent_in_crs,
    list_sublayers,
    load_file,
)
from cafoui.core.relief import ReliefError, dem_candidates, elevation_profile, is_dem_candidate
from cafoui.core.project import (
    ProjectError,
    benin_extent,
    configure_project,
    is_project_file,
    new_project,
    open_project,
    save_project,
    saved_view_extent,
)
from cafoui.core.geoprocessing import TEMPORARY_RESULT_PROPERTY, is_temporary_result, tools
from cafoui.core.web_services import ATTRIBUTION_PROPERTY
from cafoui.layout.composer import (
    LayoutExportError,
    export_pdf,
    load_layout_settings,
    saved_layout_names,
)
from cafoui.layout.parcel_sheet import build_parcel_sheet, export_parcel_sheets
from cafoui.ui.assistant_panel import AssistantPanel
from cafoui.ui.attribute_table import AttributeTablePanel
from cafoui.ui.basemap_dialog import BasemapDialog
from cafoui.ui.commune_dialog import CommuneDialog
from cafoui.ui.coordinates_dialog import CoordinatesDialog
from cafoui.ui.csv_dialog import CsvXyDialog
from cafoui.ui.digitizing import (
    AttributeFormDialog,
    MoveFeatureTool,
    VertexTool,
    make_draw_tools,
)
from cafoui.ui.editing import EditingController, busy
from cafoui.ui.accessibility_dialog import AccessibilityDialog
from cafoui.ui.osm_dialog import OsmDialog
from cafoui.ui.flood_dialog import FloodDialog
from cafoui.ui.geoprocessing_panel import GeoprocessingPanel
from cafoui.ui.hydrology_dialog import HydrologyDialog
from cafoui.ui.help_dialogs import AboutDialog, DiagnosticDialog, HelpDialog, open_log_folder
from cafoui.ui.icons import icon
from cafoui.ui.identify import IdentifyPanel, IdentifyTool
from cafoui.ui.layers_panel import LayersPanel
from cafoui.ui.join_dialog import JoinDialog
from cafoui.ui.package_dialog import PackageDialog
from cafoui.ui.quality_dialog import QualityDialog
from cafoui.ui.location_dialog import LocationDialog
from cafoui.ui.layout_dialog import LayoutDialog
from cafoui.ui.map_tools import SelectTool
from cafoui.ui.measure import MeasureOverlay, MeasureTool
from cafoui.ui.new_layer_dialog import NewLayerDialog
from cafoui.ui.style_dialog import StyleDialog
from cafoui.ui.parcel_dialog import ParcelDialog
from cafoui.ui.profile_dialog import ProfileDialog
from cafoui.ui.raster_dialog import RasterDialog
from cafoui.ui.relief_dialog import ReliefDialog
from cafoui.ui.ribbon import Ribbon
from cafoui.ui.sublayers_dialog import SublayersDialog
from cafoui.ui.voice_controller import VoiceController
from cafoui.ui.preferences_dialog import PreferencesDialog
from cafoui.voice.greeting import greeting_message
from cafoui.voice.settings import VoiceSettings
from cafoui.voice.tts import speakable

LAST_DIRECTORY_KEY = "cafoui/lastDataDirectory"
# Échelle de la vue rapprochée de « Aller à des coordonnées » (1:5 000).
GO_TO_POINT_SCALE = 5000


class MainWindow(QMainWindow):
    """Fenêtre principale : ruban, canevas, panneaux, barre d'état."""

    def __init__(self, project: QgsProject = None, parent=None):
        super().__init__(parent)
        self.project = project if project is not None else QgsProject.instance()
        if self.project is not QgsProject.instance() and self.project.parent() is None:
            # Projet propre à cette fenêtre (tests) : il vit et meurt avec elle.
            # Sinon il peut disparaître avant la fenêtre et lui envoyer des signaux
            # pendant sa destruction, ce qui fait planter Python (vu sous QGIS 3.40).
            self.project.setParent(self)
        self.layout_dialog = None
        configure_project(self.project)

        self.setObjectName("MainWindow")
        self.resize(1280, 800)
        # Glisser-déposer de fichiers depuis l'explorateur.
        self.setAcceptDrops(True)

        self._create_canvas()
        self._create_layers_panel()
        self._create_identify_panel()
        self._create_attribute_table_panel()
        self._create_geoprocessing_panel()
        self._create_assistant_panel()
        self._create_actions()
        self._create_ribbon()
        self._register_shortcuts()
        self._create_status_bar()
        self._connect_signals()

        self._on_project_crs_changed()
        self.zoom_to_benin()
        self._reset_extent_history()
        self.action_pan.trigger()
        self._update_title()
        self.update_layer_actions()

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
        # Avant d'ouvrir une session de modification, on laisse la carte finir son
        # dessin : sinon QGIS 4.4 peut échouer à rouvrir un GeoPackage en écriture.
        set_before_editing(self.canvas.waitWhileRendering)
        # Accrochage : les outils d'édition collent les clics aux sommets voisins.
        self.snapping_utils = QgsMapCanvasSnappingUtils(self.canvas, self.canvas)
        sip.transferto(self.snapping_utils, self.canvas)   # détruit avec le canevas
        self.snapping_utils.setConfig(self.project.snappingConfig())
        self.canvas.setSnappingUtils(self.snapping_utils)

        # Barre de messages non bloquante, au-dessus de la carte.
        self.message_bar = QgsMessageBar(self)
        central = QWidget(self)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.message_bar)
        layout.addWidget(self.canvas, 1)
        self.setCentralWidget(central)

        # Les outils de carte définissent le comportement de la souris.
        self.tool_pan = QgsMapToolPan(self.canvas)
        self.tool_zoom_in = QgsMapToolZoom(self.canvas, False)
        self.tool_zoom_out = QgsMapToolZoom(self.canvas, True)
        self.tool_identify = IdentifyTool(self.canvas)
        self.tool_select = SelectTool(self.canvas, self.current_layer)
        self.draw_tools = make_draw_tools(self.canvas, self)
        self.tool_draw = self.draw_tools["polygon"]   # outil de dessin en cours
        self.tool_vertex = VertexTool(self.canvas)
        self.tool_move_feature = MoveFeatureTool(self.canvas)
        self.tool_measure_distance = MeasureTool(self.canvas, "distance")
        self.tool_measure_area = MeasureTool(self.canvas, "area")
        self.tool_profile = MeasureTool(self.canvas, "distance")
        self.measure_overlay = MeasureOverlay(self.canvas)
        # Couleur des entités sélectionnées (sur la carte comme dans la table).
        self.canvas.setSelectionColor(QColor(0, 160, 230, 200))

    def _create_layers_panel(self) -> None:
        self.layers_panel = LayersPanel(self.project, self)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.layers_panel)
        # Le « pont » répercute l'ordre et la visibilité des couches de
        # l'arbre (panneau Contenu) sur le canevas.
        self.layer_tree_bridge = QgsLayerTreeMapCanvasBridge(
            self.project.layerTreeRoot(), self.canvas, self
        )
        # Par défaut, le pont donne au projet le SCR de la première couche
        # ajoutée. Cafoui garde son SCR (EPSG:32631) et reprojette à la volée.
        self.layer_tree_bridge.setAutoSetupOnFirstLayer(False)

    def _create_identify_panel(self) -> None:
        self.identify_panel = IdentifyPanel(self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.identify_panel)
        self.identify_panel.hide()

    def _create_geoprocessing_panel(self) -> None:
        self.geoprocessing_panel = GeoprocessingPanel(self.project, self.current_vector_layer, self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.geoprocessing_panel)
        # Identification et Géotraitement partagent la colonne de droite (onglets).
        self.tabifyDockWidget(self.identify_panel, self.geoprocessing_panel)
        self.geoprocessing_panel.hide()

    def _create_assistant_panel(self) -> None:
        # Kpanlingan rejoint la colonne de droite, en onglet.
        self.assistant_panel = AssistantPanel(self.project, parent=self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.assistant_panel)
        self.tabifyDockWidget(self.geoprocessing_panel, self.assistant_panel)
        self.assistant_panel.hide()
        self.assistant_panel.message.connect(self._on_controller_message)
        self.assistant_panel.zoom_requested.connect(self.zoom_to_layer)
        self.assistant_panel.open_tool_requested.connect(self._open_tool_for_assistant)
        self.geoprocessing_panel.result_ready.connect(self.assistant_panel.on_manual_result)
        self._create_voice()

    def _register_shortcuts(self) -> None:
        """Raccourcis actifs quel que soit l'onglet du ruban affiché.

        Une action placée seulement dans un onglet caché du ruban n'écoute pas
        son raccourci : Qt l'ignore tant que le bouton n'est pas visible. On
        ajoute donc ces actions à la fenêtre elle-même.
        """
        for action in self.findChildren(QAction):
            if (not action.shortcut().isEmpty()
                    and action.shortcutContext() == Qt.ShortcutContext.WindowShortcut
                    and action not in self.actions()):
                self.addAction(action)

    def _create_voice(self) -> None:
        """Kpanlingan à la voix (tâche B) : F2 pour parler, réponses écrites et dites."""
        self.voice = VoiceController(self.assistant_panel, self.project,
                                     notify=self._on_controller_message, parent=self)
        self.action_talk = self._make_action(
            self.tr("Appuyer pour parler"), "microphone",
            self.tr("Donner un ordre à voix haute à Kpanlingan (F2). L'écoute s'arrête seule "
                    "après une pause ; tout reste sur ce PC, sans Internet."),
            self.toggle_voice, checkable=True, shortcut="F2")
        self.voice.listening_changed.connect(self.action_talk.setChecked)
        self.action_preferences = self._make_action(
            self.tr("Préférences"), "settings",
            self.tr("Ton prénom, la voix de Kpanlingan, l'accueil au démarrage, le volume et "
                    "la vitesse"), self.open_preferences)

    def open_preferences(self) -> bool:
        """Préférences : prénom, voix, accueil, volume, vitesse (tâche C)."""
        dialog = PreferencesDialog(VoiceSettings.load(), try_voice=self._try_voice, parent=self)
        accepted = dialog.exec() == PreferencesDialog.DialogCode.Accepted
        if accepted:
            self.voice.reload_settings()
        return accepted

    def _try_voice(self, text: str, settings) -> None:
        self.voice.speech.interrupt()
        self.voice.speech.say(speakable(text), settings)

    def ask_first_name(self) -> str:
        """Premier lancement : demande le prénom (chaîne vide si refusé)."""
        name, accepted = QInputDialog.getText(
            self, self.tr("Bienvenue sur CGIS"),
            self.tr("Comment t'appelles-tu ? Kpanlingan t'accueillera par ton prénom.\n"
                    "(Modifiable plus tard : Kpanlingan → Préférences.)"))
        return " ".join(name.split()) if accepted else ""

    def welcome(self, hour: int = None) -> str:
        """Accueil après l'écran de démarrage : écrit et, si voulu, dit à voix haute.

        Au premier lancement, le prénom est demandé une fois puis enregistré.
        Retourne le message (vide si l'accueil est désactivé).
        """
        settings = VoiceSettings.load()
        if not settings.first_name_asked:
            settings.first_name = self.ask_first_name()
            settings.first_name_asked = True
            settings.save()
            self.voice.reload_settings()
        if not settings.greeting_enabled:
            return ""
        message = greeting_message(hour, settings.first_name)
        self.show_message(message, Qgis.MessageLevel.Info)
        self.assistant_panel.show_voice_answer(message)
        if settings.speech_enabled and settings.spoken_greeting:
            self.voice.speech.say(speakable(message), settings)
        return message

    def toggle_voice(self) -> None:
        """F2 : commence ou arrête l'écoute du micro."""
        self.voice.toggle_listening()
        self.action_talk.setChecked(self.voice.is_listening())

    def _create_attribute_table_panel(self) -> None:
        # Le contrôleur regroupe les actions attributaires (ruban et tables).
        self.controller = EditingController(self, self.canvas)
        self.table_panel = AttributeTablePanel(self.project, self.canvas, self.controller, self)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.table_panel)
        self.table_panel.hide()
        # Le panneau Contenu demande confirmation avant de retirer une couche modifiée.
        self.layers_panel.confirm_removal = self._confirm_layer_removal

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

    def _create_help_actions(self) -> None:
        self.action_help = self._make_action(
            self.tr("Guide de démarrage"), "help",
            self.tr("Guide de CGIS, consultable sans Internet (F1)"), self.show_help,
            shortcut="F1")
        self.action_diagnostic = self._make_action(
            self.tr("Diagnostic"), "diagnostic",
            self.tr("Vérifier l'installation (versions, formats, projections…)"),
            self.show_diagnostic)
        self.action_log_folder = self._make_action(
            self.tr("Dossier du journal"), "file_open",
            self.tr("Ouvrir le dossier du journal des erreurs (cafoui.log)"), open_log_folder)
        self.action_about = self._make_action(
            self.tr("À propos"), "cafoui",
            self.tr("Version, licence et crédits de CGIS"), self.show_about)

    def show_help(self) -> HelpDialog:
        if getattr(self, "help_dialog", None) is None:
            self.help_dialog = HelpDialog(self)
        self.help_dialog.show()
        self.help_dialog.raise_()
        return self.help_dialog

    def show_diagnostic(self) -> DiagnosticDialog:
        dialog = DiagnosticDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()
        return dialog

    def show_about(self) -> AboutDialog:
        dialog = AboutDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()
        return dialog

    def _create_actions(self) -> None:
        self._create_help_actions()
        # Projet
        self.action_new_project = self._make_action(
            self.tr("Nouveau"), "file_new",
            self.tr("Nouveau projet (vide la carte)"), self.new_project, shortcut="Ctrl+N",
        )
        self.action_open_project = self._make_action(
            self.tr("Ouvrir"), "file_open",
            self.tr("Ouvrir un projet (.qgz ou .qgs)"),
            lambda: self.open_project(), shortcut="Ctrl+O",
        )
        self.action_save_project = self._make_action(
            self.tr("Enregistrer"), "file_save",
            self.tr("Enregistrer le projet (couches, styles, vue, mises en page)"),
            self.save_project, shortcut="Ctrl+S",
        )
        self.action_save_project_as = self._make_action(
            self.tr("Enregistrer sous"), "file_save_as",
            self.tr("Enregistrer le projet sous un autre nom"),
            self.save_project_as, shortcut="Ctrl+Shift+S",
        )

        # Outils de carte : un seul peut être actif à la fois.
        self.action_pan = self._make_action(
            self.tr("Déplacer"), "pan",
            self.tr("Déplacer la carte (cliquer-glisser)"),
            lambda: self.canvas.setMapTool(self.tool_pan), checkable=True,
        )
        self.action_zoom_in = self._make_action(
            self.tr("Zoom avant"), "zoom_in",
            self.tr("Zoom avant (cliquer ou tracer un rectangle)"),
            lambda: self.canvas.setMapTool(self.tool_zoom_in), checkable=True,
        )
        self.action_zoom_out = self._make_action(
            self.tr("Zoom arrière"), "zoom_out",
            self.tr("Zoom arrière (cliquer ou tracer un rectangle)"),
            lambda: self.canvas.setMapTool(self.tool_zoom_out), checkable=True,
        )
        self.action_identify = self._make_action(
            self.tr("Identifier"), "identify",
            self.tr("Cliquer sur la carte pour afficher les attributs d'une entité"),
            self.activate_identify, checkable=True, shortcut="Ctrl+Shift+I",
        )
        self.action_select = self._make_action(
            self.tr("Sélectionner"), "select_rectangle",
            self.tr("Sélectionner des entités de la couche courante : clic ou rectangle "
                    "(Maj : ajouter, Ctrl : retirer)"),
            lambda: self.canvas.setMapTool(self.tool_select), checkable=True,
        )
        self.action_draw = self._make_action(
            self.tr("Dessiner"), "draw",
            self.tr("Dessiner une entité dans la couche courante : clic pour chaque sommet, "
                    "clic droit pour terminer, Retour arrière pour effacer le dernier "
                    "sommet, Échap pour abandonner"),
            lambda: self.start_editing_tool("draw"), checkable=True,
        )
        self.action_vertex = self._make_action(
            self.tr("Sommets"), "vertex_edit",
            self.tr("Modifier une géométrie : appuyer sur un sommet et le faire glisser "
                    "(Échap pour annuler le geste)"),
            lambda: self.start_editing_tool("vertex"), checkable=True,
        )
        self.action_move_feature = self._make_action(
            self.tr("Déplacer l'entité"), "move_feature",
            self.tr("Déplacer une entité entière : appuyer dessus et la faire glisser"),
            lambda: self.start_editing_tool("move"), checkable=True,
        )
        self.action_measure_distance = self._make_action(
            self.tr("Distance"), "measure_distance",
            self.tr("Mesurer une distance sur la carte : clic pour chaque point, clic droit "
                    "pour terminer, Retour arrière pour retirer le dernier point, Échap pour "
                    "effacer"),
            lambda: self.canvas.setMapTool(self.tool_measure_distance), checkable=True,
        )
        self.action_measure_area = self._make_action(
            self.tr("Surface"), "measure_area",
            self.tr("Mesurer une surface et son périmètre : clic pour chaque sommet, clic "
                    "droit pour terminer, Échap pour effacer"),
            lambda: self.canvas.setMapTool(self.tool_measure_area), checkable=True,
        )
        self.action_profile = self._make_action(
            self.tr("Profil"), "profile",
            self.tr("Profil en long : tracer une ligne sur le MNT (clic pour chaque point, "
                    "clic droit pour terminer) et voir les altitudes"),
            lambda: self.canvas.setMapTool(self.tool_profile), checkable=True,
        )
        self.map_tools_group = QActionGroup(self)
        for action, tool in ((self.action_draw, self.tool_draw),
                             (self.action_vertex, self.tool_vertex),
                             (self.action_move_feature, self.tool_move_feature),
                             (self.action_pan, self.tool_pan),
                             (self.action_zoom_in, self.tool_zoom_in),
                             (self.action_zoom_out, self.tool_zoom_out),
                             (self.action_identify, self.tool_identify),
                             (self.action_select, self.tool_select),
                             (self.action_measure_distance, self.tool_measure_distance),
                             (self.action_measure_area, self.tool_measure_area),
                             (self.action_profile, self.tool_profile)):
            self.map_tools_group.addAction(action)
            tool.setAction(action)
        for tool in self.draw_tools.values():
            tool.setAction(self.action_draw)

        self.action_full_extent = self._make_action(
            self.tr("Étendue totale"), "zoom_full",
            self.tr("Afficher toutes les couches (ou le Bénin si la carte est vide)"),
            self.zoom_full,
        )
        self.action_zoom_previous = self._make_action(
            self.tr("Précédente"), "zoom_previous",
            self.tr("Revenir à l'étendue précédente"), self.canvas.zoomToPreviousExtent,
        )
        self.action_zoom_next = self._make_action(
            self.tr("Suivante"), "zoom_next",
            self.tr("Aller à l'étendue suivante"), self.canvas.zoomToNextExtent,
        )
        self.action_zoom_previous.setEnabled(False)
        self.action_zoom_next.setEnabled(False)

        # Affichage : afficher ou masquer le panneau Contenu.
        self.action_show_contents = self.layers_panel.toggleViewAction()
        self.action_show_contents.setIcon(icon("contents"))
        self.action_show_contents.setText(self.tr("Contenu"))
        self.action_show_contents.setToolTip(self.tr("Afficher ou masquer le panneau Contenu"))

        # Sélection et données attributaires (agissent sur la couche courante).
        on_layer = self._on_current_layer
        ctrl = self.controller
        self.action_select_expression = self._make_action(
            self.tr("Par expression"), "select_expression",
            self.tr("Sélectionner les entités qui vérifient une expression"),
            on_layer(ctrl.select_by_expression),
        )
        self.action_clear_selection = self._make_action(
            self.tr("Effacer"), "select_clear",
            self.tr("Effacer la sélection de la couche courante"),
            on_layer(ctrl.clear_selection),
        )
        self.action_select_location = self._make_action(
            self.tr("Par localisation"), "select_location",
            self.tr("Sélectionner les entités d'après leur position par rapport à une autre "
                    "couche (dans, touchant, à moins de… mètres)"),
            lambda: self.open_location_dialog(),
        )
        self.action_join = self._make_action(
            self.tr("Joindre une table"), "join",
            self.tr("Rattacher un tableau (CSV, Excel, ODS) à la couche par un champ commun"),
            lambda: self.open_join_dialog(),
        )
        self.action_zoom_selection = self._make_action(
            self.tr("Zoom sélection"), "zoom_selection",
            self.tr("Zoomer sur les entités sélectionnées"),
            on_layer(ctrl.zoom_to_selection),
        )
        self.action_open_table = self._make_action(
            self.tr("Table attributaire"), "table",
            self.tr("Ouvrir la table attributaire de la couche courante (F6)"),
            on_layer(self.open_attribute_table), shortcut="F6",
        )
        self.action_calculator = self._make_action(
            self.tr("Calculatrice de champs"), "field_calculator",
            self.tr("Calculer les valeurs d'un champ à partir d'une expression"),
            on_layer(ctrl.calculate),
        )
        self.action_add_field = self._make_action(
            self.tr("Ajouter un champ"), "field_add", None,
            on_layer(ctrl.add_field),
        )
        self.action_delete_fields = self._make_action(
            self.tr("Supprimer des champs"), "field_delete", None,
            on_layer(ctrl.delete_fields),
        )
        self.action_toggle_editing = self._make_action(
            self.tr("Modifier"), "edit_toggle",
            self.tr("Ouvrir ou fermer la session de modification de la couche courante"),
            on_layer(ctrl.toggle_editing), checkable=True,
        )
        self.action_save_edits = self._make_action(
            self.tr("Enregistrer"), "edit_save",
            # Pas de Ctrl+S ici : il enregistre le projet. Dans la table
            # attributaire, Ctrl+S enregistre les modifications de la couche.
            self.tr("Écrire les modifications dans le fichier"),
            on_layer(ctrl.save),
        )
        self.action_discard_edits = self._make_action(
            self.tr("Abandonner"), "edit_cancel",
            self.tr("Abandonner les modifications non enregistrées"),
            on_layer(ctrl.discard),
        )
        self.action_new_layer = self._make_action(
            self.tr("Nouvelle couche"), "layer_new",
            self.tr("Créer une couche vide (points, lignes ou polygones) pour la dessiner"),
            lambda _checked=False: self.new_layer(),
        )
        # Défaire / refaire sur la couche courante. Le raccourci ne vaut que sur la
        # carte : dans la table attributaire, Ctrl+Z est celui de la table.
        self.action_undo = self._make_action(
            self.tr("Défaire"), "undo",
            self.tr("Défaire la dernière modification de la couche courante (Ctrl+Z sur la carte)"),
            lambda _checked=False: self.undo_edit(), shortcut="Ctrl+Z",
        )
        self.action_redo = self._make_action(
            self.tr("Refaire"), "redo",
            self.tr("Refaire la modification défaite (Ctrl+Y sur la carte)"),
            lambda _checked=False: self.redo_edit(), shortcut="Ctrl+Y",
        )
        for action in (self.action_undo, self.action_redo):
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            self.canvas.addAction(action)
        self.action_style = self._make_action(
            self.tr("Symbologie"), "symbology",
            self.tr("Couleurs, catégories, classes et étiquettes de la couche courante"),
            lambda _checked=False: self.open_style_dialog(),
        )
        self.action_delete_features = self._make_action(
            self.tr("Supprimer"), "delete_feature",
            self.tr("Supprimer les entités sélectionnées de la couche courante"),
            lambda _checked=False: self.delete_selected_features(),
        )
        self.layer_actions = [
            self.action_delete_features,
            self.action_select_expression, self.action_clear_selection,
            self.action_zoom_selection, self.action_open_table, self.action_calculator,
            self.action_add_field, self.action_delete_fields, self.action_toggle_editing,
            self.action_save_edits, self.action_discard_edits,
        ]

        # Analyse : un bouton par outil du catalogue.
        self.tool_actions = {}
        for key, definition in tools().items():
            action = self._make_action(definition.label, definition.icon, definition.description,
                                       lambda _checked=False, k=key: self.open_tool(k))
            self.tool_actions[key] = action
        self.action_toolbox = self._make_action(
            self.tr("Boîte à outils"), "toolbox",
            self.tr("Afficher la liste des outils de géotraitement"), self.show_toolbox,
        )

        # Mise en page
        self.action_new_layout = self._make_action(
            self.tr("Nouvelle mise en page"), "layout_new",
            self.tr("Préparer une carte à imprimer : titre, légende, échelle, flèche du nord"),
            self.new_layout,
        )
        self.action_open_layout = self._make_action(
            self.tr("Mises en page du projet"), "layout_manager",
            self.tr("Rouvrir une mise en page enregistrée dans le projet"), self.open_layout,
        )
        self.action_export_pdf = self._make_action(
            self.tr("PDF"), "export_pdf",
            self.tr("Exporter la mise en page en PDF"),
            lambda: self.export_layout("pdf"),
        )
        self.action_export_png = self._make_action(
            self.tr("PNG"), "export_png",
            self.tr("Exporter la mise en page en image PNG"),
            lambda: self.export_layout("png"),
        )
        self.action_check_quality = self._make_action(
            self.tr("Vérifier la couche"), "quality",
            self.tr("Chercher les géométries invalides, vides ou en double, les chevauchements "
                    "et les trous ; réparer dans une copie"),
            lambda: self.open_quality_dialog(),
        )
        self.action_package = self._make_action(
            self.tr("Paquet du projet"), "package",
            self.tr("Copier le projet et toutes ses données dans un dossier, pour l'ouvrir "
                    "sur un autre PC sans Internet"),
            lambda: self.open_package_dialog(),
        )

        # Insérer
        self.action_add_data = self._make_action(
            self.tr("Ajouter des données"), "data_add",
            self.tr("Ajouter un shapefile, GeoPackage, GeoJSON, GeoTIFF ou CSV "
                    "(on peut aussi glisser-déposer les fichiers sur la carte)"),
            self.choose_data_files, shortcut="Ctrl+Shift+A",
        )
        self.action_add_csv = self._make_action(
            self.tr("Points XY (CSV)"), "csv_xy",
            self.tr("Créer une couche de points à partir d'un fichier CSV"),
            self.choose_csv_file,
        )
        self.action_osm = self._make_action(
            self.tr("OpenStreetMap"), "osm",
            self.tr("Extraire routes, écoles, centres de santé, marchés, localités… d'un "
                    "fichier OpenStreetMap téléchargé (.osm.pbf), sans Internet"),
            lambda: self.open_osm_dialog(),
        )
        self.action_add_basemap = self._make_action(
            self.tr("Fond de carte"), "basemap",
            self.tr("Ajouter OpenStreetMap, un service de tuiles XYZ ou un service WMS "
                    "(connexion Internet nécessaire)"),
            self.add_basemap,
        )
        self.action_add_communes = self._make_action(
            self.tr("Communes"), "boundaries",
            self.tr("Ajouter les 77 communes du Bénin (données intégrées, sans Internet)"),
            lambda: self.add_benin_boundaries(COMMUNES_LAYER),
        )
        self.action_add_departments = self._make_action(
            self.tr("Départements"), "boundaries",
            self.tr("Ajouter les 12 départements du Bénin (données intégrées, sans Internet)"),
            lambda: self.add_benin_boundaries(DEPARTMENTS_LAYER),
        )
        # Inondation
        self.action_flood = self._make_action(
            self.tr("Zones inondables"), "flood",
            self.tr("Zones inondables indicatives à partir d'un MNT et des cours d'eau ; "
                    "éléments exposés"),
            lambda: self.open_flood_dialog(),
        )
        # Foncier
        self.action_new_parcel = self._make_action(
            self.tr("Nouvelle parcelle"), "parcel_new",
            self.tr("Créer une parcelle à partir des coordonnées de ses bornes"),
            lambda: self.new_parcel(),
        )
        self.action_parcel_sheet = self._make_action(
            self.tr("Fiche parcellaire"), "parcel_sheet",
            self.tr("Plan de la parcelle, tableau des bornes et des côtés, en PDF"),
            lambda: self.export_parcel_sheet(),
        )
        self.action_parcel_register = self._make_action(
            self.tr("Registre"), "parcel_register",
            self.tr("Tableau de toutes les parcelles (surface, propriétaire, commune), "
                    "en CSV ou Excel"),
            lambda: self.export_parcel_register(),
        )
        self.action_all_parcel_sheets = self._make_action(
            self.tr("Toutes les fiches"), "parcel_sheets",
            self.tr("Les fiches de toutes les parcelles (ou des parcelles sélectionnées) "
                    "dans un seul PDF"),
            lambda: self.export_all_parcel_sheets(),
        )
        self.action_check_overlaps = self._make_action(
            self.tr("Chevauchements"), "overlaps",
            self.tr("Trouver les parcelles qui se superposent dans la couche choisie"),
            lambda: self.check_overlaps(),
        )
        self.action_go_to_commune = self._make_action(
            self.tr("Aller à une commune"), "go_to_commune",
            self.tr("Chercher une commune du Bénin et centrer la carte sur elle"),
            lambda: self.go_to_commune(), shortcut="Ctrl+G",
        )
        self.action_contours = self._make_action(
            self.tr("Courbes de niveau"), "contours",
            self.tr("Tracer les courbes de niveau d'un MNT (intervalle au choix)"),
            lambda: self.open_relief_dialog("contours"),
        )
        self.action_slope = self._make_action(
            self.tr("Pentes"), "slope",
            self.tr("Carte des pentes d'un MNT, en pourcentage ou en degrés"),
            lambda: self.open_relief_dialog("slope"),
        )
        self.action_hillshade = self._make_action(
            self.tr("Ombrage"), "hillshade",
            self.tr("Relief ombré d'un MNT, pour mieux lire le terrain"),
            lambda: self.open_relief_dialog("hillshade"),
        )
        self.action_aspect = self._make_action(
            self.tr("Exposition"), "aspect",
            self.tr("Exposition des versants d'un MNT : nord, est, sud, ouest…"),
            lambda: self.open_relief_dialog("aspect"),
        )
        # Accessibilité (module 22)
        self.action_accessibility = self._make_action(
            self.tr("Accès"), "service_area",
            self.tr("Trajets par la route : itinéraire, zones desservies autour des services, "
                    "service le plus proche de chaque localité"),
            lambda: self.open_accessibility_dialog(),
        )
        # Hydrologie (module 21)
        self.action_streams = self._make_action(
            self.tr("Cours d'eau"), "streams",
            self.tr("Tracer le réseau des cours d'eau d'un MNT (ordre de Strahler, surface "
                    "drainée)"),
            lambda: self.open_hydrology_dialog("streams"),
        )
        self.action_watershed = self._make_action(
            self.tr("Bassins versants"), "watershed",
            self.tr("Délimiter le bassin versant d'un exutoire (point cliqué ou couche de "
                    "points), ou tous les grands bassins d'un MNT"),
            lambda: self.open_hydrology_dialog("basins"),
        )
        # Rasters et imagerie (module 20)
        raster_tools = [
            ("zonal", self.tr("Statistiques zonales"), "zonal_stats",
             self.tr("Moyenne, minimum, maximum… d'un raster dans chaque polygone "
                     "(ex. altitude moyenne par commune)")),
            ("calculator", self.tr("Calculatrice raster"), "raster_calc",
             self.tr("Calculer un nouveau raster à partir de bandes (expression)")),
            ("ndvi", self.tr("NDVI"), "ndvi",
             self.tr("Indice de végétation d'une image satellite (rouge et proche infrarouge)")),
            ("reclassify", self.tr("Reclassifier"), "reclassify",
             self.tr("Regrouper les valeurs d'un raster en classes (ex. pentes 0–5 % → 1)")),
            ("clip", self.tr("Découper un raster"), "clip_raster",
             self.tr("Découper un raster selon des polygones ou une commune du Bénin")),
        ]
        self.raster_actions = {}
        for key, text, icon_name, tooltip in raster_tools:
            self.raster_actions[key] = self._make_action(
                text, icon_name, tooltip, lambda _c=False, k=key: self.open_raster_dialog(k))
        self.action_go_to_xy = self._make_action(
            self.tr("Aller à des coordonnées"), "go_to_xy",
            self.tr("Saisir un point (UTM 31N ou degrés), le convertir et centrer la carte sur lui"),
            lambda: self.open_coordinates_dialog(), shortcut="Ctrl+Shift+G",
        )

    def _create_ribbon(self) -> None:
        self.ribbon = Ribbon(self)

        # Onglet Carte
        tab = self.ribbon.add_tab("map", self.tr("Carte"))
        # Grands boutons pour les commandes principales, petits boutons empilés
        # pour les secondaires : l'onglet tient sur un écran de portable.
        group = tab.add_group(self.tr("Projet"))
        group.add_action(self.action_open_project)
        group.add_small_actions([self.action_new_project, self.action_save_project,
                                 self.action_save_project_as])
        group = tab.add_group(self.tr("Navigation"))
        group.add_action(self.action_pan)
        group.add_small_actions([self.action_zoom_in, self.action_zoom_out,
                                 self.action_full_extent])
        group.add_small_actions([self.action_zoom_previous, self.action_zoom_next])
        group.add_small_actions([self.action_go_to_commune, self.action_go_to_xy,
                                 self.action_zoom_selection])
        group = tab.add_group(self.tr("Interroger"))
        group.add_action(self.action_identify)
        group = tab.add_group(self.tr("Mesurer"))
        group.add_small_actions([self.action_measure_distance, self.action_measure_area])
        group = tab.add_group(self.tr("Sélection"))
        group.add_action(self.action_select)
        group.add_small_actions([self.action_select_expression, self.action_select_location,
                                 self.action_clear_selection])
        group = tab.add_group(self.tr("Affichage"))
        group.add_small_actions([self.action_show_contents, self.action_style])

        # Onglet Insérer
        tab = self.ribbon.add_tab("insert", self.tr("Insérer"))
        group = tab.add_group(self.tr("Données"))
        group.add_action(self.action_add_data)
        group.add_action(self.action_add_csv)
        group.add_action(self.action_osm)
        group = tab.add_group(self.tr("Limites du Bénin"))
        group.add_action(self.action_add_communes)
        group.add_action(self.action_add_departments)
        group = tab.add_group(self.tr("En ligne"))
        group.add_action(self.action_add_basemap)

        # Onglet Analyse
        tab = self.ribbon.add_tab("analysis", self.tr("Analyse"))
        group = tab.add_group(self.tr("Géotraitement"))
        for key in ("buffer", "intersection", "clip", "union", "dissolve", "reproject"):
            group.add_action(self.tool_actions[key])
        group = tab.add_group(self.tr("Statistiques"))
        group.add_action(self.tool_actions["statistics"])
        group.add_action(self.tool_actions["by_commune"])
        group = tab.add_group(self.tr("Relief"))
        group.add_small_actions([self.action_contours, self.action_slope, self.action_hillshade])
        group.add_action(self.action_profile)
        group = tab.add_group(self.tr("Territoire"))
        group.add_action(self.action_flood)
        group.add_action(self.action_accessibility)
        group = tab.add_group(self.tr("Outils"))
        group.add_action(self.action_toolbox)

        # Onglet Imagerie (module 20)
        tab = self.ribbon.add_tab("imagery", self.tr("Imagerie"))
        group = tab.add_group(self.tr("Zones"))
        group.add_action(self.raster_actions["zonal"])
        group = tab.add_group(self.tr("Calculs"))
        for key in ("calculator", "ndvi", "reclassify"):
            group.add_action(self.raster_actions[key])
        group = tab.add_group(self.tr("Découpe"))
        group.add_action(self.raster_actions["clip"])
        group = tab.add_group(self.tr("Hydrologie"))
        group.add_action(self.action_streams)
        group.add_action(self.action_watershed)
        group.add_action(self.action_aspect)

        # Onglet Édition
        tab = self.ribbon.add_tab("edit", self.tr("Édition"))
        group = tab.add_group(self.tr("Géométries"))
        group.add_action(self.action_new_layer)
        group.add_action(self.action_draw)
        group.add_small_actions([self.action_vertex, self.action_move_feature,
                                 self.action_delete_features])
        group = tab.add_group(self.tr("Données attributaires"))
        group.add_small_actions([self.action_open_table, self.action_calculator,
                                 self.action_join])
        group = tab.add_group(self.tr("Champs"))
        group.add_small_actions([self.action_add_field, self.action_delete_fields])
        group = tab.add_group(self.tr("Session de modification"))
        group.add_action(self.action_toggle_editing)
        group.add_small_actions([self.action_save_edits, self.action_discard_edits])
        group.add_small_actions([self.action_undo, self.action_redo])
        group = tab.add_group(self.tr("Contrôle"))
        group.add_action(self.action_check_quality)

        # Onglet Mise en page
        tab = self.ribbon.add_tab("layout", self.tr("Mise en page"))
        group = tab.add_group(self.tr("Carte"))
        group.add_action(self.action_new_layout)
        group.add_action(self.action_open_layout)
        group = tab.add_group(self.tr("Exporter"))
        group.add_action(self.action_export_pdf)
        group.add_action(self.action_export_png)
        group = tab.add_group(self.tr("Partager"))
        group.add_action(self.action_package)

        # Onglet Foncier
        tab = self.ribbon.add_tab("land", self.tr("Foncier"))
        group = tab.add_group(self.tr("Parcelles"))
        group.add_action(self.action_new_parcel)
        group.add_action(self.action_parcel_sheet)
        group = tab.add_group(self.tr("Documents"))
        group.add_action(self.action_parcel_register)
        group.add_action(self.action_all_parcel_sheets)
        group = tab.add_group(self.tr("Contrôle"))
        group.add_action(self.action_check_overlaps)

        # Onglet Kpanlingan
        tab = self.ribbon.add_tab("assistant", self.tr("Kpanlingan"))
        group = tab.add_group(self.tr("Assistant"))
        group.add_action(self._make_action(
            self.tr("Demander à Kpanlingan"), "assistant",
            self.tr("Décrire une analyse en français : Kpanlingan propose un plan à valider"),
            self.show_assistant, shortcut="Ctrl+K"))
        group.add_action(self._make_action(
            self.tr("Réglages"), "settings",
            self.tr("Clé API de Kpanlingan (enregistrée chiffrée)"),
            self.assistant_panel.open_settings))
        group = tab.add_group(self.tr("Voix"))
        group.add_action(self.action_talk)
        group.add_action(self.action_preferences)

        # Onglet Aide
        tab = self.ribbon.add_tab("help", self.tr("Aide"))
        group = tab.add_group(self.tr("Aide"))
        group.add_action(self.action_help)
        group.add_action(self.action_diagnostic)
        group.add_small_actions([self.action_log_folder])
        group = tab.add_group(self.tr("CGIS"))
        group.add_action(self.action_about)

        # Le « menu widget » de QMainWindow est placé tout en haut : idéal pour un ruban.
        self.setMenuWidget(self.ribbon)

    def _create_status_bar(self) -> None:
        status = self.statusBar()

        # Crédit obligatoire des fonds de carte (ex. « © contributeurs OpenStreetMap »).
        self.attribution_label = QLabel(self)
        self.attribution_label.setObjectName("AttributionLabel")
        self.attribution_label.setStyleSheet("color: #505050;")
        status.addWidget(self.attribution_label)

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

        # Accrochage aux sommets et aux bords (enregistré avec le projet).
        self.snapping_button = QToolButton(self)
        self.snapping_button.setObjectName("SnappingButton")
        self.snapping_button.setAutoRaise(True)
        self.snapping_button.setCheckable(True)
        self.snapping_button.setIcon(icon("snapping"))
        self.snapping_button.setText(self.tr("Accrochage"))
        self.snapping_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.snapping_button.setToolTip(self.tr(
            "Accrochage : en dessinant ou en modifiant, les clics se collent aux sommets "
            "et aux bords des entités voisines"))
        self.snapping_button.toggled.connect(self.set_snapping)
        status.addPermanentWidget(self.snapping_button)

        # Langue de l'interface (appliquée au prochain démarrage).
        self.language_button = QToolButton(self)
        self.language_button.setObjectName("LanguageButton")
        self.language_button.setAutoRaise(True)
        self.language_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.language_button.setText(translations.current_language().upper())
        self.language_button.setToolTip(self.tr("Langue de l'interface"))
        self.language_menu = QMenu(self.language_button)
        self.language_menu.aboutToShow.connect(self._fill_language_menu)
        self.language_button.setMenu(self.language_menu)
        status.addPermanentWidget(self.language_button)

    def _fill_language_menu(self) -> None:
        """Une entrée par langue, avec l'avancement de sa traduction."""
        self.language_menu.clear()
        current = translations.current_language()
        for code, name in translations.LANGUAGES.items():
            if code == translations.SOURCE_LANGUAGE:
                text = name
                available = True
            else:
                done, total = translations.completion(code)
                percent = int(100 * done / total) if total else 0
                text = self.tr("{0} — traduit à {1} %").format(name, percent)
                available = done > 0
            action = self.language_menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(code == current)
            action.setEnabled(available)
            if not available:
                action.setToolTip(self.tr("Pas encore traduit : les fichiers de traduction "
                                          "s'ouvrent avec Qt Linguist."))
            action.triggered.connect(lambda _checked=False, c=code: self.choose_language(c))

    def choose_language(self, language: str) -> None:
        """Enregistre la langue ; elle s'applique au prochain démarrage."""
        translations.set_language(language)
        self.show_message(self.tr("La langue choisie ({0}) s'appliquera au prochain démarrage "
                                  "de CGIS.").format(translations.LANGUAGES[language]),
                          Qgis.MessageLevel.Info, duration=10)

    def _connect_signals(self) -> None:
        self.canvas.xyCoordinates.connect(self._on_cursor_moved)
        self.canvas.scaleChanged.connect(self._on_canvas_scale_changed)
        self.scale_combo.scaleChanged.connect(self._on_scale_entered)
        self.canvas.zoomLastStatusChanged.connect(self.action_zoom_previous.setEnabled)
        self.canvas.zoomNextStatusChanged.connect(self.action_zoom_next.setEnabled)
        self.project.crsChanged.connect(self._on_project_crs_changed)
        self.project.fileNameChanged.connect(self._update_title)
        self.project.isDirtyChanged.connect(self._update_title)
        # Le crédit des fonds de carte suit l'arbre des couches (ajout, retrait,
        # case cochée). Le signal layersAdded du projet arrive trop tôt : la
        # couche n'est pas encore dans l'arbre à ce moment-là.
        root = self.project.layerTreeRoot()
        root.addedChildren.connect(self._update_attribution)
        root.removedChildren.connect(self._update_attribution)
        root.visibilityChanged.connect(self._update_attribution)
        # Le moteur de QGIS ne marque pas seul le projet comme « modifié » quand on
        # ajoute, retire, renomme ou masque une couche : c'est le rôle de l'application.
        for signal in (root.addedChildren, root.removedChildren, root.visibilityChanged,
                       root.nameChanged, self.project.crsChanged):
            signal.connect(self._mark_project_dirty)
        self.layers_panel.zoom_to_layer_requested.connect(self.zoom_to_layer)
        self.layers_panel.style_requested.connect(self.open_style_dialog)
        self.tool_identify.results_ready.connect(self.identify_panel.show_results)
        self.tool_select.message.connect(self.show_message)
        for tool in (self.tool_measure_distance, self.tool_measure_area, self.tool_profile):
            tool.measured.connect(self.measure_overlay.show_measurement)
        self.tool_profile.line_finished.connect(self.show_profile)
        for tool in self.draw_tools.values():
            tool.digitizingCompleted.connect(self._on_feature_drawn)
        for tool in (self.tool_vertex, self.tool_move_feature):
            tool.message.connect(self.show_message)
            tool.edited.connect(self.update_layer_actions)
        self.project.snappingConfigChanged.connect(self._on_snapping_changed)
        self.project.layersWillBeRemoved.connect(self._forget_removed_layers)
        self.layers_panel.view.currentLayerChanged.connect(self._follow_current_layer)
        self.controller.message.connect(self._on_controller_message)
        self.controller.state_changed.connect(self.update_layer_actions)
        self.layers_panel.view.currentLayerChanged.connect(self.update_layer_actions)
        self.layers_panel.open_table_requested.connect(self.open_attribute_table)
        self.layers_panel.export_requested.connect(self.export_layer_interactive)
        self.geoprocessing_panel.result_ready.connect(self._on_geoprocessing_result)
        self.geoprocessing_panel.message.connect(self._on_controller_message)

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------
    def show_message(self, text: str, level=Qgis.MessageLevel.Info, duration: int = 6) -> None:
        """Affiche un message non bloquant au-dessus de la carte."""
        titles = {
            Qgis.MessageLevel.Info: self.tr("Information"),
            Qgis.MessageLevel.Success: self.tr("Terminé"),
            Qgis.MessageLevel.Warning: self.tr("Attention"),
            Qgis.MessageLevel.Critical: self.tr("Erreur"),
        }
        # Les erreurs restent affichées jusqu'à ce que l'utilisateur les ferme.
        if level == Qgis.MessageLevel.Critical:
            duration = 0
        self.message_bar.pushMessage(titles.get(level, ""), text, level, duration)

    def _on_controller_message(self, text: str, level) -> None:
        self.show_message(text, level if level is not None else Qgis.MessageLevel.Info)

    # ------------------------------------------------------------------
    # Couche courante et données attributaires
    # ------------------------------------------------------------------
    def current_layer(self):
        """Couche choisie dans le panneau Contenu (ou ``None``)."""
        return self.layers_panel.view.currentLayer()

    def current_vector_layer(self):
        layer = self.current_layer()
        return layer if isinstance(layer, QgsVectorLayer) else None

    def _on_current_layer(self, function):
        """Adapte une fonction ``f(couche)`` pour l'appliquer à la couche courante."""
        def run(*_args):
            layer = self.current_vector_layer()
            if layer is None:
                self.show_message(self.tr("Choisissez d'abord une couche vecteur dans le panneau Contenu."))
                self.update_layer_actions()
                return
            function(layer)
            self.update_layer_actions()
        return run

    def update_layer_actions(self, *args) -> None:
        """Active les commandes selon la couche courante et son état de modification."""
        layer = self.current_vector_layer()
        for action in self.layer_actions:
            action.setEnabled(layer is not None)
        editable = layer is not None and layer.isEditable()
        self.action_toggle_editing.setChecked(editable)
        self.action_save_edits.setEnabled(editable)
        self.action_discard_edits.setEnabled(editable)
        self.action_undo.setEnabled(editable)
        self.action_redo.setEnabled(editable)

    # ------------------------------------------------------------------
    # Nouvelle couche (module 12)
    # ------------------------------------------------------------------
    def ask_new_layer(self):
        """Ouvre le dialogue « Nouvelle couche » ; retourne ses valeurs, ou ``None``."""
        folder = self.project.homePath() or self._last_directory()
        dialog = NewLayerDialog(folder, self)
        return dialog.values() if dialog.exec() else None

    def new_layer(self):
        """Crée une couche vide, l'ajoute à la carte et ouvre sa session de modification."""
        values = self.ask_new_layer()
        if values is None:
            return None
        try:
            source = create_layer(values["path"], values["geometry"], values["fields"],
                                  values["crs_authid"], values["name"])
        except NewLayerError as error:
            self.show_message(str(error), Qgis.MessageLevel.Critical)
            return None
        self._remember_directory(values["path"])
        layer = QgsVectorLayer(source, values["name"], "ogr")
        add_layer(self.project, layer)
        self.layers_panel.view.setCurrentLayer(layer)
        start_editing(layer)
        self.update_layer_actions()
        self.show_message(
            self.tr("Couche « {0} » créée dans {1}. Elle est prête à être dessinée.")
            .format(layer.name(), values["path"]), Qgis.MessageLevel.Success)
        return layer

    # ------------------------------------------------------------------
    # Dessin d'entités (module 12)
    # ------------------------------------------------------------------
    def edit_tools(self) -> dict:
        """Outils d'édition des géométries actifs ou activables, par nom."""
        return {"vertex": self.tool_vertex, "move": self.tool_move_feature,
                **{"draw_" + kind: tool for kind, tool in self.draw_tools.items()}}

    def start_editing_tool(self, name: str) -> bool:
        """Active « draw », « vertex » ou « move » sur la couche courante.

        Une session de modification est ouverte au besoin ; en cas d'impossibilité
        (pas de couche, couche sans géométrie ou en lecture seule), on revient à
        l'outil Déplacer la carte avec un message.
        """
        layer = self.current_vector_layer()
        try:
            check_drawable(layer)
            if name == "draw":
                self.tool_draw = self.draw_tools[geometry_kind(layer)]
                tool = self.tool_draw
            else:
                tool = self.edit_tools()[name]
            tool.set_target(layer)
        except DigitizingError as error:
            self.show_message(str(error), Qgis.MessageLevel.Warning)
            self.action_pan.trigger()
            return False
        self.canvas.setMapTool(tool)
        self.update_layer_actions()
        hints = {
            "draw": self.tr("Dessin dans « {0} » : clic pour chaque sommet, clic droit pour "
                            "terminer, Échap pour abandonner."),
            "vertex": self.tr("Sommets de « {0} » : appuyez sur un sommet et faites-le "
                              "glisser."),
            "move": self.tr("Déplacement dans « {0} » : appuyez sur une entité et "
                            "faites-la glisser."),
        }
        self.show_message(hints[name].format(layer.name()))
        return True

    def start_drawing(self) -> bool:
        """Active l'outil « Dessiner » sur la couche courante."""
        return self.start_editing_tool("draw")

    def _follow_current_layer(self, *args) -> None:
        """Si un outil d'édition est actif, il suit la couche choisie dans le panneau Contenu."""
        current = self.canvas.mapTool()
        for name, tool in self.edit_tools().items():
            if current is tool:
                self.start_editing_tool("draw" if name.startswith("draw") else name)
                return

    def _forget_removed_layers(self, layer_ids) -> None:
        """Une couche va disparaître : les outils d'édition et le canevas la lâchent.

        Sans cela, l'outil actif (ou le canevas) garderait un pointeur vers une
        couche détruite, ce qui fait planter l'application au clic suivant.
        """
        removed = set(layer_ids)
        current = self.canvas.currentLayer()
        if current is not None and current.id() in removed:
            self.canvas.setCurrentLayer(None)
        tool = self.canvas.mapTool()
        layer = tool.layer() if tool in self.edit_tools().values() else None
        if layer is not None and layer.id() in removed:
            self.action_pan.trigger()

    def delete_selected_features(self) -> int:
        """Supprime les entités sélectionnées de la couche courante (annulable)."""
        try:
            count = delete_selected(self.current_vector_layer())
        except DigitizingError as error:
            self.show_message(str(error), Qgis.MessageLevel.Warning)
            return 0
        self.update_layer_actions()
        self.show_message(self.tr("{0} entité(s) supprimée(s). Ctrl+Z pour annuler, "
                                  "Enregistrer pour valider.").format(count),
                          Qgis.MessageLevel.Success, duration=3)
        return count

    def undo_edit(self) -> bool:
        """Défait la dernière modification de la couche courante."""
        layer = self.current_vector_layer()
        if layer is None or not layer.isEditable():
            return False
        with busy():
            done = undo_last(layer)
        if not done:
            self.show_message(self.tr("Rien à défaire dans « {0} ».").format(layer.name()))
        layer.triggerRepaint()
        return done

    def redo_edit(self) -> bool:
        """Refait la modification défaite de la couche courante."""
        layer = self.current_vector_layer()
        if layer is None or not layer.isEditable() or not layer.undoStack().canRedo():
            return False
        layer.undoStack().redo()
        layer.triggerRepaint()
        return True

    def set_snapping(self, enabled: bool) -> None:
        """Active ou désactive l'accrochage (bouton de la barre d'état)."""
        if enabled != snapping_enabled(self.project):
            set_snapping(self.project, enabled)

    def _on_snapping_changed(self, config) -> None:
        """Réglage d'accrochage modifié (bouton, ouverture d'un projet…)."""
        self.snapping_utils.setConfig(config)
        self.snapping_button.blockSignals(True)
        self.snapping_button.setChecked(config.enabled())
        self.snapping_button.blockSignals(False)

    def ask_feature_attributes(self, layer: QgsVectorLayer):
        """Formulaire des attributs ; retourne les valeurs, ou ``None`` si l'on renonce."""
        dialog = AttributeFormDialog(layer, self)
        return dialog.values() if dialog.exec() else None

    def _on_feature_drawn(self, feature) -> None:
        layer = self.tool_draw.layer()
        if not isinstance(layer, QgsVectorLayer):
            return
        values = self.ask_feature_attributes(layer)
        if values is None:
            self.show_message(self.tr("Entité non ajoutée."))
            return
        try:
            add_drawn_feature(layer, feature.geometry(), values)
        except DigitizingError as error:
            self.show_message(str(error), Qgis.MessageLevel.Warning)
            return
        self.update_layer_actions()
        self.show_message(self.tr("Entité ajoutée à « {0} » ({1} au total). Pensez à "
                                  "enregistrer.").format(layer.name(), layer.featureCount()),
                          Qgis.MessageLevel.Success, duration=3)

    def open_style_dialog(self, layer=None):
        """Ouvre la symbologie de ``layer`` (par défaut : la couche courante)."""
        layer = layer or self.layers_panel.view.currentLayer()
        if layer is None or is_basemap(layer):
            self.show_message(self.tr("Choisissez d'abord une couche dans le panneau Contenu."),
                              Qgis.MessageLevel.Warning)
            return None
        dialog = StyleDialog(layer, self)
        dialog.exec()
        return dialog

    def open_attribute_table(self, layer: QgsVectorLayer):
        return self.table_panel.open_layer(layer)

    def editing_layers(self) -> list:
        return [layer for layer in self.project.mapLayers().values()
                if isinstance(layer, QgsVectorLayer) and layer.isEditable()]

    def _confirm_layer_removal(self, layers: list) -> bool:
        editing = [layer for layer in layers if isinstance(layer, QgsVectorLayer)
                   and layer.isEditable()]
        return self.controller.resolve_pending_changes(editing)

    def closeEvent(self, event) -> None:
        """Avant de quitter : modifications non enregistrées et résultats temporaires."""
        if self.confirm_project_close():
            self.assistant_panel.shutdown()
            self.voice.shutdown()
            self.close_flood_dialog()
            self.close_hydrology_dialog()
            self.close_accessibility_dialog()
            self.close_osm_dialog()
            self.close_profile_dialog()
            # Outil neutre avant la destruction : l'outil de dessin QGIS, désactivé
            # par le canevas mourant, relirait sinon une couche déjà détruite.
            self.canvas.setMapTool(self.tool_pan)
            event.accept()
        else:
            event.ignore()

    # ------------------------------------------------------------------
    # Projet : ouvrir, enregistrer
    # ------------------------------------------------------------------
    def ask_save_project_changes(self) -> str:
        """« Enregistrer les modifications du projet ? » → ``"save"``, ``"discard"`` ou ``"cancel"``."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(self.tr("Projet modifié"))
        box.setText(self.tr("Le projet « {0} » a été modifié. Enregistrer les modifications ?")
                    .format(self.project.baseName() or self.tr("Sans titre")))
        save = box.addButton(self.tr("Enregistrer"), QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton(self.tr("Ne pas enregistrer"),
                                QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(self.tr("Annuler"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save)
        box.setEscapeButton(cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save:
            return "save"
        if clicked is discard:
            return "discard"
        return "cancel"

    def confirm_project_close(self) -> bool:
        """Avant de quitter le projet courant (Nouveau, Ouvrir, Quitter).

        Dans l'ordre : données en cours de modification, résultats temporaires
        (perdus dans tous les cas), puis modifications du projet lui-même.
        Retourne ``False`` si l'utilisateur annule.
        """
        if not self.controller.resolve_pending_changes(self.editing_layers()):
            return False
        temporary = self.temporary_results()
        if temporary and not self.ask_lose_temporary(temporary):
            return False
        nothing_to_save = not self.project.mapLayers() and not self.project.fileName()
        if not self.project.isDirty() or nothing_to_save:
            return True
        answer = self.ask_save_project_changes()
        if answer == "cancel":
            return False
        if answer == "save":
            return self.save_project(temporary_confirmed=bool(temporary))
        return True

    def ask_project_save_path(self) -> str:
        """Demande où enregistrer le projet ; chaîne vide si annulé."""
        current = self.project.fileName()
        if current:
            suggested = os.path.splitext(current)[0] + ".qgz"
        else:
            suggested = os.path.join(self._last_directory(), self.tr("projet") + ".qgz")
        path, _ = QFileDialog.getSaveFileName(
            self, self.tr("Enregistrer le projet"), suggested,
            self.tr("Projet CGIS / QGIS") + " (*.qgz)")
        return path

    def ask_project_open_path(self) -> str:
        """Demande quel projet ouvrir ; chaîne vide si annulé."""
        path, _ = QFileDialog.getOpenFileName(
            self, self.tr("Ouvrir un projet"), self._last_directory(),
            self.tr("Projets CGIS / QGIS") + " (*.qgz *.qgs)")
        return path

    def ask_save_with_temporary(self, layers: list) -> bool:
        """Prévient que les résultats temporaires ne seront pas enregistrés."""
        names = "\n".join(f"• {layer.name()}" for layer in layers)
        answer = QMessageBox.question(
            self, self.tr("Résultats temporaires"),
            self.tr("Ces résultats temporaires ne sont pas enregistrés dans le projet : "
                    "ils seront vides à la réouverture.\n{0}\n\nPour les garder, annulez "
                    "et exportez-les d'abord (clic droit → Exporter…).\n\n"
                    "Enregistrer le projet quand même ?").format(names),
        )
        return answer == QMessageBox.StandardButton.Yes

    def save_project(self, *args, temporary_confirmed: bool = False) -> bool:
        """Enregistre le projet (en demandant le fichier la première fois)."""
        path = self.project.fileName()
        if not path or not is_project_file(path):
            return self.save_project_as(temporary_confirmed=temporary_confirmed)
        return self._write_project(path, temporary_confirmed)

    def save_project_as(self, *args, temporary_confirmed: bool = False) -> bool:
        path = self.ask_project_save_path()
        if not path:
            return False
        if not path.lower().endswith(".qgz"):
            path += ".qgz"  # Cafoui enregistre toujours au format compressé
        return self._write_project(path, temporary_confirmed)

    def _write_project(self, path: str, temporary_confirmed: bool) -> bool:
        temporary = self.temporary_results()
        if temporary and not temporary_confirmed and not self.ask_save_with_temporary(temporary):
            return False
        try:
            written = save_project(self.project, path, self.canvas.extent(),
                                   self.canvas.mapSettings().destinationCrs())
        except ProjectError as error:
            self.show_message(str(error), Qgis.MessageLevel.Critical)
            return False
        self._remember_directory(written)
        self._update_title()
        pending = [layer.name() for layer in self.editing_layers() if layer.isModified()]
        if pending:
            # Le projet ne contient pas les données : les modifications des
            # couches s'écrivent à part (Édition → Enregistrer).
            self.show_message(
                self.tr("Projet enregistré : {0}. Attention : les modifications de {1} ne sont "
                        "pas encore écrites dans les données (onglet Édition → Enregistrer).")
                .format(written, ", ".join(f"« {name} »" for name in pending)),
                Qgis.MessageLevel.Warning, duration=15)
        else:
            self.show_message(self.tr("Projet enregistré : {0}").format(written),
                              Qgis.MessageLevel.Success)
        return True

    def open_project(self, path: str = None) -> bool:
        """Ouvre un projet (après avoir réglé le sort du projet courant)."""
        if not self.confirm_project_close():
            return False
        if not path:
            path = self.ask_project_open_path()
            if not path:
                return False
        self._clear_views()
        try:
            report = open_project(self.project, path)
        except ProjectError as error:
            self.zoom_to_benin()
            self._reset_extent_history()
            self._update_title()
            self.update_layer_actions()
            self.show_message(str(error), Qgis.MessageLevel.Critical)
            return False
        self._remember_directory(path)
        crs = self.canvas.mapSettings().destinationCrs()
        extent = saved_view_extent(self.project, crs)
        if extent is not None:
            self.canvas.setExtent(extent)
            self.canvas.refresh()
        elif self.project.mapLayers():
            self.zoom_to_layers(list(self.project.mapLayers().values()))
        else:
            self.zoom_to_benin()
        self._reset_extent_history()
        self._update_title()
        self._update_attribution()
        self.update_layer_actions()
        if report.missing_layers:
            self.show_message(
                self.tr("Données introuvables (fichier déplacé, renommé ou supprimé) : {0}.")
                .format(", ".join(report.missing_layers)), Qgis.MessageLevel.Warning, duration=0)
        if report.emptied_layers:
            self.show_message(
                self.tr("Ces résultats temporaires n'avaient pas été exportés : ils sont vides. "
                        "{0}").format(", ".join(report.emptied_layers)),
                Qgis.MessageLevel.Warning, duration=0)
        if not report.missing_layers and not report.emptied_layers:
            self.show_message(self.tr("Projet ouvert : {0}").format(os.path.basename(path)),
                              Qgis.MessageLevel.Success)
        return True

    # ------------------------------------------------------------------
    # Mise en page
    # ------------------------------------------------------------------
    def close_layout_dialog(self) -> None:
        if self.layout_dialog is not None:
            self.layout_dialog.close()
            self.layout_dialog.deleteLater()
            self.layout_dialog = None

    def _show_layout_dialog(self, settings=None) -> LayoutDialog:
        """Ouvre la fenêtre de mise en page (une seule à la fois)."""
        self.close_layout_dialog()
        dialog = LayoutDialog(self.project, self.canvas, settings, self)
        dialog.message.connect(self._on_controller_message)
        self.layout_dialog = dialog
        dialog.show()
        dialog.raise_()
        return dialog

    def new_layout(self) -> LayoutDialog:
        return self._show_layout_dialog()

    def ask_layout_name(self, names: list) -> str:
        """Demande quelle mise en page rouvrir (chaîne vide : annulé)."""
        name, accepted = QInputDialog.getItem(
            self, self.tr("Mises en page du projet"), self.tr("Mise en page à ouvrir :"),
            names, 0, False)
        return name if accepted else ""

    def open_layout(self) -> LayoutDialog:
        names = saved_layout_names(self.project)
        if not names:
            self.show_message(self.tr(
                "Aucune mise en page enregistrée dans ce projet. Créez-en une avec "
                "« Nouvelle mise en page », puis « Enregistrer dans le projet »."))
            return None
        name = self.ask_layout_name(names)
        if not name:
            return None
        return self._show_layout_dialog(load_layout_settings(self.project, name))

    def export_layout(self, kind: str) -> str:
        """Exporte la mise en page ouverte (ou une nouvelle, avec les réglages par défaut)."""
        dialog = self.layout_dialog if self.layout_dialog is not None else self.new_layout()
        if kind == "pdf":
            return dialog.export_pdf_interactive()
        return dialog.export_png_interactive()

    # ------------------------------------------------------------------
    # Géotraitement et export
    # ------------------------------------------------------------------
    def open_tool(self, key: str):
        return self.geoprocessing_panel.open_tool(key)

    def show_assistant(self) -> None:
        self.assistant_panel.show()
        self.assistant_panel.raise_()
        self.assistant_panel.request_edit.setFocus()

    def _open_tool_for_assistant(self, key: str, values: dict, only_selected: bool) -> None:
        """« Modifier » dans Kpanlingan : l'outil s'ouvre, déjà rempli."""
        form = self.open_tool(key)
        form.set_values(values, only_selected)

    def show_toolbox(self) -> None:
        self.geoprocessing_panel.show_tools()
        self.geoprocessing_panel.show()
        self.geoprocessing_panel.raise_()

    def _on_geoprocessing_result(self, result) -> None:
        add_layer(self.project, result.layer)
        self.show_message(
            self.tr("« {0} » ajoutée à la carte ({1} entité(s)). C'est une couche temporaire : "
                    "exportez-la (clic droit → Exporter…) pour la garder.")
            .format(result.layer.name(), result.feature_count),
            Qgis.MessageLevel.Success, duration=10,
        )

    def temporary_results(self) -> list:
        return [layer for layer in self.project.mapLayers().values() if is_temporary_result(layer)]

    def ask_lose_temporary(self, layers: list) -> bool:
        """Demande confirmation avant de perdre des résultats temporaires."""
        names = "\n".join(f"• {layer.name()}" for layer in layers)
        answer = QMessageBox.question(
            self, self.tr("Résultats temporaires"),
            self.tr("Ces résultats temporaires n'ont pas été exportés et seront perdus :\n{0}\n\n"
                    "Continuer quand même ?").format(names),
        )
        return answer == QMessageBox.StandardButton.Yes

    def _confirm_temporary_loss(self) -> bool:
        layers = self.temporary_results()
        return not layers or self.ask_lose_temporary(layers)

    def ask_export_path(self, layer) -> str:
        """Demande où enregistrer la couche ; retourne le chemin, ou une chaîne vide."""
        filters = ";;".join([
            self.tr("GeoPackage") + " (*.gpkg)",
            self.tr("Shapefile") + " (*.shp)",
            self.tr("GeoJSON") + " (*.geojson)",
            self.tr("GPS (GPX : points et traces)") + " (*.gpx)",
            self.tr("Google Earth, téléphone (KML)") + " (*.kml)",
        ])
        suggested = os.path.join(self._last_directory(),
                                 "".join(c if c.isalnum() or c in "-_" else "_"
                                         for c in layer.name()) + ".gpkg")
        path, chosen_filter = QFileDialog.getSaveFileName(
            self, self.tr("Exporter « {0} »").format(layer.name()), suggested, filters)
        if path and not os.path.splitext(path)[1]:
            # Extension du filtre choisi : « … (*.gpx) » → « .gpx ».
            match = re.search(r"\*(\.\w+)\)", chosen_filter or "")
            path += match.group(1) if match else ".gpkg"
        return path

    def ask_export_selected(self, layer) -> bool:
        answer = QMessageBox.question(
            self, self.tr("Exporter"),
            self.tr("Exporter seulement les {0} entités sélectionnées ?")
            .format(layer.selectedFeatureCount()),
        )
        return answer == QMessageBox.StandardButton.Yes

    def export_layer_interactive(self, layer) -> bool:
        """Exporte une couche vers un fichier choisi par l'utilisateur.

        Un résultat temporaire exporté en entier est ensuite relié au fichier :
        il devient permanent sans changer de place ni de style dans la carte.
        """
        if not isinstance(layer, QgsVectorLayer):
            self.show_message(self.tr("Seules les couches vecteur peuvent être exportées."))
            return False
        path = self.ask_export_path(layer)
        if not path:
            return False
        only_selected = layer.selectedFeatureCount() > 0 and self.ask_export_selected(layer)
        try:
            source = export_layer(layer, path, only_selected)
        except LayerLoadError as error:
            self.show_message(str(error), Qgis.MessageLevel.Critical)
            return False
        self._remember_directory(path)
        if is_temporary_result(layer) and not only_selected:
            layer.setDataSource(source, layer.name(), "ogr")
            layer.removeCustomProperty(TEMPORARY_RESULT_PROPERTY)
        self.show_message(self.tr("« {0} » exportée dans {1}.").format(layer.name(), path),
                          Qgis.MessageLevel.Success)
        return True

    # ------------------------------------------------------------------
    # Ajout de données
    # ------------------------------------------------------------------
    def _last_directory(self) -> str:
        return QgsSettings().value(LAST_DIRECTORY_KEY, os.path.expanduser("~"))

    def _remember_directory(self, path: str) -> None:
        QgsSettings().setValue(LAST_DIRECTORY_KEY, os.path.dirname(path))

    def file_filters(self) -> str:
        """Filtres de la boîte d'ouverture de fichiers."""
        return ";;".join([
            self.tr("Toutes les données prises en charge")
            + " (*.shp *.gpkg *.geojson *.json *.gpx *.kml *.kmz *.tif *.tiff *.csv *.txt)",
            self.tr("Shapefile") + " (*.shp)",
            self.tr("GeoPackage") + " (*.gpkg)",
            self.tr("GeoJSON") + " (*.geojson *.json)",
            self.tr("GPS (GPX)") + " (*.gpx)",
            self.tr("Google Earth (KML, KMZ)") + " (*.kml *.kmz)",
            self.tr("GeoTIFF") + " (*.tif *.tiff)",
            self.tr("CSV de points") + " (*.csv *.txt)",
        ])

    def choose_data_files(self) -> None:
        paths, _filter = QFileDialog.getOpenFileNames(
            self, self.tr("Ajouter des données"), self._last_directory(), self.file_filters()
        )
        if paths:
            self._remember_directory(paths[0])
            self.add_files(paths)

    def choose_csv_file(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, self.tr("Ajouter des points XY (CSV)"), self._last_directory(),
            self.tr("CSV de points") + " (*.csv *.txt)",
        )
        if path:
            self._remember_directory(path)
            self.add_files([path])

    def ask_sublayers(self, path: str, details: list):
        """Demande quelles couches ouvrir ; retourne leurs noms, ou ``None`` si annulé."""
        dialog = SublayersDialog(path, details, self)
        return dialog.selected_names() if dialog.exec() else None

    def ask_csv_params(self, path: str):
        """Ouvre le dialogue CSV XY ; retourne les paramètres, ou ``None`` si annulé."""
        dialog = CsvXyDialog(path, self)
        return dialog.params() if dialog.exec() else None

    def add_files(self, paths: list) -> list:
        """Ajoute des fichiers à la carte et retourne les couches ajoutées.

        Les erreurs n'interrompent pas l'ajout des autres fichiers : elles
        sont toutes signalées dans la barre de messages.
        """
        added, errors = [], []
        for path in paths:
            try:
                loaded = self._load_path(path)
            except LayerLoadError as error:
                errors.append(str(error))
                continue
            added.extend(self.add_loaded_layers(loaded))
        for error in errors:
            self.show_message(error, Qgis.MessageLevel.Critical)
        return added

    def _load_path(self, path: str) -> list:
        """Charge un fichier, en posant les questions nécessaires ; ``[]`` si annulé."""
        kind = file_kind(path)
        if kind == "csv":
            params = self.ask_csv_params(path)
            return [load_csv_xy(params)] if params is not None else []
        details = list_sublayers(path)
        names = None
        if len(details) > 1:
            names = self.ask_sublayers(path, details)
            if not names:
                return []
        return load_file(path, names)

    def add_loaded_layers(self, loaded: list, basemap: bool = False) -> list:
        """Ajoute au projet des couches chargées ; zoome dessus si la carte était vide."""
        was_empty = not any(not is_basemap(layer) for layer in self.project.mapLayers().values())
        layers = []
        for item in loaded:
            add_layer(self.project, item.layer, basemap=basemap)
            layers.append(item.layer)
            if item.crs_was_missing:
                self.show_message(
                    self.tr("« {0} » n'a pas de SCR : EPSG:32631 lui a été attribué.")
                    .format(item.layer.name()),
                    Qgis.MessageLevel.Warning, duration=12,
                )
        if layers and was_empty and not basemap:
            self.zoom_to_layers(layers)
        return layers

    def add_benin_boundaries(self, level: str):
        """Ajoute les communes ou les départements du Bénin (une seule fois par projet)."""
        for layer in self.project.mapLayers().values():
            if layer.customProperty(BOUNDARIES_PROPERTY, "") == level:
                self.layers_panel.view.setCurrentLayer(layer)
                self.show_message(self.tr("« {0} » est déjà dans la carte.").format(layer.name()))
                return layer
        try:
            layer = load_boundaries(level)
        except BoundariesError as error:
            self.show_message(str(error), Qgis.MessageLevel.Critical)
            return None
        was_empty = not any(not is_basemap(item) for item in self.project.mapLayers().values())
        add_layer(self.project, layer)
        if was_empty:
            self.zoom_to_layers([layer])
        return layer

    def ask_commune(self) -> str:
        """Ouvre la recherche de commune ; retourne le nom choisi (``""`` si annulé)."""
        dialog = CommuneDialog(self)
        return dialog.selected if dialog.exec() else ""

    def go_to_commune(self, name: str = None) -> bool:
        """Centre la carte sur une commune et la fait clignoter."""
        if name is None:
            name = self.ask_commune()
            if not name:
                return False
        crs = self.canvas.mapSettings().destinationCrs()
        try:
            geometry = commune_geometry(name, crs, self.project)
        except BoundariesError as error:
            self.show_message(str(error), Qgis.MessageLevel.Warning)
            return False
        extent = geometry.boundingBox()
        extent.scale(1.15)
        self.canvas.setExtent(extent)
        self.canvas.refresh()
        self.canvas.flashGeometries([geometry], crs)
        return True

    # ------------------------------------------------------------------
    # Coordonnées
    # ------------------------------------------------------------------
    def open_coordinates_dialog(self) -> CoordinatesDialog:
        """Ouvre le dialogue (non bloquant), prérempli avec le centre de la carte."""
        if getattr(self, "coordinates_dialog", None) is None:
            self.coordinates_dialog = CoordinatesDialog(self)
            self.coordinates_dialog.go_requested.connect(self.go_to_point)
            self.coordinates_dialog.finished.connect(lambda _result: self.clear_position_marker())
            self.coordinates_dialog.set_point(self.canvas.center(),
                                              self.canvas.mapSettings().destinationCrs())
        self.coordinates_dialog.show()
        self.coordinates_dialog.raise_()
        return self.coordinates_dialog

    def go_to_point(self, point: QgsPointXY, crs: QgsCoordinateReferenceSystem) -> bool:
        """Centre la carte sur ``point`` (exprimé dans ``crs``) et y pose un repère."""
        map_crs = self.canvas.mapSettings().destinationCrs()
        try:
            target = transform_point(point, crs, map_crs)
        except CoordinateError as error:
            self.show_message(str(error), Qgis.MessageLevel.Warning)
            return False
        # Vue rapprochée (1:5 000) si l'on regarde de trop loin.
        if self.canvas.scale() > GO_TO_POINT_SCALE * 4:
            self.canvas.zoomScale(GO_TO_POINT_SCALE)
        self.canvas.setCenter(target)
        self.canvas.refresh()
        self.clear_position_marker()
        marker = QgsVertexMarker(self.canvas)
        marker.setIconType(QgsVertexMarker.IconType.ICON_CROSS)
        marker.setIconSize(22)
        marker.setPenWidth(3)
        marker.setColor(QColor("#c0392b"))
        marker.setCenter(target)
        self.position_marker = marker
        return True

    def clear_position_marker(self) -> None:
        marker = getattr(self, "position_marker", None)
        if marker is not None:
            self.canvas.scene().removeItem(marker)
            self.position_marker = None

    # ------------------------------------------------------------------
    # Jointure et sélection par localisation
    # ------------------------------------------------------------------
    def open_join_dialog(self) -> JoinDialog:
        dialog = JoinDialog(self.project, self)
        dialog.refresh_layers(self.current_layer())
        dialog.layer_ready.connect(self._on_join_layer)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.join_dialog = dialog
        dialog.show()
        return dialog

    def _on_join_layer(self, layer, message: str) -> None:
        add_layer(self.project, layer)   # couche temporaire, à exporter pour la garder
        self.show_message(message, Qgis.MessageLevel.Success, duration=10)

    def open_location_dialog(self) -> LocationDialog:
        dialog = LocationDialog(self.project, self)
        dialog.refresh_layers(self.current_layer())
        dialog.selected.connect(lambda _layer, _count: self.update_layer_actions())
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.location_dialog = dialog
        dialog.show()
        return dialog

    # ------------------------------------------------------------------
    # Relief
    # ------------------------------------------------------------------
    def open_relief_dialog(self, kind: str = "contours") -> ReliefDialog:
        dialog = ReliefDialog(self.project, self)
        dialog.set_kind(kind)
        dialog.layer_ready.connect(self._on_relief_layer)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.relief_dialog = dialog
        dialog.show()
        return dialog

    def open_raster_dialog(self, tool: str = "zonal") -> RasterDialog:
        """Rasters (module 20) : statistiques zonales, calculatrice, NDVI, reclassification,
        découpe."""
        dialog = RasterDialog(self.project, self)
        dialog.set_tool(tool)
        dialog.layer_ready.connect(self._on_raster_layer)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.raster_dialog = dialog
        dialog.show()
        return dialog

    def _on_raster_layer(self, layer, message: str, temporary: bool) -> None:
        if temporary:   # statistiques zonales : copie en mémoire, à exporter pour la garder
            layer.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
            message = self.tr("« {0} » ajoutée. {1}").format(layer.name(), message)
        add_layer(self.project, layer)
        self.show_message(message, Qgis.MessageLevel.Success, duration=10)

    def _on_relief_layer(self, layer, message: str) -> None:
        """Résultat enregistré dans un fichier : ce n'est pas une couche temporaire."""
        add_layer(self.project, layer)
        self.show_message(message, Qgis.MessageLevel.Success, duration=10)

    def profile_dem(self):
        """MNT du profil : la couche courante si c'en est un, sinon le plus haut."""
        layer = self.current_layer()
        if is_dem_candidate(layer):
            return layer
        candidates = dem_candidates(self.project)
        return candidates[0] if candidates else None

    def show_profile(self, points: list):
        """Calcule le profil le long de ``points`` et l'affiche (remplace le précédent)."""
        dem = self.profile_dem()
        if dem is None:
            self.show_message(self.tr("Ajoutez d'abord un MNT (raster des altitudes) à la "
                                      "carte."), Qgis.MessageLevel.Warning)
            return None
        try:
            profile = elevation_profile(dem, points, self.canvas.mapSettings().destinationCrs(),
                                        self.project)
        except ReliefError as error:
            self.show_message(str(error), Qgis.MessageLevel.Warning)
            return None
        self.close_profile_dialog()
        dialog = ProfileDialog(profile, self)
        dialog.hovered_point.connect(self._show_profile_point)
        dialog.finished.connect(lambda _result: self._show_profile_point(None))
        self.profile_dialog = dialog
        dialog.show()
        return dialog

    def close_profile_dialog(self) -> None:
        dialog = getattr(self, "profile_dialog", None)
        if dialog is not None:
            dialog.close()
            self.profile_dialog = None

    def _show_profile_point(self, point) -> None:
        """Rond rouge sur la carte au point survolé du profil."""
        marker = getattr(self, "profile_marker", None)
        if point is None:
            if marker is not None:
                self.canvas.scene().removeItem(marker)
                self.profile_marker = None
            return
        if marker is None:
            marker = QgsVertexMarker(self.canvas)
            marker.setIconType(QgsVertexMarker.IconType.ICON_CIRCLE)
            marker.setIconSize(12)
            marker.setPenWidth(3)
            marker.setColor(QColor("#c0392b"))
            self.profile_marker = marker
        marker.setCenter(point)

    # ------------------------------------------------------------------
    # Accessibilité (module 22)
    # ------------------------------------------------------------------
    def open_accessibility_dialog(self, task: str = None) -> AccessibilityDialog:
        dialog = getattr(self, "accessibility_dialog", None)
        if dialog is None:
            dialog = AccessibilityDialog(self.project, self)
            dialog.layers_ready.connect(self._on_accessibility_layers)
            dialog.pick_requested.connect(self._pick_route_point)
            dialog.points_changed.connect(self._show_route_points)
            dialog.finished.connect(lambda _result: self._show_route_points(None, None))
            self.accessibility_dialog = dialog
        dialog.refresh_layers()
        if task:
            dialog.set_task(task)
        dialog.show()
        dialog.raise_()
        return dialog

    def close_accessibility_dialog(self) -> None:
        dialog = getattr(self, "accessibility_dialog", None)
        if dialog is not None:
            dialog.close()
            self._show_route_points(None, None)
            dialog.deleteLater()
            self.accessibility_dialog = None

    def _on_accessibility_layers(self, layers: list, message: str) -> None:
        """Résultats en mémoire (couches temporaires, à exporter pour les garder)."""
        for layer in layers:
            add_layer(self.project, layer)
        self.show_message(message, Qgis.MessageLevel.Success, duration=12)

    def _pick_route_point(self, role: str) -> None:
        tool = getattr(self, "tool_route_point", None)
        if role:
            if tool is None:
                tool = QgsMapToolEmitPoint(self.canvas)
                tool.canvasClicked.connect(self._on_route_point_clicked)
                tool.deactivated.connect(self._on_route_tool_left)
                self.tool_route_point = tool
            self.canvas.setMapTool(tool)
            self.show_message(self.tr("Cliquez le départ sur la carte.") if role == "start"
                              else self.tr("Cliquez l'arrivée sur la carte."),
                              Qgis.MessageLevel.Info)
        elif tool is not None and self.canvas.mapTool() is tool:
            self.canvas.setMapTool(self.tool_pan)

    def _on_route_point_clicked(self, point, _button=None) -> None:
        dialog = getattr(self, "accessibility_dialog", None)
        if dialog is not None:
            dialog.set_point(point, self.canvas.mapSettings().destinationCrs())

    def _on_route_tool_left(self) -> None:
        dialog = getattr(self, "accessibility_dialog", None)
        if dialog is not None and self.canvas.mapTool() is getattr(self, "tool_route_point",
                                                                   None):
            dialog.release_pick_buttons()

    def _show_route_points(self, start, end) -> None:
        """Rond vert au départ, rond rouge à l'arrivée."""
        for marker in getattr(self, "route_markers", []):
            self.canvas.scene().removeItem(marker)
        self.route_markers = []
        for point, color in ((start, "#2e7d4f"), (end, "#c0392b")):
            if point is None:
                continue
            marker = QgsVertexMarker(self.canvas)
            marker.setIconType(QgsVertexMarker.IconType.ICON_CIRCLE)
            marker.setIconSize(13)
            marker.setPenWidth(4)
            marker.setColor(QColor(color))
            marker.setCenter(point)
            self.route_markers.append(marker)

    # ------------------------------------------------------------------
    # OpenStreetMap hors ligne (module 23)
    # ------------------------------------------------------------------
    def open_osm_dialog(self) -> OsmDialog:
        dialog = getattr(self, "osm_dialog", None)
        if dialog is None:
            dialog = OsmDialog(self.project, self._map_extent, self)
            dialog.layers_ready.connect(self._on_osm_layers)
            self.osm_dialog = dialog
        dialog.refresh_layers()
        dialog.show()
        dialog.raise_()
        return dialog

    def close_osm_dialog(self) -> None:
        dialog = getattr(self, "osm_dialog", None)
        if dialog is not None:
            dialog.cancel()
            dialog.wait()
            dialog.close()
            dialog.deleteLater()
            self.osm_dialog = None

    def _map_extent(self) -> tuple:
        settings = self.canvas.mapSettings()
        return settings.visibleExtent(), settings.destinationCrs()

    def _on_osm_layers(self, layers: list, message: str) -> None:
        """Couches enregistrées dans un GeoPackage ; la carte se cale sur elles."""
        from qgis.core import QgsCoordinateTransform, QgsRectangle

        extent = QgsRectangle()
        target = self.canvas.mapSettings().destinationCrs()
        for layer in layers:
            add_layer(self.project, layer)
            layer_extent = QgsCoordinateTransform(layer.crs(), target, self.project) \
                .transformBoundingBox(layer.extent())
            if extent.isNull():
                extent = QgsRectangle(layer_extent)
            else:
                extent.combineExtentWith(layer_extent)
        if not extent.isNull():
            extent.scale(1.05)
            self.canvas.setExtent(extent)
            self.canvas.refresh()
        self.show_message(message, Qgis.MessageLevel.Success, duration=12)

    # ------------------------------------------------------------------
    # Hydrologie (module 21)
    # ------------------------------------------------------------------
    def open_hydrology_dialog(self, task: str = "streams") -> HydrologyDialog:
        """Cours d'eau ou bassins versants ; un seul dialogue, gardé tant qu'un calcul
        tourne."""
        dialog = getattr(self, "hydrology_dialog", None)
        if dialog is None:
            dialog = HydrologyDialog(self.project, self)
            dialog.layers_ready.connect(self._on_hydrology_layers)
            dialog.pick_requested.connect(self._pick_outlets)
            dialog.outlets_changed.connect(self._show_outlets)
            dialog.finished.connect(lambda _result: self._show_outlets([]))
            self.hydrology_dialog = dialog
        dialog.refresh_layers()
        dialog.set_task(task)
        dialog.show()
        dialog.raise_()
        return dialog

    def close_hydrology_dialog(self) -> None:
        dialog = getattr(self, "hydrology_dialog", None)
        if dialog is not None:
            dialog.wait()
            dialog.close()
            self._show_outlets([])
            dialog.deleteLater()
            self.hydrology_dialog = None

    def _on_hydrology_layers(self, layers: list, message: str) -> None:
        """Résultats enregistrés dans des fichiers : pas des couches temporaires."""
        for layer in layers:
            add_layer(self.project, layer)
        self.show_message(message, Qgis.MessageLevel.Success, duration=12)

    def _pick_outlets(self, active: bool) -> None:
        """Active (ou quitte) l'outil qui pose des exutoires d'un clic sur la carte."""
        tool = getattr(self, "tool_outlet", None)
        if active:
            if tool is None:
                tool = QgsMapToolEmitPoint(self.canvas)
                tool.canvasClicked.connect(self._on_outlet_clicked)
                tool.deactivated.connect(self._on_outlet_tool_left)
                self.tool_outlet = tool
            self.canvas.setMapTool(tool)
            self.show_message(self.tr("Cliquez sur la carte à l'endroit où l'eau sort du "
                                      "bassin (exutoire)."), Qgis.MessageLevel.Info)
        elif tool is not None and self.canvas.mapTool() is tool:
            self.canvas.setMapTool(self.tool_pan)

    def _on_outlet_tool_left(self) -> None:
        """Un autre outil a été choisi : le bouton du dialogue se relâche (sans renvoyer
        d'ordre à la carte)."""
        dialog = getattr(self, "hydrology_dialog", None)
        if dialog is not None:
            dialog.pick_button.blockSignals(True)
            dialog.pick_button.setChecked(False)
            dialog.pick_button.blockSignals(False)

    def _on_outlet_clicked(self, point, _button=None) -> None:
        dialog = getattr(self, "hydrology_dialog", None)
        if dialog is not None:
            dialog.add_outlet(point, self.canvas.mapSettings().destinationCrs())

    def _show_outlets(self, points: list) -> None:
        """Triangles bleus sur les exutoires cliqués."""
        for marker in getattr(self, "outlet_markers", []):
            self.canvas.scene().removeItem(marker)
        self.outlet_markers = []
        for point in points:
            marker = QgsVertexMarker(self.canvas)
            marker.setIconType(QgsVertexMarker.IconType.ICON_TRIANGLE)
            marker.setIconSize(14)
            marker.setPenWidth(3)
            marker.setColor(QColor("#1f6fb2"))
            marker.setCenter(point)
            self.outlet_markers.append(marker)

    # ------------------------------------------------------------------
    # Inondation
    # ------------------------------------------------------------------
    def open_flood_dialog(self) -> FloodDialog:
        if getattr(self, "flood_dialog", None) is None:
            self.flood_dialog = FloodDialog(self.project, self)
            self.flood_dialog.layer_ready.connect(self._on_flood_layer)
        self.flood_dialog.refresh_layers()
        self.flood_dialog.show()
        self.flood_dialog.raise_()
        return self.flood_dialog

    def close_flood_dialog(self) -> None:
        dialog = getattr(self, "flood_dialog", None)
        if dialog is not None:
            dialog.wait()
            dialog.close()
            dialog.deleteLater()
            self.flood_dialog = None

    def _on_flood_layer(self, layer, message: str) -> None:
        if isinstance(layer, QgsVectorLayer):
            # Copie en mémoire : à exporter pour la garder.
            layer.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
        add_layer(self.project, layer)
        self.show_message(message, Qgis.MessageLevel.Success, duration=10)

    # ------------------------------------------------------------------
    # Foncier
    # ------------------------------------------------------------------
    def _land_layer(self, prop: str):
        for layer in self.project.mapLayers().values():
            if layer.customProperty(prop, False):
                return layer
        return None

    def land_layers(self, create: bool = False) -> tuple:
        """Couches « Parcelles » et « Bornes » du projet (créées au besoin)."""
        parcels = self._land_layer(PARCELS_PROPERTY)
        markers = self._land_layer(MARKERS_PROPERTY)
        if create and parcels is None:
            parcels = new_parcels_layer()
            parcels.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
            add_layer(self.project, parcels)
        if create and markers is None:
            markers = new_markers_layer()
            markers.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
            add_layer(self.project, markers)
        return parcels, markers

    def _parcel_numbers(self) -> list:
        parcels, _markers = self.land_layers()
        if parcels is None:
            return []
        return [str(f["numero"]) for f in parcels.getFeatures()]

    def ask_parcel(self):
        """Ouvre le dialogue de saisie ; retourne le dialogue accepté, ou ``None``."""
        numbers = self._parcel_numbers()
        dialog = ParcelDialog(numbers, f"P-{len(numbers) + 1:03d}", self)
        return dialog if dialog.exec() else None

    def new_parcel(self, dialog=None) -> bool:
        """Ajoute une parcelle saisie par ses bornes, puis centre la carte dessus."""
        dialog = dialog or self.ask_parcel()
        if dialog is None:
            return False
        parcels, markers = self.land_layers(create=True)
        try:
            feature = add_parcel(parcels, markers, dialog.markers, dialog.number,
                                 dialog.owner, dialog.notes)
        except LandError as error:
            self.show_message(str(error), Qgis.MessageLevel.Critical)
            return False
        geometry = QgsGeometry(feature.geometry())
        canvas_crs = self.canvas.mapSettings().destinationCrs()
        geometry.transform(QgsCoordinateTransform(parcels.crs(), canvas_crs, self.project))
        extent = geometry.boundingBox()
        extent.grow(max(extent.width(), extent.height()) * 0.5 + 10)
        self.canvas.setExtent(extent)
        self.canvas.refresh()
        self.show_message(self.tr("Parcelle n° {0} ajoutée : {1}. Les couches « Parcelles » et "
                                  "« Bornes » sont temporaires : exportez-les pour les garder.")
                          .format(dialog.number, feature["surface"]),
                          Qgis.MessageLevel.Success, duration=10)
        return True

    def ask_parcel_number(self, numbers: list) -> str:
        number, accepted = QInputDialog.getItem(
            self, self.tr("Fiche parcellaire"), self.tr("Parcelle :"), numbers, 0, False)
        return number if accepted else ""

    def ask_sheet_path(self, suggested: str) -> str:
        path, _ = QFileDialog.getSaveFileName(
            self, self.tr("Enregistrer la fiche parcellaire"),
            os.path.join(self._last_directory(), suggested + ".pdf"),
            self.tr("Document PDF") + " (*.pdf)")
        return path

    def export_parcel_sheet(self, number: str = None) -> str:
        """Exporte la fiche d'une parcelle en PDF (et la garde dans le projet)."""
        parcels, markers = self.land_layers()
        numbers = self._parcel_numbers()
        if parcels is None or markers is None or not numbers:
            self.show_message(self.tr("Aucune parcelle : créez-en une avec « Nouvelle "
                                      "parcelle »."))
            return ""
        if number is None:
            selected = [f["numero"] for f in parcels.getSelectedFeatures()]
            ordered = selected + [n for n in numbers if n not in selected]
            number = self.ask_parcel_number(ordered)
            if not number:
                return ""
        try:
            layout = build_parcel_sheet(self.project, parcels, markers, number)
        except LandError as error:
            self.show_message(str(error), Qgis.MessageLevel.Critical)
            return ""
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in number)
        path = self.ask_sheet_path(self.tr("fiche_parcelle_{0}").format(safe))
        if not path:
            return ""
        try:
            written = export_pdf(layout, path)
        except LayoutExportError as error:
            self.show_message(str(error), Qgis.MessageLevel.Critical)
            return ""
        manager = self.project.layoutManager()
        previous = manager.layoutByName(layout.name())
        if previous is not None:
            manager.removeLayout(previous)
        manager.addLayout(layout)
        self.show_message(self.tr("Fiche parcellaire enregistrée : {0}").format(written),
                          Qgis.MessageLevel.Success, duration=10)
        return written

    def _parcel_numbers_to_print(self, parcels) -> list:
        """Les parcelles sélectionnées s'il y en a, sinon toutes (ordre naturel)."""
        rows = parcel_register(parcels)
        selected = {f["numero"] for f in parcels.getSelectedFeatures()}
        return [row[0] for row in rows if not selected or row[0] in selected]

    def ask_register_path(self) -> str:
        path, _ = QFileDialog.getSaveFileName(
            self, self.tr("Enregistrer le registre des parcelles"),
            os.path.join(self._last_directory(), self.tr("registre_parcelles") + ".xlsx"),
            self.tr("Classeur Excel (*.xlsx)") + ";;" + self.tr("Tableau CSV (*.csv)"))
        return path

    def export_parcel_register(self, path: str = None) -> str:
        """Écrit le registre des parcelles (CSV ou XLSX). Retourne le chemin écrit."""
        parcels, markers = self.land_layers()
        if parcels is None or parcels.featureCount() == 0:
            self.show_message(self.tr("Aucune parcelle : créez-en une avec « Nouvelle "
                                      "parcelle »."))
            return ""
        path = path or self.ask_register_path()
        if not path:
            return ""
        try:
            written = export_register(parcel_register(parcels, markers), path)
        except LandError as error:
            self.show_message(str(error), Qgis.MessageLevel.Critical)
            return ""
        self._remember_directory(written)
        self.show_message(self.tr("Registre enregistré ({0} parcelle(s)) : {1}").format(
            parcels.featureCount(), written), Qgis.MessageLevel.Success, duration=10)
        return written

    def export_all_parcel_sheets(self, path: str = None) -> str:
        """Fiches de toutes les parcelles (ou des sélectionnées) dans un seul PDF."""
        parcels, markers = self.land_layers()
        if parcels is None or markers is None or parcels.featureCount() == 0:
            self.show_message(self.tr("Aucune parcelle : créez-en une avec « Nouvelle "
                                      "parcelle »."))
            return ""
        numbers = self._parcel_numbers_to_print(parcels)
        path = path or self.ask_sheet_path(self.tr("fiches_parcelles"))
        if not path:
            return ""
        try:
            with busy():
                written = export_parcel_sheets(self.project, parcels, markers, numbers, path)
        except (LandError, LayoutExportError) as error:
            self.show_message(str(error), Qgis.MessageLevel.Critical)
            return ""
        self._remember_directory(written)
        self.show_message(self.tr("{0} fiche(s) enregistrée(s) : {1}").format(
            len(numbers), written), Qgis.MessageLevel.Success, duration=10)
        return written

    # ------------------------------------------------------------------
    # Qualité des données
    # ------------------------------------------------------------------
    def open_quality_dialog(self) -> QualityDialog:
        dialog = QualityDialog(self.project, self)
        dialog.refresh_layers(self.current_vector_layer())
        dialog.show_issue.connect(self.go_to_point)
        dialog.layer_ready.connect(self._on_quality_layer)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.quality_dialog = dialog
        dialog.show()
        return dialog

    def _on_quality_layer(self, layer, message: str) -> None:
        # Résultat temporaire : à exporter pour le garder.
        layer.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
        add_layer(self.project, layer)
        self.show_message(self.tr("« {0} » ajoutée. {1}").format(layer.name(), message),
                          Qgis.MessageLevel.Success, duration=10)

    # ------------------------------------------------------------------
    # Paquet du projet
    # ------------------------------------------------------------------
    def open_package_dialog(self) -> PackageDialog:
        dialog = PackageDialog(self.project, self.canvas, self)
        dialog.created.connect(lambda report: self.show_message(
            report.lines()[0], Qgis.MessageLevel.Success, duration=10))
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.package_dialog = dialog
        dialog.show()
        return dialog

    def check_overlaps(self, layer=None) -> list:
        """Cherche les chevauchements ; ajoute une couche des zones en conflit."""
        if layer is None:
            current = self.current_vector_layer()
            if current is not None and current.geometryType() == Qgis.GeometryType.Polygon:
                layer = current
            else:
                layer = self.land_layers()[0]
        if layer is None:
            self.show_message(self.tr("Choisissez une couche de parcelles (polygones) dans "
                                      "le panneau Contenu."), Qgis.MessageLevel.Warning)
            return []
        label = "numero" if layer.fields().indexOf("numero") >= 0 else ""
        try:
            overlaps = find_overlaps(layer, label)
        except LandError as error:
            self.show_message(str(error), Qgis.MessageLevel.Warning)
            return []
        if not overlaps:
            self.show_message(self.tr("Aucun chevauchement dans « {0} ».").format(layer.name()),
                              Qgis.MessageLevel.Success)
            return []
        result = overlaps_layer(overlaps, layer.crs().authid(),
                                self.tr("Chevauchements — {0}").format(layer.name()))
        style_overlaps(result)
        result.setCustomProperty(TEMPORARY_RESULT_PROPERTY, True)
        add_layer(self.project, result)
        first = "; ".join(self.tr("{0} / {1} : {2} m²").format(
            o.first, o.second, format_number(o.area, 2)) for o in overlaps[:3])
        more = self.tr(" …") if len(overlaps) > 3 else ""
        self.show_message(self.tr("{0} chevauchement(s) dans « {1} » : {2}{3}").format(
            len(overlaps), layer.name(), first, more), Qgis.MessageLevel.Warning, duration=15)
        return overlaps

    def add_basemap(self) -> None:
        dialog = BasemapDialog(self.project.crs().authid(), self)
        if dialog.exec() and dialog.loaded is not None:
            self.add_loaded_layers([dialog.loaded], basemap=True)

    # ------------------------------------------------------------------
    # Glisser-déposer
    # ------------------------------------------------------------------
    @staticmethod
    def dropped_paths(mime_data) -> list:
        """Chemins des fichiers pris en charge contenus dans un glisser-déposer."""
        if not mime_data.hasUrls():
            return []
        paths = [url.toLocalFile() for url in mime_data.urls() if url.isLocalFile()]
        return [path for path in paths if is_supported_file(path)]

    @staticmethod
    def dropped_project(mime_data) -> str:
        """Premier projet (.qgz, .qgs) d'un glisser-déposer, ou chaîne vide."""
        if not mime_data.hasUrls():
            return ""
        for url in mime_data.urls():
            if url.isLocalFile() and is_project_file(url.toLocalFile()):
                return url.toLocalFile()
        return ""

    def dragEnterEvent(self, event) -> None:
        mime_data = event.mimeData()
        if self.dropped_project(mime_data) or self.dropped_paths(mime_data):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        project_file = self.dropped_project(event.mimeData())
        if project_file:
            event.acceptProposedAction()
            # Après le dépôt : une question peut s'afficher, le glisser doit être terminé.
            QTimer.singleShot(0, lambda: self.open_project(project_file))
            return
        paths = self.dropped_paths(event.mimeData())
        if paths:
            event.acceptProposedAction()
            self.add_files(paths)

    # ------------------------------------------------------------------
    # Commandes de navigation
    # ------------------------------------------------------------------
    def new_project(self) -> bool:
        """Vide le projet et revient à la vue d'ensemble du Bénin.

        Retourne ``False`` si l'utilisateur annule (modifications en cours).
        """
        if not self.confirm_project_close():
            return False
        self._clear_views()
        new_project(self.project)
        self.zoom_to_benin()
        self._reset_extent_history()
        self._update_title()
        self.update_layer_actions()
        return True

    def _clear_views(self) -> None:
        """Ferme ce qui dépend des couches du projet courant."""
        self.tool_identify.clear_highlights()
        self.identify_panel.show_results([])
        self.close_layout_dialog()
        self.close_flood_dialog()
        self.assistant_panel.clear_plan()
        self.clear_position_marker()
        self.close_profile_dialog()

    def zoom_to_benin(self) -> None:
        self.canvas.setExtent(benin_extent(self.canvas.mapSettings().destinationCrs()))
        self.canvas.refresh()

    def _reset_extent_history(self) -> None:
        """Démarre l'historique « Précédente / Suivante » à l'étendue courante.

        Le canevas de QGIS n'enregistre l'historique qu'après cet appel
        (QGIS le fait à chaque ouverture de projet).
        """
        self.canvas.clearExtentHistory()

    def zoom_to_layers(self, layers: list) -> None:
        """Zoome sur l'emprise réunie de plusieurs couches (fonds de carte exclus)."""
        crs = self.canvas.mapSettings().destinationCrs()
        extent = None
        for layer in layers:
            if is_basemap(layer):
                continue
            layer_extent = layer_extent_in_crs(layer, crs, self.project)
            if layer_extent is None:
                continue
            if extent is None:
                extent = layer_extent
            else:
                extent.combineExtentWith(layer_extent)
        if extent is None:
            return
        extent.scale(1.05)  # petite marge autour des données
        self.canvas.setExtent(extent)
        self.canvas.refresh()

    def zoom_to_layer(self, layer: QgsMapLayer) -> None:
        self.zoom_to_layers([layer])

    def zoom_full(self) -> None:
        data_layers = [layer for layer in self.project.mapLayers().values()
                       if not is_basemap(layer)]
        if data_layers:
            self.zoom_to_layers(data_layers)
        else:
            self.zoom_to_benin()

    def activate_identify(self) -> None:
        self.canvas.setMapTool(self.tool_identify)
        self.identify_panel.show()
        self.identify_panel.raise_()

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

    def _update_attribution(self, *args) -> None:
        """Affiche le crédit des fonds de carte visibles."""
        root = self.project.layerTreeRoot()
        credits = []
        for layer in self.project.mapLayers().values():
            # Le crédit est enregistré en français ; tr() le traduit s'il est connu.
            credit = tr(layer.customProperty(ATTRIBUTION_PROPERTY, ""))
            node = root.findLayer(layer.id())
            if credit and node is not None and node.isVisible() and credit not in credits:
                credits.append(credit)
        self.attribution_label.setText(" | ".join(credits))

    def _mark_project_dirty(self, *args) -> None:
        # Pendant une ouverture ou un vidage, QGIS remet lui-même l'état à « non modifié ».
        self.project.setDirty(True)

    def _update_title(self, *args) -> None:
        name = self.project.baseName() or self.tr("Sans titre")
        dirty = "*" if self.project.isDirty() else ""
        self.setWindowTitle(f"{name}{dirty} — {DISPLAY_NAME}")
