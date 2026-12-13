"""Écran de démarrage de CGIS : logo complet, version et barre de chargement.

``QSplashScreen`` est une petite fenêtre sans bordure, affichée pendant que
l'application se prépare. On dessine nous-mêmes la barre de progression et le
message dans ``drawContents`` (appelé par Qt à chaque ``repaint``).
"""

from qgis.PyQt.QtCore import QRectF, Qt
from qgis.PyQt.QtGui import QColor, QFont, QPainter, QPixmap
from qgis.PyQt.QtWidgets import QApplication, QSplashScreen

from cafoui import SLOGAN, __version__
from cafoui.ui.icons import app_icon, full_logo

WIDTH, HEIGHT = 640, 330
GREEN = QColor("#008751")


def _background() -> QPixmap:
    """Carte blanche avec le logo complet (ou le symbole, à défaut)."""
    pixmap = QPixmap(WIDTH, HEIGHT)
    pixmap.fill(QColor("white"))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    logo = full_logo(560)
    if logo is not None:
        painter.drawPixmap((WIDTH - logo.width()) // 2, 40, logo)
    else:
        painter.drawPixmap((WIDTH - 160) // 2, 40, app_icon().pixmap(160, 160))
    # Liseré aux couleurs du Bénin, en bas.
    for index, color in enumerate(("#008751", "#FCD116", "#E8112D")):
        painter.fillRect(QRectF(index * WIDTH / 3, HEIGHT - 6, WIDTH / 3 + 1, 6), QColor(color))
    painter.end()
    return pixmap


class SplashScreen(QSplashScreen):
    """Écran de démarrage ; ``step(valeur, message)`` fait avancer la barre (0 à 100)."""

    def __init__(self):
        super().__init__(_background())
        self.progress = 0
        self.text = ""
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

    def step(self, value: int, message: str) -> None:
        self.progress = max(0, min(100, int(value)))
        self.text = message
        self.repaint()
        QApplication.processEvents()

    def drawContents(self, painter: QPainter) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(painter.font())
        font.setPixelSize(13)
        painter.setFont(font)
        painter.setPen(QColor("#505050"))
        painter.drawText(QRectF(40, 222, WIDTH - 80, 20),
                         int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                         self.text)
        painter.drawText(QRectF(40, 222, WIDTH - 80, 20),
                         int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                         self.tr("Version {0}").format(__version__))
        # Barre de chargement : fond gris clair, partie remplie en vert.
        bar = QRectF(40, 252, WIDTH - 80, 10)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#e5e7e4"))
        painter.drawRoundedRect(bar, 5, 5)
        if self.progress:
            filled = QRectF(bar.x(), bar.y(), bar.width() * self.progress / 100, bar.height())
            painter.setBrush(GREEN)
            painter.drawRoundedRect(filled, 5, 5)
        font.setPixelSize(12)
        font.setItalic(True)
        painter.setFont(font)
        painter.setPen(QColor("#8a8f8b"))
        painter.drawText(QRectF(40, 276, WIDTH - 80, 20),
                         int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter),
                         self.tr("Fonctionne sans Internet — {0}").format(SLOGAN))
