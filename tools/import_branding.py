"""Copie les logos de ``branding/`` dans les ressources de CGIS.

Usage : ``python tools/import_branding.py`` (depuis la racine du projet).

- ``branding/logo.svg`` → ``cafoui/resources/branding/logo.svg``
  (icône de l'application, des fenêtres et de la barre des tâches) ;
- ``branding/CGIS logo.png`` → ``cgis_logo.png`` (symbole seul) ;
- ``branding/CGIS logo complet.png`` → ``cgis_logo_complet.png`` (écran de
  démarrage, fenêtre À propos). S'il manque, un logo complet provisoire est
  composé à partir du symbole : symbole, « CGIS », nom complet et slogan.

On garde dans ``branding/`` les fichiers d'origine fournis par l'auteur ; les
ressources en sont des copies aux noms sans espaces.
"""

import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "branding")
TARGET = os.path.join(ROOT, "cafoui", "resources", "branding")

FILES = [("logo.svg", "logo.svg"),
         ("CGIS logo.png", "cgis_logo.png"),
         ("CGIS logo complet.png", "cgis_logo_complet.png")]

GREEN = "#008751"
DARK = "#1f2a24"
GREY = "#505050"


def compose_full_logo(symbol_path: str, target: str) -> None:
    """Logo complet provisoire : symbole à gauche, textes à droite (PNG transparent)."""
    from qgis.PyQt.QtCore import QRectF, Qt
    from qgis.PyQt.QtGui import QColor, QFont, QImage, QPainter
    from qgis.PyQt.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv[:1])  # noqa: F841 (Qt en a besoin)
    width, height = 1400, 420
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    symbol = QImage(symbol_path)
    painter.drawImage(QRectF(30, 30, 360, 360), symbol)

    def text(value, size, color, y, h, bold=False, italic=False):
        font = QFont("Sans Serif")
        font.setPixelSize(size)
        font.setBold(bold)
        font.setItalic(italic)
        painter.setFont(font)
        painter.setPen(QColor(color))
        painter.drawText(QRectF(430, y, width - 450, h),
                         int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), value)

    text("CGIS", 190, GREEN, 40, 200, bold=True)
    text("Cafoui Système d'Information Géographique", 44, DARK, 245, 60)
    text("Le SIG intelligent, made in Bénin", 38, GREY, 310, 60, italic=True)
    painter.end()
    image.save(target)


def main() -> int:
    os.makedirs(TARGET, exist_ok=True)
    for source, target in FILES:
        path = os.path.join(SOURCE, source)
        if os.path.exists(path):
            shutil.copyfile(path, os.path.join(TARGET, target))
            print(f"copié : {source} → {target}")
        elif target == "cgis_logo_complet.png":
            symbol = os.path.join(TARGET, "cgis_logo.png")
            if not os.path.exists(symbol):
                print("symbole absent : impossible de composer le logo complet", file=sys.stderr)
                return 1
            compose_full_logo(symbol, os.path.join(TARGET, target))
            print(f"absent : {source} → logo complet provisoire composé ({target})")
        else:
            print(f"absent : {source} (l'icône actuelle de Cafoui sera utilisée)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
