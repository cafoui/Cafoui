# Cafoui — Le SIG intelligent, made in Bénin

Cafoui est un logiciel SIG de bureau, autonome et en français, construit sur le
moteur de QGIS (PyQGIS). Il sera accompagné de **Kpanlingan**, un assistant IA
qui exécute des analyses à partir de demandes en langage naturel.

Auteur : Noël Précieux C. AMOUSSOU (Cafoui), géomaticien. Licence : GPL v3.

## Prérequis

- QGIS 3.40 LTR ou plus récent, avec ses bibliothèques Python.
  - Windows : installateur **OSGeo4W**. Lancez Cafoui depuis l'« OSGeo4W Shell »,
    qui définit `QGIS_PREFIX_PATH`, `PYTHONPATH` et `PATH`.
  - Linux (Debian/Ubuntu) : paquets `python3-qgis` et `qgis-providers`.

## Lancer

```bash
python -m cafoui
```

## Tests

```bash
QT_QPA_PLATFORM=offscreen pytest
```

## Avancement

- [x] Module 1 : fenêtre principale (ruban, canevas, panneau Contenu, barre d'état)
- [x] Module 2 : affichage des données (fichiers, CSV XY, OpenStreetMap/XYZ/WMS, identification)
- [x] Module 3 : table attributaire (tri, filtre, sélection, session de modification, calculatrice)
- [x] Module 4 : géotraitements (tampon, intersection, découpe, union, fusion, reprojection, statistiques, export)
- [x] Module 5 : mise en page guidée (titre, légende, échelle, flèche du nord, cartouche ; export PDF et PNG)
- [x] Projets : ouvrir et enregistrer (.qgz, chemins relatifs au dossier du projet)
- [ ] Module 6 : Kpanlingan
- [ ] Module 7 : modules métiers

Les icônes affichées pour l'instant proviennent du thème par défaut de QGIS
(GPL, © contributeurs QGIS). Elles seront remplacées par des icônes originales
dans `cafoui/resources/icons/`.
