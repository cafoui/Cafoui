"""Outil « Identifier » et panneau « Identification ».

L'outil s'appuie sur ``QgsMapToolIdentify`` de QGIS, qui sait interroger
les couches vecteur (entités sous le clic) et raster (valeur des bandes).
Les entités trouvées sont surlignées sur la carte.
"""

from qgis.core import QgsMapLayer, QgsRasterLayer, QgsVectorLayer
from qgis.gui import QgsHighlight, QgsMapToolIdentify
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QDockWidget, QTreeWidget, QTreeWidgetItem

from cafoui.core.formatting import format_value
from cafoui.core.layers import is_basemap

HIGHLIGHT_COLOR = QColor(230, 0, 90)


class IdentifyTool(QgsMapToolIdentify):
    """Outil de carte : un clic interroge les couches sous le curseur."""

    results_ready = pyqtSignal(list)

    def __init__(self, canvas):
        super().__init__(canvas)
        self._highlights = []
        self.setCursor(Qt.CursorShape.WhatsThisCursor)

    def identifiable_layers(self) -> list:
        """Couches interrogées : celles du canevas, sauf les fonds de carte."""
        return [layer for layer in self.canvas().layers() if not is_basemap(layer)]

    def identify_at(self, x: int, y: int) -> list:
        """Interroge toutes les couches au pixel (x, y) et surligne les résultats."""
        layers = self.identifiable_layers()
        if not layers:
            results = []
        else:
            results = self.identify(x, y, QgsMapToolIdentify.IdentifyMode.TopDownAll, layers)
        self.highlight(results)
        self.results_ready.emit(results)
        return results

    def canvasReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            point = event.pixelPoint()
            self.identify_at(point.x(), point.y())

    def highlight(self, results: list) -> None:
        self.clear_highlights()
        for result in results:
            if isinstance(result.mLayer, QgsVectorLayer) and result.mFeature.hasGeometry():
                highlight = QgsHighlight(self.canvas(), result.mFeature.geometry(), result.mLayer)
                highlight.setColor(HIGHLIGHT_COLOR)
                highlight.setWidth(3)
                fill = QColor(HIGHLIGHT_COLOR)
                fill.setAlpha(60)
                highlight.setFillColor(fill)
                highlight.show()
                self._highlights.append(highlight)

    def clear_highlights(self) -> None:
        for highlight in self._highlights:
            self.canvas().scene().removeItem(highlight)
        self._highlights = []

    def deactivate(self) -> None:
        self.clear_highlights()
        super().deactivate()


class IdentifyPanel(QDockWidget):
    """Panneau affichant les attributs des entités identifiées."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Identification"))
        self.setObjectName("IdentifyPanel")
        self.tree = QTreeWidget(self)
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels([self.tr("Champ"), self.tr("Valeur")])
        self.tree.setAlternatingRowColors(True)
        self.setWidget(self.tree)
        self.show_results([])

    def show_results(self, results: list) -> None:
        self.tree.clear()
        if not results:
            QTreeWidgetItem(self.tree, [self.tr("Aucune entité à cet endroit."), ""])
            return

        layer_items = {}
        for result in results:
            layer: QgsMapLayer = result.mLayer
            layer_item = layer_items.get(layer.id())
            if layer_item is None:
                layer_item = QTreeWidgetItem(self.tree, [layer.name(), ""])
                layer_item.setFirstColumnSpanned(True)
                font = layer_item.font(0)
                font.setBold(True)
                layer_item.setFont(0, font)
                layer_items[layer.id()] = layer_item

            if isinstance(layer, QgsVectorLayer):
                feature = result.mFeature
                feature_item = QTreeWidgetItem(
                    layer_item, [self.tr("Entité n° {0}").format(feature.id()), ""]
                )
                fields = feature.fields()
                for index in range(fields.count()):
                    QTreeWidgetItem(feature_item, [fields.at(index).displayName(),
                                                   format_value(feature.attribute(index))])
            elif isinstance(layer, QgsRasterLayer):
                for band, value in result.mAttributes.items():
                    QTreeWidgetItem(layer_item, [self._band_label(band), self._raster_value(value)])
        self.tree.expandAll()
        self.tree.resizeColumnToContents(0)

    @staticmethod
    def _raster_value(value: str) -> str:
        try:
            return format_value(float(value))
        except (TypeError, ValueError):
            return str(value)

    def _band_label(self, band: str) -> str:
        # QGIS nomme les bandes « Band 1 », « Band 2 »… : on traduit.
        if band.startswith("Band "):
            return self.tr("Bande {0}").format(band[5:])
        return band

    def rows(self) -> list:
        """Toutes les lignes (champ, valeur) affichées, à plat (utile aux tests)."""
        rows = []

        def walk(item):
            rows.append((item.text(0), item.text(1)))
            for i in range(item.childCount()):
                walk(item.child(i))

        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))
        return rows
