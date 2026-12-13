"""Fenêtre « Profil en long » : graphique distance / altitude d'une ligne tracée.

Le graphique est dessiné avec QPainter (aucune bibliothèque de plus à charger).
Survoler la courbe affiche la distance et l'altitude, et émet ``hovered``
avec le point correspondant : la fenêtre principale le montre sur la carte.
"""

from qgis.PyQt.QtCore import QPointF, QRectF, Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from qgis.PyQt.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from cafoui.core.formatting import format_number
from cafoui.core.relief import Profile, nice_step

LINE_COLOR = QColor("#8a5a2b")
FILL_COLOR = QColor(201, 160, 110, 110)
GRID_COLOR = QColor("#d8d8d8")
TEXT_COLOR = QColor("#303030")
MARGINS = (58, 16, 18, 40)   # gauche, haut, droite, bas (pixels)


class ProfileChart(QWidget):
    """Courbe des altitudes ; ``hovered(index)`` donne l'échantillon survolé (-1 : aucun)."""

    hovered = pyqtSignal(int)

    def __init__(self, profile: Profile, parent=None):
        super().__init__(parent)
        self.profile = profile
        self.hover_index = -1
        self.setMouseTracking(True)
        self.setMinimumSize(520, 260)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        values = profile.valid()
        elevations = [z for _, z in values] or [0.0]
        low, high = min(elevations), max(elevations)
        if high - low < 1:   # terrain plat : au moins 1 m d'amplitude affichée
            low, high = low - 0.5, high + 0.5
        step = nice_step(high - low, 4)
        self.z_min = (low // step) * step
        self.z_max = -((-high) // step) * step
        self.z_step = step
        self.d_max = max(profile.length, 1.0)
        self.d_step = nice_step(self.d_max, 6)

    # ------------------------------------------------------------------
    def plot_rect(self, width: int = None, height: int = None) -> QRectF:
        width = self.width() if width is None else width
        height = self.height() if height is None else height
        left, top, right, bottom = MARGINS
        return QRectF(left, top, max(10, width - left - right), max(10, height - top - bottom))

    def to_pixel(self, distance: float, elevation: float, rect: QRectF) -> QPointF:
        x = rect.left() + distance / self.d_max * rect.width()
        y = rect.bottom() - (elevation - self.z_min) / (self.z_max - self.z_min) * rect.height()
        return QPointF(x, y)

    def index_at(self, x: float) -> int:
        """Échantillon le plus proche de l'abscisse ``x`` (en pixels)."""
        rect = self.plot_rect()
        if not self.profile.distances or not rect.left() <= x <= rect.right():
            return -1
        distance = (x - rect.left()) / rect.width() * self.d_max
        return min(range(len(self.profile.distances)),
                   key=lambda i: abs(self.profile.distances[i] - distance))

    def hover_text(self, index: int) -> str:
        elevation = self.profile.elevations[index]
        z_text = self.tr("hors MNT") if elevation is None else f"{format_number(elevation, 1)} m"
        return f"{format_number(self.profile.distances[index], 0)} m : {z_text}"

    # ------------------------------------------------------------------
    def mouseMoveEvent(self, event) -> None:
        position = event.position() if hasattr(event, "position") else event.pos()
        index = self.index_at(position.x())
        if index != self.hover_index:
            self.hover_index = index
            self.hovered.emit(index)
            self.update()

    def leaveEvent(self, event) -> None:
        if self.hover_index != -1:
            self.hover_index = -1
            self.hovered.emit(-1)
            self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        self.draw(painter, self.width(), self.height(), hover=True)
        painter.end()

    def render_pixmap(self, width: int = 1600, height: int = 700) -> QPixmap:
        """Image du profil (sans le curseur de survol), pour l'export PNG."""
        pixmap = QPixmap(width, height)
        pixmap.fill(QColor("white"))
        painter = QPainter(pixmap)
        painter.scale(2, 2)
        self.draw(painter, width // 2, height // 2, hover=False)
        painter.end()
        return pixmap

    def draw(self, painter: QPainter, width: int, height: int, hover: bool) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(QRectF(0, 0, width, height), QColor("white"))
        rect = self.plot_rect(width, height)
        font = QFont(painter.font())
        font.setPointSizeF(8)
        painter.setFont(font)

        # Quadrillage et graduations
        painter.setPen(QPen(GRID_COLOR, 1))
        z = self.z_min
        while z <= self.z_max + 1e-9:
            y = self.to_pixel(0, z, rect).y()
            painter.setPen(QPen(GRID_COLOR, 1))
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            painter.setPen(TEXT_COLOR)
            painter.drawText(QRectF(0, y - 8, rect.left() - 6, 16),
                             int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                             format_number(z, 0 if self.z_step >= 1 else 1))
            z += self.z_step
        d = 0.0
        while d <= self.d_max + 1e-9:
            x = self.to_pixel(d, self.z_min, rect).x()
            painter.setPen(QPen(GRID_COLOR, 1))
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            painter.setPen(TEXT_COLOR)
            label = (format_number(d / 1000, 1 if self.d_step < 1000 else 0) + " km"
                     if self.d_max >= 2000 else format_number(d, 0) + " m")
            painter.drawText(QRectF(x - 40, rect.bottom() + 4, 80, 16),
                             int(Qt.AlignmentFlag.AlignHCenter), label)
            d += self.d_step
        painter.save()
        painter.translate(12, rect.center().y())
        painter.rotate(-90)
        painter.drawText(QRectF(-60, -8, 120, 16), int(Qt.AlignmentFlag.AlignCenter),
                         self.tr("Altitude (m)"))
        painter.restore()
        painter.drawText(QRectF(rect.left(), height - 18, rect.width(), 16),
                         int(Qt.AlignmentFlag.AlignHCenter), self.tr("Distance"))

        # Courbe : une surface par tronçon continu (les trous restent vides)
        for run in self._runs():
            points = [self.to_pixel(d, z, rect) for d, z in run]
            area = QPainterPath(QPointF(points[0].x(), rect.bottom()))
            for point in points:
                area.lineTo(point)
            area.lineTo(QPointF(points[-1].x(), rect.bottom()))
            area.closeSubpath()
            painter.fillPath(area, FILL_COLOR)
            line = QPainterPath(points[0])
            for point in points[1:]:
                line.lineTo(point)
            painter.setPen(QPen(LINE_COLOR, 2))
            painter.drawPath(line)
        painter.setPen(QPen(QColor("#909090"), 1))
        painter.drawRect(rect)

        if hover and self.hover_index >= 0:
            index = self.hover_index
            x = self.to_pixel(self.profile.distances[index], self.z_min, rect).x()
            painter.setPen(QPen(QColor("#c0392b"), 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            elevation = self.profile.elevations[index]
            if elevation is not None:
                point = self.to_pixel(self.profile.distances[index], elevation, rect)
                painter.setBrush(QColor("#c0392b"))
                painter.drawEllipse(point, 4, 4)
            text = self.hover_text(index)
            box = QRectF(min(x + 6, rect.right() - 150), rect.top() + 4, 144, 18)
            painter.fillRect(box, QColor(255, 255, 255, 220))
            painter.setPen(TEXT_COLOR)
            painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)

    def _runs(self) -> list:
        runs, current = [], []
        for d, z in zip(self.profile.distances, self.profile.elevations):
            if z is None:
                if len(current) > 1:
                    runs.append(current)
                current = []
            else:
                current.append((d, z))
        if len(current) > 1:
            runs.append(current)
        return runs


class ProfileDialog(QDialog):
    """Graphique, résumé (dénivelés, pente) et exports PNG / CSV."""

    # Point survolé (QgsPointXY dans le SCR de la carte) ou None.
    hovered_point = pyqtSignal(object)

    def __init__(self, profile: Profile, parent=None):
        super().__init__(parent)
        self.profile = profile
        self.setWindowTitle(self.tr("Profil en long — {0}").format(profile.dem_name))
        self.resize(720, 460)
        self.chart = ProfileChart(profile, self)
        self.summary_label = QLabel("<br>".join(profile.summary_lines()), self)
        self.summary_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        self.buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr("Fermer"))
        png = self.buttons.addButton(self.tr("Exporter l'image…"),
                                     QDialogButtonBox.ButtonRole.ActionRole)
        csv = self.buttons.addButton(self.tr("Exporter le tableau…"),
                                     QDialogButtonBox.ButtonRole.ActionRole)
        png.clicked.connect(lambda: self.export_png())
        csv.clicked.connect(lambda: self.export_csv())
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.chart, 1)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.buttons)
        self.chart.hovered.connect(self._on_hovered)

    def _on_hovered(self, index: int) -> None:
        self.hovered_point.emit(self.profile.points[index] if index >= 0 else None)

    def ask_path(self, title: str, file_filter: str) -> str:
        path, _ = QFileDialog.getSaveFileName(self, title, "", file_filter)
        return path

    def export_png(self, path: str = None) -> str:
        path = path or self.ask_path(self.tr("Exporter l'image"), "PNG (*.png)")
        if not path:
            return ""
        if not path.lower().endswith(".png"):
            path += ".png"
        self.chart.render_pixmap().save(path, "PNG")
        return path

    def export_csv(self, path: str = None) -> str:
        path = path or self.ask_path(self.tr("Exporter le tableau"), "CSV (*.csv)")
        if not path:
            return ""
        if not path.lower().endswith(".csv"):
            path += ".csv"
        # utf-8-sig : Excel reconnaît l'encodage (accents) à l'ouverture.
        with open(path, "w", encoding="utf-8-sig", newline="") as handle:
            handle.write(self.profile.csv())
        return path
