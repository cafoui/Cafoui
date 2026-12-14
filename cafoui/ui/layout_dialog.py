"""Fenêtre « Mise en page » : formulaire guidé à gauche, aperçu de la page à droite.

L'aperçu est une vraie vue de mise en page de QGIS (``QgsLayoutView``) :
ce qu'on voit est exactement ce qui sera exporté. Chaque modification du
formulaire reconstruit la page après un court délai (250 ms), pour ne pas
la redessiner à chaque lettre tapée.

La fenêtre n'est pas modale : on peut continuer à déplacer la carte
principale ; avec l'emprise « Vue actuelle de la carte », l'aperçu suit.
"""

import os
import re

from qgis.core import Qgis, QgsSettings, QgsVectorLayer
from qgis.gui import QgsLayoutView, QgsLayoutViewToolPan, QgsScaleWidget
from qgis.PyQt.QtCore import Qt, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from cafoui.core.formatting import format_number
from cafoui.core.layers import is_basemap, layer_extent_in_crs
from cafoui.layout.composer import (
    DPI_CHOICES,
    LayoutExportError,
    LayoutSettings,
    atlas_feature_count,
    build_layout,
    is_atlas,
    export_pdf,
    export_png,
    image_size_px,
    layout_warnings,
    save_layout,
    saved_layout_names,
    unique_layout_name,
)
from cafoui.ui.icons import icon

EXPORT_DIRECTORY_KEY = "cafoui/last_layout_export_dir"
PREVIEW_DELAY_MS = 250

# Valeurs de la liste « Emprise ».
EXTENT_CANVAS = "canvas"
EXTENT_ALL = "all"
EXTENT_SAVED = "saved"
EXTENT_LAYER_PREFIX = "layer:"


class LayoutDialog(QDialog):
    """Fenêtre de mise en page guidée."""

    # (texte, niveau Qgis.MessageLevel) à afficher dans la barre de messages.
    message = pyqtSignal(str, object)

    def __init__(self, project, canvas, settings: LayoutSettings = None, parent=None):
        super().__init__(parent)
        self.project = project
        self.canvas = canvas
        self.layout = None
        self._saved_extent = None
        self._saved_crs = ""
        self._loaded_name = settings.name if settings is not None else ""
        self.setWindowTitle(self.tr("Mise en page"))
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.resize(1150, 720)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(PREVIEW_DELAY_MS)
        self._timer.timeout.connect(self.refresh_preview)

        self._build_ui()
        self.set_settings(settings or LayoutSettings(name=unique_layout_name(project)))
        self._connect_changes()
        self.refresh_preview()

    # ------------------------------------------------------------------
    # Construction de l'interface
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        form_widget = QWidget(self)
        form_layout = QVBoxLayout(form_widget)

        # Page
        box = QGroupBox(self.tr("Page"), form_widget)
        layout = QFormLayout(box)
        self.name_edit = QLineEdit(box)
        layout.addRow(self.tr("Nom"), self.name_edit)
        self.paper_combo = QComboBox(box)
        self.paper_combo.addItem("A4", "A4")
        self.paper_combo.addItem("A3", "A3")
        layout.addRow(self.tr("Format"), self.paper_combo)
        self.orientation_combo = QComboBox(box)
        self.orientation_combo.addItem(self.tr("Paysage"), "landscape")
        self.orientation_combo.addItem(self.tr("Portrait"), "portrait")
        layout.addRow(self.tr("Orientation"), self.orientation_combo)
        form_layout.addWidget(box)

        # Textes
        box = QGroupBox(self.tr("Titre"), form_widget)
        layout = QFormLayout(box)
        self.title_edit = QLineEdit(box)
        self.title_edit.setPlaceholderText(self.tr("ex. Parcelles de la commune d'Abomey"))
        layout.addRow(self.tr("Titre"), self.title_edit)
        self.subtitle_edit = QLineEdit(box)
        layout.addRow(self.tr("Sous-titre"), self.subtitle_edit)
        form_layout.addWidget(box)

        # Carte
        box = QGroupBox(self.tr("Carte"), form_widget)
        layout = QFormLayout(box)
        self.extent_combo = QComboBox(box)
        layout.addRow(self.tr("Emprise"), self.extent_combo)
        self.fixed_scale_check = QCheckBox(self.tr("Échelle fixe"), box)
        self.scale_widget = QgsScaleWidget(box)
        self.scale_widget.setShowCurrentScaleButton(False)
        self.scale_widget.setScale(25_000)
        self.scale_widget.setEnabled(False)
        layout.addRow(self.fixed_scale_check, self.scale_widget)
        form_layout.addWidget(box)

        # Atlas : la même page pour chaque entité d'une couche
        self.atlas_box = QGroupBox(self.tr("Atlas : une page par entité"), form_widget)
        self.atlas_box.setCheckable(True)
        self.atlas_box.setChecked(False)
        layout = QFormLayout(self.atlas_box)
        self.atlas_layer_combo = QComboBox(self.atlas_box)
        layout.addRow(self.tr("Couche"), self.atlas_layer_combo)
        self.atlas_field_combo = QComboBox(self.atlas_box)
        self.atlas_field_combo.setToolTip(self.tr(
            "Nom de chaque page (sous-titre) et ordre des pages"))
        layout.addRow(self.tr("Nom des pages"), self.atlas_field_combo)
        self.atlas_selected_check = QCheckBox(
            self.tr("Seulement les entités sélectionnées"), self.atlas_box)
        layout.addRow(self.atlas_selected_check)
        self.atlas_label = QLabel(self.atlas_box)
        self.atlas_label.setStyleSheet("color: #505050;")
        layout.addRow(self.atlas_label)
        form_layout.addWidget(self.atlas_box)

        # Éléments
        box = QGroupBox(self.tr("Éléments"), form_widget)
        layout = QVBoxLayout(box)
        self.legend_check = QCheckBox(self.tr("Légende"), box)
        self.scale_bar_check = QCheckBox(self.tr("Barre d'échelle"), box)
        self.north_arrow_check = QCheckBox(self.tr("Flèche du nord"), box)
        self.info_check = QCheckBox(self.tr("Cartouche (auteur, source, SCR, date)"), box)
        self.grid_check = QCheckBox(self.tr("Carroyage (lignes et coordonnées)"), box)
        for check in (self.legend_check, self.scale_bar_check, self.north_arrow_check,
                      self.info_check, self.grid_check):
            layout.addWidget(check)
        form_layout.addWidget(box)

        # Cartouche
        self.info_box = QGroupBox(self.tr("Cartouche"), form_widget)
        layout = QFormLayout(self.info_box)
        self.author_edit = QLineEdit(self.info_box)
        layout.addRow(self.tr("Auteur"), self.author_edit)
        self.source_edit = QLineEdit(self.info_box)
        self.source_edit.setPlaceholderText(self.tr("ex. IGN Bénin, enquête de terrain 2026"))
        layout.addRow(self.tr("Source"), self.source_edit)
        self.date_check = QCheckBox(self.tr("Afficher la date du jour"), self.info_box)
        layout.addRow(self.date_check)
        form_layout.addWidget(self.info_box)

        # Export
        box = QGroupBox(self.tr("Export"), form_widget)
        layout = QFormLayout(box)
        self.dpi_combo = QComboBox(box)
        for dpi in DPI_CHOICES:
            self.dpi_combo.addItem(self.tr("{0} ppp").format(dpi), dpi)
        self.dpi_combo.setCurrentIndex(self.dpi_combo.findData(300))
        self.dpi_combo.setToolTip(self.tr(
            "Résolution de l'image PNG (points par pouce) : 150 pour l'écran, "
            "300 pour l'impression, 600 pour une impression très fine."))
        layout.addRow(self.tr("Résolution"), self.dpi_combo)
        self.size_label = QLabel(box)
        self.size_label.setStyleSheet("color: #505050;")
        layout.addRow(self.size_label)
        form_layout.addWidget(box)

        self.warning_label = QLabel(form_widget)
        self.warning_label.setWordWrap(True)
        self.warning_label.setStyleSheet("color: #8a5300;")
        form_layout.addWidget(self.warning_label)
        form_layout.addStretch(1)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(form_widget)
        scroll.setMinimumWidth(400)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        # Aperçu
        self.view = QgsLayoutView(self)
        self._pan_tool = QgsLayoutViewToolPan(self.view)
        self.view.setTool(self._pan_tool)  # on peut déplacer l'aperçu, pas les éléments

        splitter = QSplitter(self)
        splitter.addWidget(scroll)
        splitter.addWidget(self.view)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([410, 740])

        # Boutons
        self.save_button = QPushButton(icon("file_save"),
                                       self.tr("Enregistrer dans le projet"), self)
        self.save_button.clicked.connect(self.save_to_project)
        self.pdf_button = QPushButton(icon("export_pdf"),
                                      self.tr("Exporter en PDF…"), self)
        self.pdf_button.clicked.connect(self.export_pdf_interactive)
        self.png_button = QPushButton(icon("export_png"),
                                      self.tr("Exporter en PNG…"), self)
        self.png_button.clicked.connect(self.export_png_interactive)
        close_button = QPushButton(self.tr("Fermer"), self)
        close_button.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addWidget(self.save_button)
        buttons.addStretch(1)
        buttons.addWidget(self.pdf_button)
        buttons.addWidget(self.png_button)
        buttons.addWidget(close_button)

        main = QVBoxLayout(self)
        main.addWidget(splitter, 1)
        main.addLayout(buttons)

    def _fill_extent_combo(self, settings: LayoutSettings) -> None:
        combo = self.extent_combo
        combo.blockSignals(True)
        combo.clear()
        if settings.extent:
            combo.addItem(self.tr("Emprise enregistrée"), EXTENT_SAVED)
        combo.addItem(self.tr("Vue actuelle de la carte"), EXTENT_CANVAS)
        combo.addItem(self.tr("Toutes les couches"), EXTENT_ALL)
        for node in self.project.layerTreeRoot().findLayers():
            layer = node.layer()
            if layer is not None and not is_basemap(layer):
                combo.addItem(self.tr("Couche : {0}").format(layer.name()),
                              EXTENT_LAYER_PREFIX + layer.id())
        combo.setCurrentIndex(0)
        combo.blockSignals(False)

    def _connect_changes(self) -> None:
        schedule = self.schedule_preview
        for edit in (self.name_edit, self.title_edit, self.subtitle_edit, self.author_edit,
                     self.source_edit):
            edit.textChanged.connect(schedule)
        for combo in (self.paper_combo, self.orientation_combo, self.extent_combo,
                      self.atlas_field_combo):
            combo.currentIndexChanged.connect(schedule)
        self.atlas_layer_combo.currentIndexChanged.connect(self._fill_atlas_fields)
        self.atlas_box.toggled.connect(schedule)
        self.atlas_selected_check.toggled.connect(schedule)
        for check in (self.legend_check, self.scale_bar_check, self.north_arrow_check,
                      self.info_check, self.date_check, self.fixed_scale_check,
                      self.grid_check):
            check.toggled.connect(schedule)
        self.fixed_scale_check.toggled.connect(self.scale_widget.setEnabled)
        self.info_check.toggled.connect(self.info_box.setEnabled)
        self.scale_widget.scaleChanged.connect(schedule)
        self.dpi_combo.currentIndexChanged.connect(self._update_labels)
        # La carte principale bouge : l'aperçu suit si l'emprise est « Vue actuelle ».
        self.canvas.extentsChanged.connect(self._on_canvas_extent_changed)
        root = self.project.layerTreeRoot()
        root.visibilityChanged.connect(schedule)
        root.addedChildren.connect(schedule)
        root.removedChildren.connect(schedule)

    # ------------------------------------------------------------------
    # Réglages ⇄ formulaire
    # ------------------------------------------------------------------
    def set_settings(self, settings: LayoutSettings) -> None:
        self._saved_extent = settings.extent
        self._saved_crs = settings.crs_authid
        self.name_edit.setText(settings.name)
        self.title_edit.setText(settings.title)
        self.subtitle_edit.setText(settings.subtitle)
        self.paper_combo.setCurrentIndex(max(self.paper_combo.findData(settings.paper), 0))
        self.orientation_combo.setCurrentIndex(
            max(self.orientation_combo.findData(settings.orientation), 0))
        self._fill_extent_combo(settings)
        self.fixed_scale_check.setChecked(bool(settings.scale))
        self.scale_widget.setEnabled(bool(settings.scale))
        if settings.scale:
            self.scale_widget.setScale(settings.scale)
        self.legend_check.setChecked(settings.show_legend)
        self.scale_bar_check.setChecked(settings.show_scale_bar)
        self.north_arrow_check.setChecked(settings.show_north_arrow)
        self.info_check.setChecked(settings.show_info)
        self.info_box.setEnabled(settings.show_info)
        self.author_edit.setText(settings.author)
        self.source_edit.setText(settings.source)
        self.date_check.setChecked(settings.show_date)
        self.grid_check.setChecked(settings.show_grid)
        self._fill_atlas_layers(settings.atlas_layer)
        self.atlas_box.setChecked(bool(settings.atlas_layer)
                                  and self.atlas_layer_combo.currentData() == settings.atlas_layer)
        index = self.atlas_field_combo.findText(settings.atlas_field)
        if index >= 0:
            self.atlas_field_combo.setCurrentIndex(index)
        self.atlas_selected_check.setChecked(settings.atlas_only_selected)

    def _fill_atlas_layers(self, current: str = "") -> None:
        combo = self.atlas_layer_combo
        combo.blockSignals(True)
        combo.clear()
        for node in self.project.layerTreeRoot().findLayers():
            layer = node.layer()
            if isinstance(layer, QgsVectorLayer) and layer.isValid() and layer.isSpatial():
                combo.addItem(layer.name(), layer.id())
        # Par défaut : la première couche de polygones (communes, parcelles…).
        index = combo.findData(current) if current else -1
        if index < 0:
            index = next((i for i in range(combo.count())
                          if self.project.mapLayer(combo.itemData(i)).geometryType()
                          == Qgis.GeometryType.Polygon), 0)
        combo.setCurrentIndex(max(index, 0))
        combo.blockSignals(False)
        self._fill_atlas_fields()

    def _fill_atlas_fields(self, *args) -> None:
        combo = self.atlas_field_combo
        combo.blockSignals(True)
        combo.clear()
        layer = self.project.mapLayer(self.atlas_layer_combo.currentData() or "")
        if layer is not None:
            names = layer.fields().names()
            combo.addItems(names)
            for candidate in ("nom", "numero", "name", "commune"):
                if candidate in names:
                    combo.setCurrentIndex(names.index(candidate))
                    break
        combo.blockSignals(False)
        self.schedule_preview()
    def _canvas_crs(self):
        return self.canvas.mapSettings().destinationCrs()

    def _extent(self) -> tuple:
        """(emprise, SCR) correspondant au choix de la liste « Emprise »."""
        mode = self.extent_combo.currentData() or EXTENT_CANVAS
        crs = self._canvas_crs()
        if mode == EXTENT_SAVED:
            return self._saved_extent, self._saved_crs or crs.authid()
        if mode == EXTENT_ALL:
            return None, crs.authid()
        if mode.startswith(EXTENT_LAYER_PREFIX):
            layer = self.project.mapLayer(mode[len(EXTENT_LAYER_PREFIX):])
            extent = layer_extent_in_crs(layer, crs, self.project) if layer else None
            if extent is None:
                return None, crs.authid()
            extent.scale(1.05)
            return _rect_tuple(extent), crs.authid()
        return _rect_tuple(self.canvas.extent()), crs.authid()

    def settings(self) -> LayoutSettings:
        """Réglages décrits par le formulaire."""
        extent, crs_authid = self._extent()
        return LayoutSettings(
            name=self.name_edit.text().strip(),
            title=self.title_edit.text().strip(),
            subtitle=self.subtitle_edit.text().strip(),
            paper=self.paper_combo.currentData(),
            orientation=self.orientation_combo.currentData(),
            extent=extent,
            crs_authid=crs_authid,
            scale=self.scale_widget.scale() if self.fixed_scale_check.isChecked() else 0.0,
            show_legend=self.legend_check.isChecked(),
            show_scale_bar=self.scale_bar_check.isChecked(),
            show_north_arrow=self.north_arrow_check.isChecked(),
            show_info=self.info_check.isChecked(),
            author=self.author_edit.text().strip(),
            source=self.source_edit.text().strip(),
            show_date=self.date_check.isChecked(),
            show_grid=self.grid_check.isChecked(),
            atlas_layer=(self.atlas_layer_combo.currentData() or ""
                         if self.atlas_box.isChecked() else ""),
            atlas_field=self.atlas_field_combo.currentText() if self.atlas_box.isChecked() else "",
            atlas_only_selected=(self.atlas_box.isChecked()
                                 and self.atlas_selected_check.isChecked()),
        )

    def dpi(self) -> int:
        return self.dpi_combo.currentData()

    # ------------------------------------------------------------------
    # Aperçu
    # ------------------------------------------------------------------
    def schedule_preview(self, *args) -> None:
        self._timer.start()

    def _on_canvas_extent_changed(self) -> None:
        if self.extent_combo.currentData() == EXTENT_CANVAS:
            self.schedule_preview()

    def refresh_preview(self) -> None:
        """Reconstruit la page et l'affiche dans l'aperçu."""
        self._timer.stop()
        layout = build_layout(self.project, self.settings())
        # La vue passe à la nouvelle page avant que l'ancienne soit libérée.
        self.view.setCurrentLayout(layout)
        self.layout = layout
        self.view.zoomFull()
        self._update_labels()

    def _ensure_current(self) -> None:
        """Applique une modification encore en attente avant d'exporter."""
        if self._timer.isActive() or self.layout is None:
            self.refresh_preview()

    def _update_labels(self, *args) -> None:
        settings = self.settings()
        width, height = image_size_px(settings, self.dpi())
        self.size_label.setText(self.tr("Image PNG : {0} × {1} pixels").format(
            format_number(width), format_number(height)))
        pages = atlas_feature_count(self.project, settings)
        self.atlas_label.setText(self.tr("{0} page(s)").format(pages) if settings.atlas_layer
                                 else "")
        # Avec l'atlas, la carte suit chaque entité : emprise et échelle n'ont plus cours.
        for widget in (self.extent_combo, self.fixed_scale_check):
            widget.setEnabled(not settings.atlas_layer)
        self.scale_widget.setEnabled(not settings.atlas_layer
                                     and self.fixed_scale_check.isChecked())
        warnings = layout_warnings(self.project, settings, self.dpi())
        self.warning_label.setText("\n".join("⚠ " + text for text in warnings))
        self.warning_label.setVisible(bool(warnings))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self.view.zoomFull)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.view.zoomFull()

    # ------------------------------------------------------------------
    # Enregistrement dans le projet
    # ------------------------------------------------------------------
    def ask_overwrite(self, name: str) -> bool:
        answer = QMessageBox.question(
            self, self.tr("Mise en page existante"),
            self.tr("Une mise en page « {0} » existe déjà dans le projet. "
                    "La remplacer ?").format(name),
        )
        return answer == QMessageBox.StandardButton.Yes

    def save_to_project(self) -> bool:
        settings = self.settings()
        if not settings.name:
            self.show_error(self.tr("Donnez un nom à la mise en page."))
            return False
        if (settings.name in saved_layout_names(self.project)
                and settings.name != self._loaded_name
                and not self.ask_overwrite(settings.name)):
            return False
        save_layout(self.project, settings)
        self._loaded_name = settings.name
        self.message.emit(
            self.tr("Mise en page « {0} » enregistrée dans le projet.").format(settings.name),
            Qgis.MessageLevel.Success)
        return True

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------
    def show_error(self, text: str) -> None:
        QMessageBox.warning(self, self.tr("Mise en page"), text)

    def default_file_name(self) -> str:
        """Nom de fichier proposé : le titre (ou le nom), sans caractères interdits."""
        settings = self.settings()
        base = settings.title or settings.name or self.tr("carte")
        return re.sub(r'[\\/:*?"<>|]+', "_", base).strip() or self.tr("carte")

    def ask_save_path(self, kind: str) -> str:
        """Demande où enregistrer (``kind`` : « pdf » ou « png »). Chaîne vide : annulé."""
        directory = QgsSettings().value(EXPORT_DIRECTORY_KEY, os.path.expanduser("~"))
        suggested = os.path.join(directory, f"{self.default_file_name()}.{kind}")
        if kind == "pdf":
            file_filter = self.tr("Document PDF (*.pdf)")
        else:
            file_filter = self.tr("Image PNG (*.png)")
        path, _ = QFileDialog.getSaveFileName(
            self, self.tr("Exporter la mise en page"), suggested, file_filter)
        return path

    def _export(self, kind: str) -> str:
        self._ensure_current()
        path = self.ask_save_path(kind)
        if not path:
            return ""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            if kind == "pdf":
                written = export_pdf(self.layout, path)
            else:
                written = export_png(self.layout, path, self.dpi())
        except LayoutExportError as error:
            QApplication.restoreOverrideCursor()
            self.show_error(str(error))
            return ""
        QApplication.restoreOverrideCursor()
        QgsSettings().setValue(EXPORT_DIRECTORY_KEY, os.path.dirname(written))
        if is_atlas(self.layout):
            pages = self.layout.atlas().count()
            text = (self.tr("Atlas exporté : {0} pages dans {1}") if kind == "pdf" else
                    self.tr("Atlas exporté : {0} images, de {1}"))
            self.message.emit(text.format(pages, written), Qgis.MessageLevel.Success)
            return written
        self.message.emit(self.tr("Carte exportée : {0}").format(written),
                          Qgis.MessageLevel.Success)
        return written

    def export_pdf_interactive(self, *args) -> str:
        """Exporte en PDF après avoir demandé le fichier. Retourne le chemin écrit, ou ``""``."""
        return self._export("pdf")

    def export_png_interactive(self, *args) -> str:
        """Exporte en PNG après avoir demandé le fichier. Retourne le chemin écrit, ou ``""``."""
        return self._export("png")

    def closeEvent(self, event) -> None:
        self._timer.stop()
        try:
            self.canvas.extentsChanged.disconnect(self._on_canvas_extent_changed)
        except TypeError:
            pass
        super().closeEvent(event)


def _rect_tuple(rect) -> tuple:
    return (rect.xMinimum(), rect.yMinimum(), rect.xMaximum(), rect.yMaximum())
