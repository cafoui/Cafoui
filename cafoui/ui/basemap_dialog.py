"""Dialogue d'ajout d'un fond de carte en ligne : tuiles XYZ ou service WMS.

Ces fonds exigent Internet. Avant d'ajouter la couche, on vérifie que le
service répond ; sinon, un message clair s'affiche et rien n'est ajouté.
"""

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from cafoui.core.layers import LayerLoadError
from cafoui.core.project import DEFAULT_CRS_AUTHID, GEOGRAPHIC_CRS_AUTHID
from cafoui.core.web_services import (
    OPENSTREETMAP,
    XyzSource,
    check_xyz_reachable,
    choose_wms_crs,
    fetch_wms_capabilities,
    validate_xyz_url,
    wms_layer,
    xyz_layer,
)


class BasemapDialog(QDialog):
    """Ajout d'un fond de carte : onglet « Tuiles XYZ » et onglet « WMS »."""

    XYZ_TAB, WMS_TAB = 0, 1

    def __init__(self, map_crs_authid: str = DEFAULT_CRS_AUTHID, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Ajouter un fond de carte"))
        self.resize(560, 440)
        self._map_crs_authid = map_crs_authid
        self._capabilities = None
        self._wms_url = ""
        self.loaded = None  # couche créée, disponible après acceptation

        self.tabs = QTabWidget(self)
        self.tabs.addTab(self._build_xyz_tab(), self.tr("Tuiles XYZ"))
        self.tabs.addTab(self._build_wms_tab(), self.tr("Service WMS"))

        notice = QLabel(self.tr("Les fonds de carte en ligne nécessitent une connexion Internet."))
        notice.setWordWrap(True)
        notice.setStyleSheet("color: #606060;")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("Ajouter"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("Annuler"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs)
        layout.addWidget(notice)
        layout.addWidget(buttons)

    # ------------------------------------------------------------------
    # Onglet XYZ
    # ------------------------------------------------------------------
    def _build_xyz_tab(self) -> QWidget:
        page = QWidget(self)
        self.osm_radio = QRadioButton(self.tr("OpenStreetMap"), page)
        self.custom_radio = QRadioButton(self.tr("Service de tuiles personnalisé"), page)
        self.osm_radio.setChecked(True)
        group = QButtonGroup(page)
        group.addButton(self.osm_radio)
        group.addButton(self.custom_radio)

        osm_credit = QLabel(self.tr("Données {0}").format(OPENSTREETMAP.attribution), page)
        osm_credit.setStyleSheet("color: #606060; margin-left: 22px;")

        self.custom_name = QLineEdit(page)
        self.custom_name.setPlaceholderText(self.tr("Nom du fond de carte"))
        self.custom_url = QLineEdit(page)
        self.custom_url.setPlaceholderText("https://exemple.bj/tuiles/{z}/{x}/{y}.png")
        self.custom_attribution = QLineEdit(page)
        self.custom_attribution.setPlaceholderText(self.tr("© Source des données (facultatif)"))

        form = QFormLayout()
        form.addRow(self.tr("Nom :"), self.custom_name)
        form.addRow(self.tr("Adresse :"), self.custom_url)
        form.addRow(self.tr("Attribution :"), self.custom_attribution)
        custom_box = QWidget(page)
        custom_box.setLayout(form)
        custom_box.setEnabled(False)
        self.custom_radio.toggled.connect(custom_box.setEnabled)

        layout = QVBoxLayout(page)
        layout.addWidget(self.osm_radio)
        layout.addWidget(osm_credit)
        layout.addSpacing(8)
        layout.addWidget(self.custom_radio)
        layout.addWidget(custom_box)
        layout.addStretch(1)
        return page

    def xyz_source(self) -> XyzSource:
        """Retourne la source XYZ choisie ; lève ``LayerLoadError`` si la saisie est invalide."""
        if self.osm_radio.isChecked():
            return OPENSTREETMAP
        url = self.custom_url.text().strip()
        validate_xyz_url(url)
        name = self.custom_name.text().strip() or self.tr("Fond de carte")
        return XyzSource(name=name, url=url, attribution=self.custom_attribution.text().strip())

    # ------------------------------------------------------------------
    # Onglet WMS
    # ------------------------------------------------------------------
    def _build_wms_tab(self) -> QWidget:
        page = QWidget(self)
        self.wms_url_edit = QLineEdit(page)
        self.wms_url_edit.setPlaceholderText("https://exemple.bj/geoserver/wms")
        self.connect_button = QPushButton(self.tr("Se connecter"), page)
        self.connect_button.clicked.connect(self.connect_wms)
        self.wms_url_edit.returnPressed.connect(self.connect_wms)

        url_row = QHBoxLayout()
        url_row.addWidget(self.wms_url_edit, 1)
        url_row.addWidget(self.connect_button)

        self.wms_title = QLabel(page)
        self.wms_layers = QListWidget(page)
        self.wms_layers.currentItemChanged.connect(self._on_wms_layer_changed)
        self.wms_format = QComboBox(page)
        self.wms_crs = QComboBox(page)

        form = QFormLayout()
        form.addRow(self.tr("Format d'image :"), self.wms_format)
        form.addRow(self.tr("Système de coordonnées :"), self.wms_crs)

        layout = QVBoxLayout(page)
        layout.addWidget(QLabel(self.tr("Adresse du service :"), page))
        layout.addLayout(url_row)
        layout.addWidget(self.wms_title)
        layout.addWidget(QLabel(self.tr("Couches disponibles :"), page))
        layout.addWidget(self.wms_layers, 1)
        layout.addLayout(form)
        return page

    def connect_wms(self) -> None:
        """Interroge le service WMS saisi et affiche ses couches."""
        url = self.wms_url_edit.text().strip()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            capabilities = fetch_wms_capabilities(url)
        except LayerLoadError as error:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, self.windowTitle(), str(error))
            return
        QApplication.restoreOverrideCursor()
        self.set_wms_capabilities(url, capabilities)

    def set_wms_capabilities(self, url: str, capabilities) -> None:
        """Affiche les couches d'un service WMS déjà interrogé."""
        self._wms_url = url
        self._capabilities = capabilities
        self.wms_title.setText(self.tr("Service : {0}").format(capabilities.title))
        self.wms_layers.clear()
        for info in capabilities.layers:
            item = QListWidgetItem(f"{info.title}  ({info.name})", self.wms_layers)
            item.setData(Qt.ItemDataRole.UserRole, info)
        self.wms_format.clear()
        formats = [f for f in capabilities.formats if f.startswith("image/")] or ["image/png"]
        self.wms_format.addItems(formats)
        if "image/png" in formats:
            self.wms_format.setCurrentText("image/png")
        if self.wms_layers.count():
            self.wms_layers.setCurrentRow(0)

    def _on_wms_layer_changed(self, current, _previous) -> None:
        self.wms_crs.clear()
        if current is None:
            return
        info = current.data(Qt.ItemDataRole.UserRole)
        available = info.crs or [GEOGRAPHIC_CRS_AUTHID]
        self.wms_crs.addItems(available)
        preferred = [self._map_crs_authid, DEFAULT_CRS_AUTHID, GEOGRAPHIC_CRS_AUTHID]
        self.wms_crs.setCurrentText(choose_wms_crs(available, preferred))

    # ------------------------------------------------------------------
    # Création de la couche
    # ------------------------------------------------------------------
    def create_layer(self, check_connection: bool = True):
        """Crée la couche choisie et retourne un ``LoadedLayer``.

        Avec ``check_connection``, on vérifie d'abord que le service répond.
        Lève ``LayerLoadError`` avec un message en français en cas d'échec.
        """
        if self.tabs.currentIndex() == self.XYZ_TAB:
            source = self.xyz_source()
            if check_connection:
                check_xyz_reachable(source)
            return xyz_layer(source)

        item = self.wms_layers.currentItem()
        if self._capabilities is None or item is None:
            raise LayerLoadError(self.tr("Connectez-vous à un service WMS puis choisissez une couche."))
        info = item.data(Qt.ItemDataRole.UserRole)
        return wms_layer(self._wms_url, info, self.wms_crs.currentText(),
                         self.wms_format.currentText() or "image/png")

    def accept(self) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.loaded = self.create_layer()
        except LayerLoadError as error:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, self.windowTitle(), str(error))
            return
        QApplication.restoreOverrideCursor()
        super().accept()
