# CGIS — Cafoui Système d'Information Géographique

Le SIG intelligent, made in Bénin. (Nom affiché : CGIS ; le paquet Python reste `cafoui`.)

## Vision
CGIS (Cafoui Système d'Information Géographique) est un logiciel SIG de bureau, autonome, en français, conçu au Bénin.
Objectif : offrir l'ergonomie d'un SIG professionnel (type ArcGIS Pro) et y ajouter
un assistant IA, **Kpanlingan**, qui exécute des analyses à partir de demandes en langage naturel.
Auteur : Noël Précieux C. AMOUSSOU (Cafoui), géomaticien.

## Stratégie technique : architecture hybride
- **Interface** : application Python + **PySide6 / PyQt (via qgis.PyQt)**, avec un ruban à onglets,
  un panneau « Contenu » (couches), un panneau « Géotraitement » et une barre d'état.
- **Moteur SIG** : **PyQGIS** utilisé en application autonome (`QgsApplication`), sans l'interface de QGIS.
  Rendu, projections, formats et traitements passent par l'API QGIS, GDAL/OGR, PROJ et GEOS.
- **Licence** : GPL v3 (compatible avec QGIS, qui est sous « GPL v2 ou ultérieure »).

## Règles impératives
1. **Interface 100 % en français.** Tous les textes visibles passent par `self.tr()` pour une traduction ultérieure (fon, yoruba, anglais).
2. **Ne jamais copier ArcGIS** : ni son code, ni ses icônes, ni ses noms de marque, ni sa documentation.
   On peut s'inspirer de ses fonctionnalités et de son ergonomie générale, sans plus.
3. On peut étudier et réutiliser le code de QGIS, en respectant la GPL et en citant les sources.
4. **Hors ligne d'abord** : aucune fonction de base ne doit exiger Internet. Seul l'assistant IA peut l'utiliser, et son absence doit être gérée proprement.
5. **PC modestes** : il faut viser une faible consommation de mémoire et un démarrage rapide.
6. **SCR par défaut** : EPSG:32631 (WGS 84 / UTM zone 31N). EPSG:4326 doit aussi être pris en charge.
7. Avancer **module par module**. Chaque module est testé avant de passer au suivant.
8. Écrire le code en anglais (noms de variables, de fonctions et de classes), mais les commentaires et docstrings en français.

## Structure du projet
```
cafoui/
├── CLAUDE.md
├── README.md
├── LICENSE                 # GPL v3
├── pyproject.toml
├── cafoui/
│   ├── __main__.py         # point d'entrée : python -m cafoui
│   ├── app.py              # initialisation de QgsApplication
│   ├── ui/
│   │   ├── main_window.py  # fenêtre principale + ruban
│   │   ├── ribbon.py
│   │   ├── layers_panel.py
│   │   └── attribute_table.py
│   ├── core/               # logique SIG indépendante de l'interface
│   │   ├── project.py
│   │   ├── layers.py
│   │   └── geoprocessing.py
│   ├── layout/             # mise en page et export de cartes
│   ├── assistant/          # Kpanlingan : agent IA
│   └── resources/          # icônes originales, styles, données du Bénin
└── tests/                  # pytest ; le cœur doit être testable sans affichage
```

## Feuille de route (dans l'ordre)
1. **Fenêtre principale** : ruban (Carte, Insérer, Analyse, Édition, Mise en page, Kpanlingan), canevas de carte, panneau Contenu, barre d'état (coordonnées, échelle, SCR).
2. **Affichage des données** : shapefile, GeoPackage, GeoJSON, GeoTIFF, CSV XY, WMS/XYZ ; zoom, déplacement, identification.
3. **Table attributaire** : affichage, tri, filtre, sélection, édition, calculatrice de champs.
4. **Géotraitements** : tampon, intersection, découpe, union, fusion, reprojection, statistiques (via le framework Processing de QGIS).
5. **Mise en page** : titre, légende, échelle, flèche du nord ; export en PDF et PNG.
6. **Kpanlingan** : assistant IA qui traduit une demande en français en suite d'opérations Cafoui, et montre chaque étape avant de l'exécuter.
7. **Modules métiers** : risque d'inondation, foncier, limites communales.
8. **Nom et logo (tâche A)** : le logiciel s'appelle « CGIS — Cafoui Système d'Information Géographique », slogan « Le SIG intelligent, made in Bénin ».
   Nom affiché partout (titre de fenêtre, À propos, README, CLAUDE.md), nom du paquet Python inchangé (`cafoui`).
   Logos de `branding/` (logo.svg : icône ; CGIS logo.png : symbole 1024 px ; CGIS logo complet.png : démarrage et À propos) copiés dans les ressources.
   Écran de démarrage (QSplashScreen) : logo complet, version, barre de chargement.
9. **Assistant vocal (tâche B)** : Kpanlingan parle et reçoit des ordres à la voix, en français, sans Internet.
   Reconnaissance : Vosk (vosk-model-small-fr), faster-whisper en option. Synthèse : Piper (fr_FR-siwis-medium), pyttsx3 en secours. Micro : sounddevice.
   Bouton « Appuyer pour parler » dans le ruban et raccourci F2 ; pas d'écoute permanente. La voix devient du texte, envoyé au même moteur que l'assistant écrit ;
   réponse à voix haute et par écrit. Confirmation (« Tu confirmes ? ») avant toute action qui modifie ou supprime des données.
   Modèles hors de Git : `scripts/download_models.py` les télécharge (.gitignore). Sans micro ni modèles : message clair, aucun plantage.
10. **Accueil au démarrage (tâche C)** : après l'écran de démarrage, bienvenue à voix haute et par écrit selon l'heure (Bonjour 5 h–12 h, Bon après-midi 12 h–18 h, Bonsoir après 18 h),
   avec le prénom demandé au premier lancement (QSettings). Préférences : voix, accueil vocal, volume, vitesse, choix de la voix.

## Commandes
- Lancer : `python -m cafoui`
- Tests : `pytest` (exécutés avec `QT_QPA_PLATFORM=offscreen`)
- Prérequis : QGIS 3.40 LTR ou version plus récente, avec ses bibliothèques Python (sous Windows, l'installateur OSGeo4W).

## Méthode de travail attendue de Claude
- Proposer un plan court avant chaque module, puis coder.
- Faire de petits commits clairs, en français.
- Écrire des tests pour la logique de `core/`.
- Expliquer simplement les choix techniques : l'auteur maîtrise Python et la géomatique, mais il débute avec Qt et PyQGIS.
