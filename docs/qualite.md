# Tableau de bord qualité

Chiffres de l'analyse du corpus de symbologies réelles (`docs/corpus.md`), gardés à chaque version
par `outils/entrainement/qualite.py`. Un aller-retour « instable » est un fichier dont le modèle ne
revient pas identique sans raison connue. Entre parenthèses : la variation depuis la version
précédente, suivie de « ! » quand elle va dans le mauvais sens. Le nombre de fichiers change quand
le corpus s'agrandit : comparer surtout les proportions.

## ArcGIS (.lyrx → .qlr → .lyrx)

| Version | Date | Fichiers | Sans perte | Erreurs internes | Instables | Pertes | Avertissements |
|---|---|---|---|---|---|---|---|
| 1.15.0 | 2026-12-27 | 678 | 545 (+98) (80 %) | 0 | 0 | 161 (-210) | 633 (+29 !) |
| 1.14.0 | 2026-12-26 | 678 | 447 (-7 !) (66 %) | 0 | 0 | 371 (+9 !) | 604 (-35) |
| 1.13.1 | 2026-12-15 | 678 (+63) | 454 (+61) (67 %) | 0 | 0 | 362 (+2 !) | 639 (+25 !) |
| 1.13.0 | 2026-12-15 | 615 | 393 (-6 !) (64 %) | 0 | 0 | 360 (+18 !) | 614 |
| 1.12.0 | 2026-12-15 | 615 | 399 (65 %) | 0 | 0 | 342 | 614 (-1) |
| 1.11.1 | 2026-12-12 | 615 | 399 (65 %) | 0 | 0 | 342 | 615 |
| 1.11.0 | 2026-12-12 | 615 (+422) | 399 (+236) (65 %) | 0 | 0 | 342 (+293 !) | 615 (+246 !) |
| 1.10.4 | 2026-12-04 | 193 | 163 (84 %) | 0 | 0 | 49 | 369 |

## QGIS (.qml / .qlr → .lyrx → .qlr)

| Version | Date | Fichiers | Sans perte | Erreurs internes | Instables | Pertes | Avertissements |
|---|---|---|---|---|---|---|---|
| 1.15.0 | 2026-12-27 | 715 | 567 (+7) (80 %) | 0 | 0 | 651 (-6) | 999 (-327) |
| 1.14.0 | 2026-12-26 | 715 | 560 (+19) (79 %) | 0 | 0 | 657 (+385 !) | 1326 (+15 !) |
| 1.13.1 | 2026-12-15 | 715 (+43) | 541 (+43) (76 %) | 0 | 0 | 272 | 1311 (+18 !) |
| 1.13.0 | 2026-12-15 | 672 | 498 (+6) (74 %) | 0 | 0 | 272 (-6) | 1293 |
| 1.12.0 | 2026-12-15 | 672 | 492 (+48) (74 %) | 0 | 0 | 278 (+34 !) | 1293 (+171 !) |
| 1.11.1 | 2026-12-12 | 672 | 444 (68 %) | 0 | 0 | 244 | 1122 |
| 1.11.0 | 2026-12-12 | 672 (+467) | 444 (+300) (68 %) | 0 | 0 | 244 (+170 !) | 1122 (+741 !) |
| 1.10.4 | 2026-12-04 | 205 | 144 (70 %) | 0 | 0 | 74 | 381 |

## Ce qui a changé depuis la 1.14.0

### ArcGIS (.lyrx → .qlr → .lyrx)

| Avant | Après | Perte (fichiers concernés) |
|---|---|---|
| 109 | 0 | Aucune couche d'entités vectorielles trouvée dans le fichier. |
| 109 | 8 | Type de couche « … » non pris en charge (…). |
| 23 | 0 | Connexion de données « … » non prise en charge : source à reconnecter dans QGIS. |
| 21 | 4 | Type de source ArcGIS « … » inconnu : source à reconnecter. |
| 21 | 8 | Propriété « … » du symbole reliée à une expression dans ArcGIS Pro (…) : non convertie, la valeur fixe est gardée. |
| 18 | 7 | Variable visuelle « … » non convertie. |
| 14 | 7 | Propriété « … » du symbole reliée à une expression dans ArcGIS Pro : non convertie (…), la valeur fixe est gardée. |
| 4 | 0 | Filtres d'affichage : non converti. |
| 5 | 1 | Méthode de rendu « … » non prise en charge. |
| 0 | 1 | Carte de chaleur : densité maximale fixée à la main non reprise, elle est calculée à l'écran. |
| 0 | 1 | Couleur des « … » du raster non convertie : ces pixels sont transparents dans QGIS. |
| 0 | 1 | Raster calculé par une fonction d'ArcGIS Pro (…) : source à reconnecter dans QGIS. |
| 0 | 1 | Base de fichier que QGIS ne lit pas (…) : source à reconnecter. Jeu de données : « … ». |
| 0 | 3 | Variable visuelle « … » non convertie (…). |
| 0 | 3 | Jointure avec la table « … » non convertie : la couche lit la table principale seule. Refaire la jointure dans QGIS (…) ; une symbologie sur un champ joint ne s'…'après. |
| 0 | 4 | Classes du raster sur le champ « … » de sa table : QGIS ne classe que sur la valeur des pixels. Couleurs et libellés gardés avec des valeurs provisoires (…). |
| 0 | 5 | Données en mémoire d'ArcGIS Pro (…) : rien à relier. Exporter « … » dans un fichier avec ArcGIS Pro, puis convertir de nouveau. |
| 0 | 8 | Aucune couche convertible trouvée dans le fichier. |
| 0 | 26 | Source du raster absente du fichier ou non prise en charge : à reconnecter dans QGIS. |
| 0 | 26 | Base de données « … » non prise en charge : source à reconnecter dans le logiciel cible. Jeu de données : « … ». |

### QGIS (.qml / .qlr → .lyrx → .qlr)

| Avant | Après | Perte (fichiers concernés) |
|---|---|---|
| 23 | 0 | Méthode de rendu QGIS « … » non prise en charge. |
| 24 | 13 | Couche de symbole QGIS « … » non convertie. |
| 15 | 7 | Méthode de rendu QGIS « … » non prise en charge : seul le premier symbole est repris. |
| 9 | 6 | Propriété « … » définie par les données dans QGIS (project_color(…)) : non convertie (…), la valeur fixe est gardée. |
| 2 | 0 | Propriété « … » définie par les données dans QGIS (CASE WHEN '…' IN (…) THEN '…' ELSE '…' END) : non convertie (…), la valeur fixe est gardée. |
| 1 | 0 | Propriété « … » définie par les données dans QGIS ('…'*N/(…)) : non convertie (…), la valeur fixe est gardée. |
| 1 | 0 | Propriété « … » définie par les données dans QGIS (color_rgba(rand(…), rand(…), rand(…), N)) : non convertie, la valeur fixe est gardée. |
| 4 | 3 | Pas de rendu (…) dans la couche. |
| 2 | 1 | Propriété « … » définie par les données dans QGIS (if(…)) : non convertie (…), la valeur fixe est gardée. |
| 1 | 0 | Propriété « … » définie par les données dans QGIS (coalesce(N * (…),N)) : non convertie (…), la valeur fixe est gardée. |
| 1 | 0 | Propriété « … » définie par les données dans QGIS (toreal(…) / N) : non convertie (…), la valeur fixe est gardée. |
| 1 | 0 | Propriété « … » définie par les données dans QGIS (set_color_part( project_color(…), '…','…')) : non convertie (…), la valeur fixe est gardée. |
| 1 | 0 | Propriété « … » définie par les données dans QGIS (lighter(project_color(…),N)) : non convertie (…), la valeur fixe est gardée. |
| 0 | 1 | Rampe de couleurs « … » non convertie : dégradé du noir au blanc utilisé. |
| 0 | 2 | Couche virtuelle QGIS : ArcGIS Pro ne la connaît pas. L'exporter en GeoPackage, puis définir la source dans ArcGIS Pro. |
| 0 | 3 | Source temporaire de QGIS (…) : rien à relier. L'enregistrer dans un fichier avec QGIS, puis convertir de nouveau. |
| 0 | 4 | Source QGIS « … » non reconnue (…) : à reconnecter dans ArcGIS Pro. |
| 0 | 5 | Fichier en ligne ou dans une archive : ArcGIS Pro ne l«…»extraire, puis définir la source dans ArcGIS Pro. |
| 0 | 5 | Carte de chaleur : densité maximale fixée à la main non reprise, elle est calculée à l'écran. |
| 0 | 8 | Déplacement de points : le symbole est repris, mais les points superposés ne sont plus écartés (…). |

## Pertes les plus fréquentes (1.15.0)

### ArcGIS (.lyrx → .qlr → .lyrx)

| Fichiers | Perte |
|---|---|
| 26 | Source du raster absente du fichier ou non prise en charge : à reconnecter dans QGIS. |
| 26 | Base de données « … » non prise en charge : source à reconnecter dans le logiciel cible. Jeu de données : « … ». |
| 16 | Effet géométrique « … » sur le symbole entier non converti. |
| 8 | Aucune couche convertible trouvée dans le fichier. |
| 8 | Type de couche « … » non pris en charge (…). |
| 8 | Propriété « … » du symbole reliée à une expression dans ArcGIS Pro (…) : non convertie, la valeur fixe est gardée. |
| 7 | Propriété « … » du symbole reliée à une expression dans ArcGIS Pro : non convertie (…), la valeur fixe est gardée. |
| 7 | Variable visuelle « … » non convertie. |
| 6 | Halo du symbole non converti. |
| 5 | Données en mémoire d'ArcGIS Pro (…) : rien à relier. Exporter « … » dans un fichier avec ArcGIS Pro, puis convertir de nouveau. |
| 4 | Relations entre tables : non converti. |
| 4 | Placement de marqueur « … » non converti : marqueur placé simplement. |

### QGIS (.qml / .qlr → .lyrx → .qlr)

| Fichiers | Perte |
|---|---|
| 326 | Symbole SVG « … » introuvable : remplacé par un semis de points de même couleur. |
| 155 | Symbole SVG « … » introuvable : remplacé par un cercle de même taille et de même couleur. |
| 14 | Propriété « … » définie par les données dans QGIS (…) : non convertie, la valeur fixe est gardée. |
| 13 | Couche de symbole QGIS « … » non convertie. |
| 9 | Propriété « … » définie par les données dans QGIS (…) : non convertie (…), la valeur fixe est gardée. |
| 8 | Format de fichier qu'…'ouvre pas directement (…) : le convertir, puis définir la source dans ArcGIS Pro. |
| 8 | Déplacement de points : le symbole est repris, mais les points superposés ne sont plus écartés (…). |
| 7 | Méthode de rendu QGIS « … » non prise en charge : seul le premier symbole est repris. |
| 7 | Classe « … » aux bornes non numériques (…) : ignorée. |
| 6 | Propriété « … » définie par les données dans QGIS (project_color(…)) : non convertie (…), la valeur fixe est gardée. |
| 5 | Fichier en ligne ou dans une archive : ArcGIS Pro ne l«…»extraire, puis définir la source dans ArcGIS Pro. |
| 5 | Carte de chaleur : densité maximale fixée à la main non reprise, elle est calculée à l'écran. |
