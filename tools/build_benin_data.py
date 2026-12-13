"""Fabrique ``cafoui/resources/data/benin_limites.gpkg`` (outil de développement).

Source : geoBoundaries, Bénin, niveau ADM2 (77 communes), fichier
``geoBoundaries-BEN-ADM2.geojson``. Données du domaine public (Map Maker Ltd.,
Stanford EarthWorks), diffusées par geoBoundaries (www.geoboundaries.org,
CC BY 4.0, citation demandée). Le niveau ADM1 de geoBoundaries sert seulement
à vérifier le département de chaque commune.

Le script :
1. corrige les noms (accents, orthographe officielle) avec la table ``COMMUNES`` ;
2. reprojette en EPSG:32631 ;
3. vérifie, par la géométrie, le département de chaque commune ;
4. construit les 12 départements par fusion des communes : les limites des deux
   couches coïncident donc exactement.

Usage :
    python tools/build_benin_data.py ADM2.geojson ADM1.geojson
"""

import os
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Départements : nom officiel → code ISO 3166-2.
DEPARTMENTS = {
    "Alibori": "BJ-AL", "Atacora": "BJ-AK", "Atlantique": "BJ-AQ", "Borgou": "BJ-BO",
    "Collines": "BJ-CO", "Couffo": "BJ-KO", "Donga": "BJ-DO", "Littoral": "BJ-LI",
    "Mono": "BJ-MO", "Ouémé": "BJ-OU", "Plateau": "BJ-PL", "Zou": "BJ-ZO",
}

# Communes : nom dans la source → (nom officiel, département).
COMMUNES = {
    # Alibori
    "Banikoara": ("Banikoara", "Alibori"), "Gogounou": ("Gogounou", "Alibori"),
    "Kandi": ("Kandi", "Alibori"), "Karimama": ("Karimama", "Alibori"),
    "Malanville": ("Malanville", "Alibori"), "Segbana": ("Ségbana", "Alibori"),
    # Atacora
    "Boukombe": ("Boukoumbé", "Atacora"), "Kobli": ("Cobly", "Atacora"),
    "Kerou": ("Kérou", "Atacora"), "Kouande": ("Kouandé", "Atacora"),
    "Materi": ("Matéri", "Atacora"), "Natitingou": ("Natitingou", "Atacora"),
    "Pehunco": ("Péhunco", "Atacora"), "Tanguieta": ("Tanguiéta", "Atacora"),
    "Toucountouna": ("Toucountouna", "Atacora"),
    # Atlantique
    "Abomey-Calavi": ("Abomey-Calavi", "Atlantique"), "Allada": ("Allada", "Atlantique"),
    "Kpomasse": ("Kpomassè", "Atlantique"), "Ouidah": ("Ouidah", "Atlantique"),
    "So-Ava": ("Sô-Ava", "Atlantique"), "Toffo": ("Toffo", "Atlantique"),
    "Tori-Bossito": ("Tori-Bossito", "Atlantique"), "Ze": ("Zè", "Atlantique"),
    # Borgou
    "Bembereke": ("Bembèrèkè", "Borgou"), "Kalale": ("Kalalé", "Borgou"),
    "N'dali": ("N'Dali", "Borgou"), "Nikki": ("Nikki", "Borgou"),
    "Parakou": ("Parakou", "Borgou"), "Perere": ("Pèrèrè", "Borgou"),
    "Sinende": ("Sinendé", "Borgou"), "Tchaourou": ("Tchaourou", "Borgou"),
    # Collines
    "Bante": ("Bantè", "Collines"), "Dassa-Zoume": ("Dassa-Zoumè", "Collines"),
    "Glazoue": ("Glazoué", "Collines"), "Ouesse": ("Ouèssè", "Collines"),
    "Savalou": ("Savalou", "Collines"), "Save": ("Savè", "Collines"),
    # Couffo
    "Aplahoue": ("Aplahoué", "Couffo"), "Djakotomey": ("Djakotomey", "Couffo"),
    "Dogbo": ("Dogbo", "Couffo"), "Klouekanme": ("Klouékanmè", "Couffo"),
    "Lalo": ("Lalo", "Couffo"), "Toviklin": ("Toviklin", "Couffo"),
    # Donga
    "Bassila": ("Bassila", "Donga"), "Copargo": ("Copargo", "Donga"),
    "Djougou": ("Djougou", "Donga"), "Ouake": ("Ouaké", "Donga"),
    # Littoral
    "Cotonou": ("Cotonou", "Littoral"),
    # Mono
    "Athieme": ("Athiémé", "Mono"), "Bopa": ("Bopa", "Mono"), "Come": ("Comè", "Mono"),
    "Grand-Popo": ("Grand-Popo", "Mono"), "Houeyogbe": ("Houéyogbé", "Mono"),
    "Lokossa": ("Lokossa", "Mono"),
    # Ouémé
    "Adjarra": ("Adjarra", "Ouémé"), "Adjohoun": ("Adjohoun", "Ouémé"),
    "Aguegues": ("Aguégués", "Ouémé"), "Akpo-Misserete": ("Akpro-Missérété", "Ouémé"),
    "Avrankou": ("Avrankou", "Ouémé"), "Bonou": ("Bonou", "Ouémé"),
    "Dangbo": ("Dangbo", "Ouémé"), "Porto-Novo": ("Porto-Novo", "Ouémé"),
    "Seme-Kpodji": ("Sèmè-Podji", "Ouémé"),
    # Plateau
    "Adja-Ouere": ("Adja-Ouèrè", "Plateau"), "Ifangni": ("Ifangni", "Plateau"),
    "Ketou": ("Kétou", "Plateau"), "Pobe": ("Pobè", "Plateau"),
    "Sakete": ("Sakété", "Plateau"),
    # Zou
    "Abomey": ("Abomey", "Zou"), "Agbangnizoun": ("Agbangnizoun", "Zou"),
    "Bohicon": ("Bohicon", "Zou"), "Cove": ("Covè", "Zou"), "Djidja": ("Djidja", "Zou"),
    "Ouinhi": ("Ouinhi", "Zou"), "Za-Kpota": ("Za-Kpota", "Zou"),
    "Zagnanado": ("Zagnanado", "Zou"), "Zogbodomey": ("Zogbodomey", "Zou"),
}

# Noms des départements dans le niveau ADM1 de geoBoundaries (pour la vérification).
SOURCE_DEPARTMENTS = {"Atakora": "Atacora", "Atlanique": "Atlantique", "Kouffo": "Couffo",
                      "Oueme": "Ouémé"}


def _plain(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text)
                   if unicodedata.category(c) != "Mn")


def build(adm2_path: str, adm1_path: str, output: str) -> None:
    from qgis.core import (
        QgsCoordinateReferenceSystem,
        QgsCoordinateTransform,
        QgsFeature,
        QgsField,
        QgsGeometry,
        QgsProject,
        QgsVectorFileWriter,
        QgsVectorLayer,
    )
    from qgis.PyQt.QtCore import QVariant

    from cafoui.core.benin import COMMUNES_LAYER, DEPARTMENTS_LAYER

    target = QgsCoordinateReferenceSystem("EPSG:32631")
    adm2 = QgsVectorLayer(adm2_path, "adm2", "ogr")
    adm1 = QgsVectorLayer(adm1_path, "adm1", "ogr")
    assert adm2.isValid() and adm1.isValid()
    transform = QgsCoordinateTransform(adm2.crs(), target, QgsProject.instance())
    transform1 = QgsCoordinateTransform(adm1.crs(), target, QgsProject.instance())
    departments_check = []
    for feature in adm1.getFeatures():
        geometry = QgsGeometry(feature.geometry())
        geometry.transform(transform1)
        name = SOURCE_DEPARTMENTS.get(feature["shapeName"], feature["shapeName"])
        departments_check.append((name, geometry))

    communes = QgsVectorLayer("MultiPolygon?crs=EPSG:32631", COMMUNES_LAYER, "memory")
    communes.dataProvider().addAttributes([
        QgsField("nom", QVariant.String), QgsField("departement", QVariant.String),
        QgsField("nom_source", QVariant.String)])
    communes.updateFields()
    seen = set()
    geometries_by_department = {name: [] for name in DEPARTMENTS}
    for feature in adm2.getFeatures():
        source_name = feature["shapeName"]
        name, department = COMMUNES[source_name]
        seen.add(source_name)
        geometry = QgsGeometry(feature.geometry())
        geometry.transform(transform)
        geometry = geometry.makeValid()
        point = geometry.pointOnSurface()
        found = [n for n, g in departments_check if g.contains(point)]
        if found != [department]:
            print(f"Attention : {name} est dans {found} d'après ADM1 (table : {department})")
        out = QgsFeature(communes.fields())
        out.setGeometry(geometry)
        out.setAttributes([name, department, source_name])
        communes.dataProvider().addFeature(out)
        geometries_by_department[department].append(geometry)
    missing = set(COMMUNES) - seen
    assert not missing, missing

    departments = QgsVectorLayer("MultiPolygon?crs=EPSG:32631", DEPARTMENTS_LAYER, "memory")
    departments.dataProvider().addAttributes([QgsField("nom", QVariant.String),
                                              QgsField("code_iso", QVariant.String)])
    departments.updateFields()
    for name, code in DEPARTMENTS.items():
        out = QgsFeature(departments.fields())
        merged = QgsGeometry.unaryUnion(geometries_by_department[name])
        out.setGeometry(merged)
        out.setAttributes([name, code])
        departments.dataProvider().addFeature(out)

    if os.path.exists(output):
        os.remove(output)
    for index, layer in enumerate((departments, communes)):
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = "GPKG"
        options.layerName = layer.name()
        options.layerOptions = [f"DESCRIPTION=Bénin, {layer.name()} (source : geoBoundaries)"]
        if index:
            options.actionOnExistingFile = QgsVectorFileWriter.CreateOrOverwriteLayer
        error = QgsVectorFileWriter.writeAsVectorFormatV3(
            layer, output, QgsProject.instance().transformContext(), options)
        assert error[0] == QgsVectorFileWriter.NoError, error
    print(f"{output} : {departments.featureCount()} départements, "
          f"{communes.featureCount()} communes, {os.path.getsize(output) // 1024} Ko")


if __name__ == "__main__":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from qgis.core import QgsApplication

    app = QgsApplication([], False)
    app.initQgis()
    from cafoui.resources import resource_path

    build(sys.argv[1], sys.argv[2], resource_path("data", "benin_limites.gpkg"))
