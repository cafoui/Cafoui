"""Dialogue « Symbologie » : apparence et étiquettes d'une couche.

Pour une couche vecteur : symbole unique, catégories ou classes, opacité,
puis les étiquettes. Pour un raster : dégradé de couleurs entre deux valeurs.
« Appliquer » montre le résultat sur la carte sans fermer ; « Annuler »
remet la couche comme elle était à l'ouverture du dialogue.
"""

from qgis.core import Qgis, QgsRasterLayer, QgsVectorLayer
from qgis.gui import QgsColorButton
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPixmap
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from cafoui.core.i18n import tr
from cafoui.core.symbology import (
    CLASS_METHODS,
    COLOR_RAMPS,
    MAX_CLASSES,
    MIN_CLASSES,
    StyleError,
    SymbolStyle,
    apply_categories,
    apply_classes,
    apply_labels,
    apply_raster_ramp,
    apply_single,
    current_style,
    label_settings,
    legend_items,
    load_style,
    raster_range,
    save_style,
    set_item,
    style_kind,
)

# Pages du choix « Représentation ».
KINDS = ("single", "categories", "classes")


def _swatch(color: str) -> QIcon:
    pixmap = QPixmap(16, 16)
    pixmap.fill(QColor(color))
    return QIcon(pixmap)


def _ramp_swatch(colors) -> QIcon:
    """Petit aperçu d'un dégradé (pour la liste des dégradés)."""
    pixmap = QPixmap(48, 14)
    painter = QPainter(pixmap)
    gradient = QLinearGradient(0, 0, 48, 0)
    for position, color in enumerate(colors):
        gradient.setColorAt(position / (len(colors) - 1), QColor(color))
    painter.fillRect(pixmap.rect(), gradient)
    painter.setPen(QColor("#808080"))
    painter.drawRect(0, 0, 47, 13)
    painter.end()
    return QIcon(pixmap)


def _color_button(color: str, parent) -> QgsColorButton:
    button = QgsColorButton(parent)
    button.setColor(QColor(color))
    button.setShowNoColor(False)
    button.setMinimumWidth(80)
    return button


class StyleDialog(QDialog):
    """Symbologie d'une couche vecteur ou raster."""

    def __init__(self, layer, parent=None):
        super().__init__(parent)
        self.layer = layer
        self.setWindowTitle(self.tr("Symbologie — {0}").format(layer.name()))
        self.setMinimumWidth(460)
        self._saved = self._snapshot()
        layout = QVBoxLayout(self)
        if isinstance(layer, QgsRasterLayer):
            layout.addWidget(self._raster_page())
        else:
            layout.addWidget(self._vector_page())
            layout.addWidget(self._labels_group())
        files = QHBoxLayout()
        self.save_style_button = QPushButton(self.tr("Enregistrer le style…"), self)
        self.save_style_button.setToolTip(self.tr("Écrire ce style dans un fichier .qml, "
                                                  "pour le réutiliser sur une autre couche"))
        self.save_style_button.clicked.connect(self.save_style_file)
        self.load_style_button = QPushButton(self.tr("Charger un style…"), self)
        self.load_style_button.setToolTip(self.tr("Appliquer le style d'un fichier .qml"))
        self.load_style_button.clicked.connect(self.load_style_file)
        files.addWidget(self.save_style_button)
        files.addWidget(self.load_style_button)
        files.addStretch(1)
        layout.addLayout(files)
        self.error_label = QLabel(self)
        self.error_label.setStyleSheet("color: #b00020;")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Cancel, self)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("OK"))
        self.buttons.button(QDialogButtonBox.StandardButton.Apply).setText(self.tr("Appliquer"))
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Annuler"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.apply)
        layout.addWidget(self.buttons)

    # ------------------------------------------------------------------
    # Couche vecteur
    # ------------------------------------------------------------------
    def _vector_page(self) -> QWidget:
        layer = self.layer
        style = current_style(layer)
        box = QGroupBox(self.tr("Apparence"), self)
        form = QFormLayout(box)

        self.kind_combo = QComboBox(box)
        for key, label in zip(KINDS, (self.tr("Symbole unique"),
                                      self.tr("Catégories (une couleur par valeur)"),
                                      self.tr("Classes (dégradé sur un nombre)"))):
            self.kind_combo.addItem(label, key)
        form.addRow(self.tr("Représentation :"), self.kind_combo)

        self.pages = QStackedWidget(box)
        # Symbole unique
        page = QWidget(self.pages)
        page_form = QFormLayout(page)
        page_form.setContentsMargins(0, 0, 0, 0)
        self.color_button = _color_button(style.color, page)
        page_form.addRow(self.tr("Couleur :"), self.color_button)
        self.pages.addWidget(page)
        # Catégories
        page = QWidget(self.pages)
        page_form = QFormLayout(page)
        page_form.setContentsMargins(0, 0, 0, 0)
        self.category_field = QComboBox(page)
        self.category_field.addItems(layer.fields().names())
        page_form.addRow(self.tr("Champ :"), self.category_field)
        self.pages.addWidget(page)
        # Classes
        page = QWidget(self.pages)
        page_form = QFormLayout(page)
        page_form.setContentsMargins(0, 0, 0, 0)
        self.class_field = QComboBox(page)
        self.class_field.addItems([field.name() for field in layer.fields() if field.isNumeric()])
        page_form.addRow(self.tr("Champ numérique :"), self.class_field)
        self.method_combo = QComboBox(page)
        for key, (label, _method) in CLASS_METHODS.items():
            self.method_combo.addItem(tr(label), key)
        page_form.addRow(self.tr("Découpage :"), self.method_combo)
        self.class_count = QSpinBox(page)
        self.class_count.setRange(MIN_CLASSES, MAX_CLASSES)
        self.class_count.setValue(5)
        page_form.addRow(self.tr("Nombre de classes :"), self.class_count)
        self.ramp_combo = self._ramp_combo(page, "oranges")
        page_form.addRow(self.tr("Dégradé :"), self.ramp_combo)
        self.pages.addWidget(page)
        form.addRow(self.pages)

        # Commun : contour, taille, opacité
        self.outline_button = _color_button(style.outline_color, box)
        self.outline_width = QDoubleSpinBox(box)
        self.outline_width.setRange(0, 5)
        self.outline_width.setSingleStep(0.1)
        self.outline_width.setSuffix(" mm")
        self.outline_width.setValue(style.outline_width)
        is_line = layer.geometryType() == Qgis.GeometryType.Line
        if not is_line:
            form.addRow(self.tr("Contour :"), self.outline_button)
        form.addRow(self.tr("Épaisseur :") if is_line else self.tr("Épaisseur du contour :"),
                    self.outline_width)
        self.size_spin = QDoubleSpinBox(box)
        self.size_spin.setRange(0.5, 20)
        self.size_spin.setSingleStep(0.5)
        self.size_spin.setSuffix(" mm")
        self.size_spin.setValue(style.size)
        if layer.geometryType() == Qgis.GeometryType.Point:
            form.addRow(self.tr("Taille des points :"), self.size_spin)
        else:
            self.size_spin.hide()              # pas de taille hors des points
        if is_line:
            self.outline_button.hide()
        self.opacity_spin = QSpinBox(box)
        self.opacity_spin.setRange(0, 100)
        self.opacity_spin.setSuffix(" %")
        self.opacity_spin.setValue(round(style.opacity * 100))
        form.addRow(self.tr("Opacité :"), self.opacity_spin)

        # Liste des catégories ou classes (double-clic : changer la couleur)
        self.items_list = QListWidget(box)
        self.items_list.setMaximumHeight(150)
        self.items_list.setToolTip(self.tr("Double-clic : changer la couleur. "
                                           "Libellé modifiable (il sert à la légende)."))
        self.items_list.itemDoubleClicked.connect(self._choose_item_color)
        self.items_list.itemChanged.connect(self._rename_item)
        form.addRow(self.items_list)

        self.kind_combo.currentIndexChanged.connect(self._on_kind_changed)
        self._select_current_kind()
        return box

    def _ramp_combo(self, parent, default: str) -> QComboBox:
        combo = QComboBox(parent)
        combo.setIconSize(QSize(48, 14))
        for key, (label, colors) in COLOR_RAMPS.items():
            combo.addItem(_ramp_swatch(colors), tr(label), key)
        combo.setCurrentIndex(combo.findData(default))
        return combo

    def _select_current_kind(self) -> None:
        """Montre la représentation actuelle de la couche (et ses réglages)."""
        kind = style_kind(self.layer)
        renderer = self.layer.renderer()
        if kind == "categories":
            self.category_field.setCurrentText(renderer.classAttribute())
        elif kind == "classes":
            self.class_field.setCurrentText(renderer.classAttribute())
            self.class_count.setValue(max(MIN_CLASSES, min(len(renderer.ranges()),
                                                           MAX_CLASSES)))
        self.kind_combo.setCurrentIndex(KINDS.index(kind) if kind in KINDS else 0)
        self._on_kind_changed()

    def _on_kind_changed(self, *args) -> None:
        self.pages.setCurrentIndex(self.kind_combo.currentIndex())
        self._fill_items()

    def _fill_items(self) -> None:
        """Liste des catégories ou classes actuellement appliquées."""
        self.items_list.blockSignals(True)
        self.items_list.clear()
        if style_kind(self.layer) == self.kind_combo.currentData():
            for label, color in legend_items(self.layer):
                item = QListWidgetItem(_swatch(color), label)
                item.setData(Qt.ItemDataRole.UserRole, color)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
                self.items_list.addItem(item)
        self.items_list.setVisible(self.items_list.count() > 0)
        self.items_list.blockSignals(False)

    def choose_color(self, current: str):
        """Sélecteur de couleur (remplaçable dans les tests) ; ``None`` si annulé."""
        color = QColorDialog.getColor(QColor(current), self, self.tr("Couleur"))
        return color.name() if color.isValid() else None

    def _choose_item_color(self, item: QListWidgetItem) -> None:
        color = self.choose_color(item.data(Qt.ItemDataRole.UserRole))
        if color:
            set_item(self.layer, self.items_list.row(item), color=color)
            self._fill_items()

    def _rename_item(self, item: QListWidgetItem) -> None:
        set_item(self.layer, self.items_list.row(item), label=item.text())

    def symbol_style(self) -> SymbolStyle:
        return SymbolStyle(color=self.color_button.color().name(),
                           outline_color=self.outline_button.color().name(),
                           outline_width=self.outline_width.value(),
                           size=self.size_spin.value(),
                           opacity=self.opacity_spin.value() / 100)

    # ------------------------------------------------------------------
    # Étiquettes
    # ------------------------------------------------------------------
    def _labels_group(self) -> QGroupBox:
        current = label_settings(self.layer)
        self.labels_box = QGroupBox(self.tr("Étiquettes"), self)
        self.labels_box.setCheckable(True)
        self.labels_box.setChecked(bool(current["field"]))
        form = QFormLayout(self.labels_box)
        self.label_field = QComboBox(self.labels_box)
        self.label_field.addItems(self.layer.fields().names())
        if current["field"]:
            self.label_field.setCurrentText(current["field"])
        form.addRow(self.tr("Champ à écrire :"), self.label_field)
        self.label_size = QDoubleSpinBox(self.labels_box)
        self.label_size.setRange(5, 36)
        self.label_size.setSuffix(" pt")
        self.label_size.setValue(current["size"])
        form.addRow(self.tr("Taille :"), self.label_size)
        self.label_color = _color_button(current["color"], self.labels_box)
        form.addRow(self.tr("Couleur :"), self.label_color)
        self.label_halo = QCheckBox(self.tr("Halo blanc (lisible sur tous les fonds)"),
                                    self.labels_box)
        self.label_halo.setChecked(current["halo"])
        form.addRow(self.label_halo)
        return self.labels_box

    # ------------------------------------------------------------------
    # Raster
    # ------------------------------------------------------------------
    def _raster_page(self) -> QWidget:
        box = QGroupBox(self.tr("Dégradé de couleurs"), self)
        form = QFormLayout(box)
        self.band_spin = QSpinBox(box)
        self.band_spin.setRange(1, max(1, self.layer.bandCount()))
        form.addRow(self.tr("Bande :"), self.band_spin)
        self.raster_ramp = self._ramp_combo(box, "relief")
        form.addRow(self.tr("Dégradé :"), self.raster_ramp)
        low, high = raster_range(self.layer, 1)
        self.min_spin, self.max_spin = QDoubleSpinBox(box), QDoubleSpinBox(box)
        for spin, value in ((self.min_spin, low), (self.max_spin, high)):
            spin.setRange(-1e9, 1e9)
            spin.setDecimals(2)
            spin.setValue(value)
        form.addRow(self.tr("Valeur minimale :"), self.min_spin)
        form.addRow(self.tr("Valeur maximale :"), self.max_spin)
        self.steps_spin = QSpinBox(box)
        self.steps_spin.setRange(0, MAX_CLASSES)
        self.steps_spin.setSpecialValueText(self.tr("continu"))
        form.addRow(self.tr("Paliers :"), self.steps_spin)
        return box

    # ------------------------------------------------------------------
    # Fichiers de style (.qml)
    # ------------------------------------------------------------------
    def ask_save_path(self) -> str:
        path, _filter = QFileDialog.getSaveFileName(
            self, self.tr("Enregistrer le style"), self.layer.name() + ".qml",
            self.tr("Style QGIS (*.qml)"))
        return path

    def ask_open_path(self) -> str:
        path, _filter = QFileDialog.getOpenFileName(
            self, self.tr("Charger un style"), "", self.tr("Style QGIS (*.qml)"))
        return path

    def save_style_file(self) -> str:
        """Applique les réglages, puis les écrit dans un fichier .qml choisi."""
        if not self.apply():
            return ""
        path = self.ask_save_path()
        if not path:
            return ""
        try:
            written = save_style(self.layer, path)
        except StyleError as error:
            self.error_label.setText(str(error))
            return ""
        self._show_info(self.tr("Style enregistré : {0}").format(written))
        return written

    def load_style_file(self) -> bool:
        """Applique le style d'un fichier .qml et met le dialogue à jour."""
        path = self.ask_open_path()
        if not path:
            return False
        try:
            warnings = load_style(self.layer, path)
        except StyleError as error:
            self.error_label.setText(str(error))
            return False
        self._refresh_from_layer()
        self._show_info(" ".join(warnings) or self.tr("Style chargé."), warning=bool(warnings))
        return True

    def _show_info(self, text: str, warning: bool = False) -> None:
        self.error_label.setStyleSheet("color: #b00020;" if warning else "color: #1d5b28;")
        self.error_label.setText(text)

    def _refresh_from_layer(self) -> None:
        """Remet les contrôles d'accord avec le style actuel de la couche."""
        if isinstance(self.layer, QgsRasterLayer):
            renderer = self.layer.renderer()
            if hasattr(renderer, "classificationMin"):
                self.min_spin.setValue(renderer.classificationMin())
                self.max_spin.setValue(renderer.classificationMax())
            return
        style = current_style(self.layer)
        self.color_button.setColor(QColor(style.color))
        self.outline_button.setColor(QColor(style.outline_color))
        self.outline_width.setValue(style.outline_width)
        self.size_spin.setValue(style.size)
        self.opacity_spin.setValue(round(style.opacity * 100))
        self._select_current_kind()
        labels = label_settings(self.layer)
        self.labels_box.setChecked(bool(labels["field"]))
        if labels["field"]:
            self.label_field.setCurrentText(labels["field"])
        self.label_size.setValue(labels["size"])
        self.label_color.setColor(QColor(labels["color"]))
        self.label_halo.setChecked(labels["halo"])

    # ------------------------------------------------------------------
    # Appliquer, valider, annuler
    # ------------------------------------------------------------------
    def apply(self) -> bool:
        """Applique les réglages à la couche ; ``False`` (avec un message) en cas d'erreur."""
        self.error_label.clear()
        self.error_label.setStyleSheet("color: #b00020;")
        try:
            if isinstance(self.layer, QgsRasterLayer):
                apply_raster_ramp(self.layer, self.raster_ramp.currentData(),
                                  self.band_spin.value(), self.min_spin.value(),
                                  self.max_spin.value(), self.steps_spin.value())
                return True
            kind, style = self.kind_combo.currentData(), self.symbol_style()
            if kind == "single":
                apply_single(self.layer, style)
            elif kind == "categories":
                apply_categories(self.layer, self.category_field.currentText(), style)
            else:
                if not self.class_field.currentText():
                    raise StyleError(self.tr("Cette couche n'a pas de champ numérique."))
                apply_classes(self.layer, self.class_field.currentText(),
                              self.method_combo.currentData(), self.class_count.value(),
                              self.ramp_combo.currentData(), style)
            apply_labels(self.layer,
                         self.label_field.currentText() if self.labels_box.isChecked() else None,
                         self.label_size.value(), self.label_color.color().name(),
                         self.label_halo.isChecked())
        except StyleError as error:
            self.error_label.setText(str(error))
            return False
        self._fill_items()
        return True

    def accept(self) -> None:
        if self.apply():
            super().accept()

    def reject(self) -> None:
        self._restore()
        super().reject()

    def _snapshot(self) -> dict:
        layer = self.layer
        saved = {"renderer": layer.renderer().clone() if layer.renderer() else None,
                 "opacity": layer.opacity()}
        if isinstance(layer, QgsVectorLayer):
            saved["labeling"] = layer.labeling().clone() if layer.labeling() else None
            saved["labels"] = layer.labelsEnabled()
        return saved

    def _restore(self) -> None:
        """Remet la couche dans l'état de l'ouverture du dialogue."""
        layer, saved = self.layer, self._saved
        if saved["renderer"] is not None:
            layer.setRenderer(saved["renderer"].clone())
        layer.setOpacity(saved["opacity"])
        if isinstance(layer, QgsVectorLayer):
            layer.setLabeling(saved["labeling"].clone() if saved["labeling"] else None)
            layer.setLabelsEnabled(saved["labels"])
        layer.triggerRepaint()
        layer.emitStyleChanged()
