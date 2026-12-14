"""Tests du nom et du logo de CGIS (tâche A)."""

import os

from qgis.PyQt import sip

import cafoui
from cafoui.ui.icons import app_icon, branding_path, full_logo


def test_names():
    assert cafoui.DISPLAY_NAME == "CGIS"
    assert cafoui.FULL_NAME == "CGIS — Cafoui Système d'Information Géographique"
    assert cafoui.SLOGAN == "Le SIG intelligent, made in Bénin"
    # Nom technique inchangé : il porte les réglages enregistrés de l'utilisateur.
    assert cafoui.APP_NAME == "Cafoui"


def test_logo_files_are_packaged(qgis_app):
    for name in ("logo.svg", "cgis_logo.png", "cgis_logo_complet.png"):
        assert os.path.isfile(branding_path(name)), name
    assert not app_icon().isNull()
    assert app_icon().pixmap(64, 64).width() == 64
    banner = full_logo(400)
    assert banner is not None and banner.width() == 400


def test_splash_screen(qgis_app):
    from cafoui.ui.splash import SplashScreen

    splash = SplashScreen()
    splash.show()
    splash.step(40, "Chargement…")
    assert splash.progress == 40 and splash.text == "Chargement…"
    splash.step(150, "Prêt")
    assert splash.progress == 100
    image = splash.grab().toImage()
    # La barre est remplie de vert (couleur du logo) à gauche.
    color = image.pixelColor(60, 257)
    assert (color.red(), color.green(), color.blue()) == (0, 135, 81)
    splash.close()
    sip.delete(splash)


def test_about_shows_full_logo(qgis_app):
    from qgis.PyQt.QtWidgets import QLabel

    from cafoui.ui.help_dialogs import AboutDialog

    dialog = AboutDialog()
    logo = dialog.findChild(QLabel, "logo")
    assert logo is not None and logo.pixmap().width() == 380
    texts = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert "Version 0.1.0" in texts and "(Cafoui), géomaticien" in texts
    assert dialog.windowTitle() == "À propos de CGIS"
    dialog.close()
    sip.delete(dialog)
