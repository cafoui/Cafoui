# CGIS — Cafoui Système d'Information Géographique

<p align="center"><img src="cafoui/resources/branding/cgis_logo_complet.png" alt="CGIS" width="480"></p>

**Le SIG intelligent, made in Bénin.**

CGIS (Cafoui Système d'Information Géographique) est un logiciel SIG de bureau, autonome et en français, construit sur le
moteur de QGIS (PyQGIS). Il est accompagné de **Kpanlingan**, un assistant IA
qui prépare des analyses à partir de demandes en langage naturel.

Auteur : Noël Précieux C. AMOUSSOU (Cafoui), géomaticien. Licence : GPL v3.

## Prérequis

- QGIS 3.40 LTR ou plus récent, avec ses bibliothèques Python.
  - Windows : installateur **OSGeo4W** ou installateur autonome « QGIS 3.x » (qgis.org).
  - Linux (Debian/Ubuntu) : paquets `python3-qgis` et `qgis-providers`.
- Versions vérifiées par la suite de tests : QGIS 3.34 et 3.40 (Qt 5), QGIS 4.4 (Qt 6).

## Lancer

- **Windows** : double-cliquez sur `lancer_cafoui.bat`. Il trouve QGIS
  (`C:\OSGeo4W` ou `C:\Program Files\QGIS 3.x`), prépare l'environnement et
  lance CGIS. Si QGIS est installé ailleurs, définissez d'abord `OSGEO4W_ROOT`.
  Depuis l'« OSGeo4W Shell », `python -m cafoui` marche aussi.
- **Linux** : `python3 -m cafoui`

### Si CGIS ne démarre pas

```bash
python -m cafoui --diagnostic        # Windows : lancer_cafoui.bat --diagnostic
```

Le diagnostic vérifie les versions (Python, QGIS, Qt, GDAL, PROJ, GEOS), les
formats de données, les géotraitements, les projections EPSG:32631 et 4326,
les données intégrées et les icônes, et propose une correction pour chaque
problème. Joignez son résultat à toute demande d'aide.

En cas d'erreur imprévue, CGIS ne se ferme pas : il affiche un message, avec
un bouton « Copier le rapport », et l'écrit dans son journal `cafoui.log`
(dossier des réglages, indiqué par le diagnostic).

## Kpanlingan (assistant IA, facultatif)

Kpanlingan utilise l'IA Claude d'Anthropic et demande donc Internet ; tout le
reste de CGIS fonctionne hors ligne.

1. Installez la bibliothèque : `python -m pip install anthropic`
   (sous Windows, depuis l'« OSGeo4W Shell »).
2. Donnez un accès à l'API, au choix :
   - `ant auth login` (connexion par le navigateur, sans clé à copier) ;
   - ou une clé API créée sur console.anthropic.com, à saisir dans
     **Kpanlingan → Réglages**. Elle est chiffrée dans la base
     d'authentification de QGIS, protégée par un mot de passe principal.
     La variable d'environnement `ANTHROPIC_API_KEY` marche aussi.

Kpanlingan propose un plan d'étapes et n'exécute rien sans votre clic. Seule la
description du projet est envoyée (noms des couches et des champs, types, nombres
d'entités), jamais les géométries ni les valeurs attributaires.

## Parler à Kpanlingan (voix hors ligne, facultatif)

**F2** (ou Kpanlingan → *Appuyer pour parler*) : dites un ordre en français,
puis faites une pause. La voix est reconnue **sur le PC, sans Internet**, et
Kpanlingan répond par écrit et à voix haute. Exemples : « Ouvre la couche des
communes », « Zoome sur Cotonou », « Fais un tampon de 500 mètres autour des
écoles », « Exporte la carte en PDF ». Avant de modifier ou de supprimer des
données, il demande « Tu confirmes ? ».

Installation, une seule fois (dans le Python de QGIS ; sous Windows, l'« OSGeo4W Shell ») :

```
python -m pip install vosk sounddevice piper-tts pyttsx3
python scripts/download_models.py          # Vosk (≈ 40 Mo) + voix Siwis (≈ 60 Mo)
python scripts/download_models.py --whisper  # facultatif : faster-whisper, plus précis
```

Au démarrage, Kpanlingan souhaite la bienvenue selon l'heure (« Bonjour »,
« Bon après-midi », « Bonsoir »), avec le prénom demandé au premier lancement.
Kpanlingan → *Préférences* : voix, accueil vocal, volume, vitesse, choix de la voix.

Les modèles vont dans `models/` (ignoré par Git) ou dans `CGIS_MODELS_DIR`.
Sans micro, bibliothèque ou modèle, CGIS fonctionne normalement et l'explique
d'un message.

## Langues

L'interface est écrite en français. Elle est traduite en **anglais** ; le
**fon** et le **yoruba** attendent leurs traducteurs. Les traductions sont dans
`cafoui/resources/i18n/cafoui_<langue>.ts` (anglais `en`, fon `fon`, yoruba `yo`) ;
elles s'ouvrent avec **Qt Linguist** (logiciel libre) ou un éditeur de texte.
Un texte non traduit reste en français : une traduction partielle est utilisable.

- Choisir la langue : bouton « FR » de la barre d'état (appliquée au prochain
  démarrage), ou `python -m cafoui --langue en` pour une seule fois.
- Après une modification de l'interface : `python tools/update_translations.py`
  ajoute les nouveaux textes aux fichiers, sans perdre les traductions faites.

## Tests

```bash
QT_QPA_PLATFORM=offscreen pytest
ruff check cafoui tests tools      # analyse statique (pip install ruff)
```

À chaque envoi sur GitHub, l'onglet **Actions** refait ces vérifications
avec QGIS 3.40 et 4.4 (fichier `.github/workflows/tests.yml`).

Pour essayer une autre version de QGIS sans toucher à celle du système,
un environnement conda-forge suffit, par exemple :
`micromamba create -p ./qgis44 -c conda-forge qgis=4.4 pytest`, puis
`micromamba run -p ./qgis44 python -m pytest`.

## Performances

`tools/benchmark.py` crée des bâtiments fictifs autour de Cotonou et mesure les
opérations courantes dans la vraie fenêtre de CGIS :

```bash
QT_QPA_PLATFORM=offscreen python tools/benchmark.py 10000 50000 200000
```

Mesures sur un poste de développement (QGIS 3.34). Comptez 3 à 5 fois plus sur un PC modeste :

| Opération | 50 000 entités | 200 000 entités |
|---|---|---|
| Ouvrir la couche | 0,02 s | 0,02 s |
| Dessiner la carte | 0,4 s | 1,5 s |
| Ouvrir / trier la table | 0,2 / 0,3 s | 0,8 / 0,9 s |
| Calculatrice (`$area`) | 0,9 s | 4,3 s |
| Défaire le calcul, abandonner les modifications | < 0,1 s | < 0,2 s |
| Tampon / intersection | 0,5 / 1,1 s | 2,0 / 4,8 s |
| Résumé par commune | 1,8 s | 7,9 s |
| Mise en page + PNG | 0,3 s | 0,9 s |

Mémoire : environ 200 Mo au démarrage, moins de 700 Mo avec 200 000 entités.

## Avancement

- [x] Module 1 : fenêtre principale (ruban, canevas, panneau Contenu, barre d'état)
- [x] Module 2 : affichage des données (fichiers, CSV XY, OpenStreetMap/XYZ/WMS, identification)
- [x] Module 3 : table attributaire (tri, filtre, sélection, session de modification, calculatrice)
- [x] Module 4 : géotraitements (tampon, intersection, découpe, union, fusion, reprojection, statistiques, export)
- [x] Module 5 : mise en page guidée (titre, légende, échelle, flèche du nord, cartouche ; export PDF et PNG)
- [x] Projets : ouvrir et enregistrer (.qgz, chemins relatifs au dossier du projet)
- [x] Module 6 : Kpanlingan (plan proposé en français, vérifié, puis exécuté étape par étape)
- [x] Module 7 : modules métiers
  - [x] 7a : limites communales (12 départements, 77 communes intégrés ; recherche de commune ; résumé par commune)
  - [x] 7b : foncier (parcelle par ses bornes, surface en ha a ca, gisements, fiche parcellaire PDF, chevauchements)
  - [x] 7c : risque d'inondation (zones inondables à partir d'un MNT et des cours d'eau ; éléments exposés)
- [x] Module 8 : finitions et diffusion
  - [x] 8a : icônes originales et ruban adapté aux écrans de portable
  - [x] 8b : lanceur Windows (`lancer_cafoui.bat`) et diagnostic d'installation
  - [x] 8c : traductions (anglais complet ; fichiers fon et yoruba prêts à traduire)
- [x] Module 9 : fiabilité et légèreté
  - [x] 9a : démarrage plus léger (numpy et GDAL chargés à l'usage)
  - [x] 9b : une erreur imprévue ne ferme plus CGIS (message, rapport, journal)
  - [x] 9c : onglet Aide (guide hors ligne F1, diagnostic, À propos)
- [x] Module 10 : compatibilité et contrôle qualité
  - [x] 10a : analyse statique (ruff)
  - [x] 10b : QGIS 3.40 LTR et QGIS 4 (Qt 6) vérifiés
  - [x] 10c : intégration continue (GitHub Actions : ruff, puis tests sous QGIS 3.40 et 4.4)
- [x] Module 11 : gros volumes sur PC modestes
  - [x] 11a : banc d'essai (`tools/benchmark.py`, jusqu'à 200 000 entités)
  - [x] 11b : goulots corrigés (abandon et Ctrl+Z instantanés, intersection et résumé par commune accélérés)
  - [x] 11c : garde-fous dans les tests
- [x] Module 12 : édition des géométries (numérisation)
  - [x] 12a : nouvelle couche vide (points, lignes, polygones ; GeoPackage)
  - [x] 12b : dessiner une entité, puis saisir ses attributs dans un formulaire
  - [x] 12c : modifier (sommets, déplacement, suppression) ; Défaire / Refaire sur la carte
  - [x] 12d : accrochage aux sommets et aux bords (barre d'état, enregistré avec le projet)
- [x] Module 13 : symbologie et étiquettes
  - [x] 13a : symbole unique, catégories, classes (Jenks, quantiles, intervalles égaux), étiquettes, dégradé raster
  - [x] 13b : dialogue « Symbologie » (double-clic sur une couche ; Appliquer / Annuler)
  - [x] 13c : styles enregistrés dans le projet et repris par la légende
- [x] Module 14 : Kpanlingan plus complet, carroyage, styles réutilisables
  - [x] 14a : Kpanlingan applique symbologie et étiquettes (opérations style et labels)
  - [x] 14b : carroyage dans la mise en page (mètres en UTM, degrés et minutes en EPSG:4326)
  - [x] 14c : styles réutilisables (fichiers .qml : enregistrer, charger, vérifier)
- [x] Module 15 : données de terrain et mesures
  - [x] 15a : import GPS (GPX : points et traces) et Google Earth (KML, KMZ)
  - [x] 15b : aller à des coordonnées ; conversion UTM 31N ↔ degrés décimaux ↔ degrés-minutes-secondes
  - [x] 15c : mesures de distance et de surface sur la carte (terrain et plan UTM 31N, sans créer de couche)
- [x] Module 16 : relief et MNT
  - [x] 16a : courbes de niveau (maîtresses cotées), pentes (% ou degrés), ombrage
  - [x] 16b : profil en long (ligne tracée, dénivelés, survol relié à la carte, export PNG et CSV)
  - [x] 16c : Kpanlingan trace courbes, pentes et ombrage (« courbes de niveau tous les 5 m »)
- [x] Module 17 : tables et relations spatiales
  - [x] 17a : jointure d'un tableau CSV, Excel ou ODS (sans souci des accents, bilan des correspondances)
  - [x] 17b : sélection par localisation (intersecte, dans, à moins de… m, hors de), aussi via Kpanlingan
  - [x] 17c : export GPX (points et traces) et KML pour le terrain
- [x] Module 18 : imprimer et partager
  - [x] 18a : atlas (une page par entité : PDF multipage ou une image par page, échelle arrondie)
  - [x] 18b : paquet du projet (projet + données + couches temporaires, chemins relatifs, ZIP)
  - [x] 18c : registre des parcelles (Excel, CSV) et toutes les fiches dans un seul PDF
- [x] Module 19 : qualité des données
  - [x] 19a : géométries invalides (raison et lieu), vides, en double ; réparation dans une copie
  - [x] 19b : chevauchements et trous entre polygones voisins (seuil réglable)
  - [x] 19c : dialogue « Vérifier la couche » (zoom sur chaque anomalie) et Kpanlingan (check_layer, repair)
- [x] Module 20 : rasters et imagerie (onglet Imagerie)
  - [x] 20a : statistiques zonales (moyenne, min, max, somme, écart-type, cellules, majorité)
  - [x] 20b : calculatrice raster, NDVI (Sentinel-2, Landsat), reclassification
  - [x] 20c : découpe d'un raster par polygones ou par commune du Bénin
  - [x] 20d : Kpanlingan (zonal_statistics, clip_raster)
- [x] Module 21 : hydrologie (onglet Imagerie, groupe Hydrologie)
  - [x] 21a : comblement des cuvettes, sens D8, accumulation ; cours d'eau (ordre de Strahler) ; bassins versants ; exposition des versants
  - [x] 21b : dialogue « Hydrologie » (exutoires cliqués sur la carte ou couche de points, calcul en arrière-plan)
  - [x] 21c : Kpanlingan (streams, watershed, aspect ; flood_zones avec method "flow")
  - [x] 21d : zones inondables « en suivant l'écoulement » (méthode HAND)
- [x] Module 22 : accessibilité et réseaux routiers (onglet Analyse, bouton « Accès »)
  - [x] 22a : réseau routier (distance ou temps, vitesses OSM), plus court chemin, zones desservies, service le plus proche
  - [x] 22b : dialogue « Accessibilité » (départ et arrivée cliqués sur la carte, tableau par service)
  - [x] 22c : Kpanlingan (service_areas, nearest_service)
- [x] Module 23 : OpenStreetMap hors ligne (onglet Insérer, bouton « OpenStreetMap »)
  - [x] 23a : lecture d'un extrait .osm.pbf en un seul passage, thèmes, zone (commune, emprise, polygones), GeoPackage UTM 31N
  - [x] 23b : dialogue « OpenStreetMap hors ligne » (lecture en arrière-plan, annulation)
  - [x] 23c : Kpanlingan (osm_extract)
- [x] Tâche A : nom CGIS, logo et écran de démarrage
- [x] Tâche B : Kpanlingan à la voix, hors ligne (F2, Vosk / faster-whisper, Piper / pyttsx3)
- [x] Tâche C : accueil selon l'heure, prénom, Préférences de la voix

### Risque d'inondation : méthode et limites

Analyse → Zones inondables. Pour chaque cellule du modèle numérique de terrain
(MNT), CGIS calcule sa **hauteur au-dessus de l'eau la plus proche** (cours
d'eau ou plan d'eau, jusqu'à 5 km par défaut), puis la classe : moins de 1 m
« Très élevé », 1 à 3 m « Élevé », 3 à 5 m « Modéré », au-delà « Faible »
(seuils réglables). C'est une version simplifiée de la méthode HAND
(*Height Above Nearest Drainage*). L'onglet « Éléments exposés » donne la classe
de risque de chaque école, parcelle ou route.

Avec la méthode « Suivre l'écoulement » (module 21), la hauteur est mesurée
au-dessus du cours d'eau où l'eau arrive réellement en suivant la pente (sens
D8, cuvettes comblées) : c'est la méthode HAND proprement dite.

Cette carte est **indicative** : elle ignore les débits, les digues et les
ouvrages ; la méthode par défaut ignore aussi le sens réel de l'écoulement. Elle aide à repérer les secteurs à
étudier ; elle ne remplace ni un plan de prévention des risques ni une étude
hydraulique. Pour un MNT libre du Bénin : SRTM 30 m ou Copernicus GLO-30.

### Hydrologie : méthode et limites

Imagerie → Cours d'eau / Bassins versants. Les cuvettes du MNT sont comblées
(algorithme « Priority-Flood + ε » de R. Barnes, C. Lehman et D. Mulla, 2014,
publié librement), puis chaque cellule envoie son eau vers la voisine la plus
basse parmi ses 8 voisines (méthode D8, codes dans le même ordre que TauDEM).
La surface drainée donne le réseau (seuil réglable, ordre de Strahler) et les
bassins versants. Tout est écrit avec numpy, sans dépendance de plus ; les
boucles sont en Python, d'où une limite de 6 millions de cellules (une commune
en SRTM 30 m tient largement).

Limites : la méthode D8 trace des écoulements en escalier sur les plaines très
plates (delta de l'Ouémé, littoral) ; un MNT de surface comme SRTM inclut les
bâtiments et la végétation, et les ponts y font barrage. Vérifiez le réseau
calculé avec les cours d'eau connus.

### Accessibilité : méthode et limites

Analyse → Accès. La couche de routes devient un graphe avec le module
d'analyse de réseau de QGIS (`qgis.analysis`) : un nœud à chaque sommet partagé,
une arête par segment, de coût « longueur » ou « durée » (longueur ÷ vitesse).
Les plus courts chemins sont calculés par l'algorithme de Dijkstra, écrit en
Python avec `heapq`, depuis tous les services à la fois : un seul parcours suffit
pour trouver le service le plus proche de chaque localité. Les zones desservies
sont des bandes autour des morceaux de route atteints sous chaque seuil.

Les vitesses tirées du type de route OpenStreetMap sont **indicatives**
(ex. `primary` 70 km/h, `track` 20 km/h) : mettez un champ de vitesse si vous
connaissez l'état réel des pistes, surtout en saison des pluies. Les sens
uniques, les interdictions de tourner, les bacs et les ponts coupés sont
ignorés ; deux routes ne se rejoignent que si elles partagent un sommet.
Les calculs se font en UTM 31N, quelle que soit la projection de la couche.

### OpenStreetMap hors ligne : méthode et limites

Insérer → OpenStreetMap. Téléchargez une fois l'extrait du Bénin
(`benin-latest.osm.pbf`, sur download.geofabrik.de) : ensuite
tout se fait sans Internet. Le fichier est lu par le pilote « OSM » de GDAL en un
seul passage, avec une configuration propre à CGIS
(`cafoui/resources/osm/osmconf.ini`) qui ne garde que les étiquettes utiles.
Mesure sur un fichier synthétique de 150 000 objets : 5,6 s et 300 Mo de
mémoire ; une commune se lit bien plus vite que tout le pays.

Limites : les relations multilignes (grandes rivières découpées en morceaux)
ne sont pas reconstruites, seuls leurs morceaux de ligne le sont ; un objet qui
touche la zone est gardé entier ; la qualité dépend de la cartographie OSM,
très inégale entre Cotonou et les communes rurales. Données © les
contributeurs d'OpenStreetMap, licence ODbL : citez-les sur vos cartes.

Les icônes (`cafoui/resources/icons/`) sont des dessins originaux de CGIS,
sous GPL v3, générés par `tools/build_icons.py` : pour changer une couleur ou
un dessin, modifier ce script puis le relancer.

## Données intégrées

Les limites des départements et des communes du Bénin
(`cafoui/resources/data/benin_limites.gpkg`) proviennent de
[geoBoundaries](https://www.geoboundaries.org) (Runfola et al., 2020,
*PLoS ONE* 15(4): e0231866), qui les diffuse sous licence CC BY 4.0 ;
la source des communes (Map Maker Ltd., Stanford EarthWorks) est du domaine public.
Les noms ont été corrigés (accents, orthographe officielle) et les départements
reconstruits par fusion des communes : voir `tools/build_benin_data.py`.
Ces limites sont indicatives et n'ont aucune valeur juridique.
