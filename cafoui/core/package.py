"""Paquet du projet : le projet et toutes ses données dans un seul dossier.

But : emporter un travail sur une clé USB ou l'envoyer à un collègue, et
l'ouvrir sur un autre PC sans Internet ni chemins cassés.

Le paquet contient :

- ``<nom>.qgz`` : une copie du projet, dont les chemins sont relatifs ;
- ``donnees/`` : une copie de chaque fichier de données (avec les fichiers
  compagnons : .shx, .dbf, .prj d'un shapefile, .tfw d'une image…) ;
- ``donnees/couches_temporaires.gpkg`` : les couches en mémoire (résultats,
  parcelles…), qui sinon seraient perdues ;
- en option, un fichier ``<nom>.zip`` de tout le dossier.

Les couches en ligne (fond de carte, WMS) restent en ligne : elles sont signalées
dans le bilan. Le projet ouvert n'est pas modifié : on l'écrit dans un fichier temporaire,
puis on corrige les sources des couches directement dans le XML de cette copie
(sans recharger les données : rapide, et aucune connexion aux services en ligne).
"""

import os
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field

from qgis.core import (
    QgsPathResolver,
    QgsProject,
    QgsProviderRegistry,
    QgsReadWriteContext,
    QgsReferencedRectangle,
    QgsVectorFileWriter,
    QgsVectorLayer,
)
from qgis.PyQt.QtXml import QDomDocument

from cafoui.core.formatting import format_number
from cafoui.core.i18n import tr

DATA_FOLDER = "donnees"
MEMORY_GEOPACKAGE = "couches_temporaires.gpkg"
FILE_PROVIDERS = ("ogr", "gdal", "delimitedtext")
# Même valeur que geoprocessing.TEMPORARY_RESULT_PROPERTY (pas d'import croisé).
_TEMPORARY_PROPERTY = "cafoui/temporary_result"


class PackageError(Exception):
    """Erreur de création du paquet, avec un message en français."""


@dataclass
class PackageReport:
    """Bilan de la création du paquet."""

    folder: str
    project_path: str
    copied_files: list = field(default_factory=list)      # chemins dans le paquet
    saved_layers: list = field(default_factory=list)      # couches en mémoire enregistrées
    online_layers: list = field(default_factory=list)     # couches restées en ligne
    missing_layers: list = field(default_factory=list)    # données introuvables
    zip_path: str = ""
    size_bytes: int = 0

    def lines(self) -> list:
        lines = [tr("Paquet créé : {0} ({1} fichier(s) de données, {2}).").format(
            self.folder, len(self.copied_files), format_size(self.size_bytes))]
        if self.saved_layers:
            lines.append(tr("Couches temporaires enregistrées : {0}").format(
                ", ".join(self.saved_layers)))
        if self.online_layers:
            lines.append(tr("Couches en ligne (Internet nécessaire pour les voir) : {0}")
                         .format(", ".join(self.online_layers)))
        if self.missing_layers:
            lines.append(tr("Données introuvables, non copiées : {0}").format(
                ", ".join(self.missing_layers)))
        if self.zip_path:
            lines.append(tr("Archive : {0}").format(self.zip_path))
        return lines


def format_size(size: int) -> str:
    """Taille lisible : « 850 o », « 12,4 Ko », « 3,1 Mo »."""
    if size < 1024:
        return tr("{0} o").format(size)
    for unit in (tr("Ko"), tr("Mo"), tr("Go")):
        size /= 1024.0
        if size < 1024 or unit == tr("Go"):
            return format_number(size, 1) + " " + unit
    return ""


def safe_name(name: str) -> str:
    """Nom de fichier sans caractères gênants (espaces et accents gardés)."""
    cleaned = "".join("_" if c in '<>:"/\\|?*' else c for c in name).strip(" .")
    return cleaned or tr("projet")


# ----------------------------------------------------------------------
# Copie des fichiers
# ----------------------------------------------------------------------
def companion_files(path: str) -> list:
    """Le fichier et ses compagnons (même nom, autre extension) dans son dossier.

    ``parcelles.shp`` → parcelles.shp, .shx, .dbf, .prj, .cpg…
    ``ortho.tif`` → ortho.tif, ortho.tfw, ortho.tif.aux.xml…
    """
    folder, name = os.path.split(path)
    stem = os.path.splitext(name)[0].lower()
    files = []
    for other in sorted(os.listdir(folder or ".")):
        lowered = other.lower()
        if lowered == name.lower() or os.path.splitext(lowered)[0] == stem or \
                lowered.startswith(name.lower() + "."):
            full = os.path.join(folder, other)
            if os.path.isfile(full):
                files.append(full)
    return files


class _Copier:
    """Copie les fichiers de données dans ``donnees/`` sans écraser deux sources
    différentes qui porteraient le même nom (la seconde devient « nom_2 »)."""

    def __init__(self, data_folder: str):
        self.data_folder = data_folder
        self.copied = {}      # chemin source (normalisé) → chemin copié
        self.files = []

    def copy(self, path: str) -> str:
        key = os.path.normcase(os.path.abspath(path))
        if key in self.copied:
            return self.copied[key]
        stem, extension = os.path.splitext(os.path.basename(path))
        new_stem, number = stem, 1
        while os.path.exists(os.path.join(self.data_folder, new_stem + extension)):
            number += 1
            new_stem = f"{stem}_{number}"
        for source in companion_files(path):
            name = os.path.basename(source)
            target = os.path.join(self.data_folder, new_stem + name[len(stem):])
            shutil.copy2(source, target)
            self.files.append(target)
        new_path = os.path.join(self.data_folder, new_stem + extension)
        self.copied[key] = new_path
        return new_path


def _layer_file(layer) -> tuple:
    """(fournisseur, parties de l'URI) si la couche lit un fichier local, sinon ``None``."""
    provider = layer.providerType()
    if provider not in FILE_PROVIDERS:
        return None
    parts = QgsProviderRegistry.instance().decodeUri(provider, layer.source())
    path = parts.get("path", "")
    return (provider, parts) if path else None


def _save_memory_layer(project, layer, geopackage: str, used_names: set) -> str:
    """Écrit une couche en mémoire dans le GeoPackage ; retourne le nom de la table."""
    base = "".join(c if c.isalnum() else "_" for c in layer.name()).strip("_").lower() \
        or "couche"
    name, number = base, 1
    while name in used_names:
        number += 1
        name = f"{base}_{number}"
    used_names.add(name)
    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = name
    options.fileEncoding = "UTF-8"
    options.actionOnExistingFile = (
        QgsVectorFileWriter.CreateOrOverwriteLayer if os.path.exists(geopackage)
        else QgsVectorFileWriter.CreateOrOverwriteFile)
    result = QgsVectorFileWriter.writeAsVectorFormatV3(
        layer, geopackage, project.transformContext(), options)
    if result[0] != QgsVectorFileWriter.NoError:
        raise PackageError(tr("Impossible d'enregistrer la couche « {0} » : {1}").format(
            layer.name(), result[1]))
    return name


# ----------------------------------------------------------------------
# Création du paquet
# ----------------------------------------------------------------------
def package_project(project: QgsProject, parent_folder: str, name: str,
                    make_zip: bool = False, view_extent=None, view_crs=None) -> PackageReport:
    """Crée le dossier ``parent_folder/name`` avec le projet et ses données."""
    name = safe_name(name)
    folder = os.path.join(parent_folder, name)
    if os.path.exists(folder) and os.listdir(folder):
        raise PackageError(tr("Le dossier « {0} » existe déjà et n'est pas vide : choisissez "
                              "un autre nom.").format(folder))
    data_folder = os.path.join(folder, DATA_FOLDER)
    os.makedirs(data_folder, exist_ok=True)
    report = PackageReport(folder, os.path.join(folder, name + ".qgz"))
    sources = _copy_data(project, data_folder, report)

    if view_extent is not None and not view_extent.isEmpty():
        crs = view_crs if view_crs is not None else project.crs()
        project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(view_extent, crs))
    # Copie du projet ouvert dans un fichier temporaire ; le projet ouvert garde son
    # nom de fichier et son état « modifié ».
    with tempfile.TemporaryDirectory() as temporary:
        copy_path = os.path.join(temporary, "copie.qgz")
        file_name, dirty = project.fileName(), project.isDirty()
        written = project.write(copy_path)
        project.setFileName(file_name)
        project.setDirty(dirty)
        if not written:
            raise PackageError(tr("Impossible de copier le projet : {0}").format(
                project.error() or tr("erreur inconnue")))
        _rewrite_project(copy_path, report.project_path, sources)

    report.size_bytes = sum(os.path.getsize(os.path.join(root, f))
                            for root, _dirs, files in os.walk(folder) for f in files)
    if make_zip:
        report.zip_path = _zip_folder(folder)
    return report


def _copy_data(project: QgsProject, data_folder: str, report: PackageReport) -> dict:
    """Copie les données de chaque couche dans ``donnees/``.

    Retourne, par identifiant de couche, ``(fournisseur, nouvelle source absolue)``.
    """
    copier = _Copier(data_folder)
    geopackage = os.path.join(data_folder, MEMORY_GEOPACKAGE)
    used_names = set()
    sources = {}
    for layer_id, layer in project.mapLayers().items():
        if layer.providerType() == "memory" and isinstance(layer, QgsVectorLayer):
            table = _save_memory_layer(project, layer, geopackage, used_names)
            sources[layer_id] = ("ogr", f"{geopackage}|layername={table}")
            report.saved_layers.append(layer.name())
            continue
        found = _layer_file(layer)
        if found is None:
            report.online_layers.append(layer.name())
            continue
        provider, parts = found
        if not os.path.isfile(parts["path"]):
            report.missing_layers.append(layer.name())
            continue
        parts["path"] = copier.copy(parts["path"])
        sources[layer_id] = (provider, QgsProviderRegistry.instance().encodeUri(provider, parts))
    if os.path.exists(geopackage):
        copier.files.append(geopackage)
    report.copied_files = copier.files
    return sources


def _child(element, tag: str):
    return element.firstChildElement(tag)


def _set_text(document, element, text: str) -> None:
    while element.hasChildNodes():
        element.removeChild(element.firstChild())
    element.appendChild(document.createTextNode(text))


def _rewrite_project(copy_path: str, target: str, sources: dict) -> None:
    """Écrit ``target`` : la copie du projet, couches reliées aux données du paquet,
    chemins relatifs au dossier du paquet."""
    context = QgsReadWriteContext()
    context.setPathResolver(QgsPathResolver(target))
    registry = QgsProviderRegistry.instance()

    with zipfile.ZipFile(copy_path) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    qgs_name = next(name for name in entries if name.lower().endswith(".qgs"))
    document = QDomDocument()
    if not document.setContent(entries[qgs_name]):
        raise PackageError(tr("Impossible de lire la copie du projet."))

    relative = {}
    layers = document.elementsByTagName("maplayer")
    for index in range(layers.count()):
        element = layers.at(index).toElement()
        layer_id = _child(element, "id").text()
        if layer_id not in sources:
            continue
        provider, source = sources[layer_id]
        relative[layer_id] = registry.absoluteToRelativeUri(provider, source, context)
        _set_text(document, _child(element, "datasource"), relative[layer_id])
        provider_element = _child(element, "provider")
        if provider_element.text() != provider:
            _set_text(document, provider_element, provider)
        _drop_temporary_property(element)
    # L'arbre des couches garde aussi une copie de la source.
    nodes = document.elementsByTagName("layer-tree-layer")
    for index in range(nodes.count()):
        element = nodes.at(index).toElement()
        if element.attribute("id") in relative:
            element.setAttribute("source", relative[element.attribute("id")])
            element.setAttribute("providerKey", sources[element.attribute("id")][0])
    _use_relative_paths_xml(document)

    entries[qgs_name] = document.toByteArray().data()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)


def _drop_temporary_property(element) -> None:
    """Retire la marque « résultat temporaire » : la couche est enregistrée dans le paquet."""
    options = element.elementsByTagName("Option")
    for index in range(options.count() - 1, -1, -1):
        option = options.at(index).toElement()
        if option.attribute("name") == _TEMPORARY_PROPERTY:
            option.parentNode().removeChild(option)
    properties = element.elementsByTagName("property")   # anciens formats
    for index in range(properties.count() - 1, -1, -1):
        prop = properties.at(index).toElement()
        if prop.attribute("key") == _TEMPORARY_PROPERTY:
            prop.parentNode().removeChild(prop)


def _use_relative_paths_xml(document) -> None:
    """« Paths/Absolute = false » dans les propriétés du projet."""
    root = document.documentElement()
    properties = _child(root, "properties")
    if properties.isNull():
        properties = root.appendChild(document.createElement("properties")).toElement()
    paths = _child(properties, "Paths")
    if paths.isNull():
        paths = properties.appendChild(document.createElement("Paths")).toElement()
    absolute = _child(paths, "Absolute")
    if absolute.isNull():
        absolute = paths.appendChild(document.createElement("Absolute")).toElement()
    absolute.setAttribute("type", "bool")
    _set_text(document, absolute, "false")


def _zip_folder(folder: str) -> str:
    """Archive ZIP du dossier, à côté de lui ; retourne son chemin."""
    path = folder + ".zip"
    parent = os.path.dirname(folder)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for root, _dirs, files in os.walk(folder):
            for name in sorted(files):
                full = os.path.join(root, name)
                archive.write(full, os.path.relpath(full, parent))
    return path
