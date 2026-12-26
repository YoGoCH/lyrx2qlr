# Tableau de bord qualité

Chiffres de l'analyse du corpus de symbologies réelles (`docs/corpus.md`), gardés à chaque version
par `outils/entrainement/qualite.py`. Un aller-retour « instable » est un fichier dont le modèle ne
revient pas identique sans raison connue. Entre parenthèses : la variation depuis la version
précédente, suivie de « ! » quand elle va dans le mauvais sens. Le nombre de fichiers change quand
le corpus s'agrandit : comparer surtout les proportions.

## ArcGIS (.lyrx → .qlr → .lyrx)

| Version | Date | Fichiers | Sans perte | Erreurs internes | Instables | Pertes | Avertissements |
|---|---|---|---|---|---|---|---|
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
| 1.14.0 | 2026-12-26 | 715 | 560 (+19) (79 %) | 0 | 0 | 657 (+385 !) | 1326 (+15 !) |
| 1.13.1 | 2026-12-15 | 715 (+43) | 541 (+43) (76 %) | 0 | 0 | 272 | 1311 (+18 !) |
| 1.13.0 | 2026-12-15 | 672 | 498 (+6) (74 %) | 0 | 0 | 272 (-6) | 1293 |
| 1.12.0 | 2026-12-15 | 672 | 492 (+48) (74 %) | 0 | 0 | 278 (+34 !) | 1293 (+171 !) |
| 1.11.1 | 2026-12-12 | 672 | 444 (68 %) | 0 | 0 | 244 | 1122 |
| 1.11.0 | 2026-12-12 | 672 (+467) | 444 (+300) (68 %) | 0 | 0 | 244 (+170 !) | 1122 (+741 !) |
| 1.10.4 | 2026-12-04 | 205 | 144 (70 %) | 0 | 0 | 74 | 381 |

## Ce qui a changé depuis la 1.13.1

### ArcGIS (.lyrx → .qlr → .lyrx)

| Avant | Après | Perte (fichiers concernés) |
|---|---|---|
| 4 | 2 | Effet géométrique « … » non converti. |
| 0 | 1 | Halo d'un élément du marqueur non converti. |
| 0 | 1 | Élément du marqueur sans géométrie lisible : non converti. |
| 0 | 3 | Effet géométrique « … » d'un marqueur non converti. |
| 0 | 6 | Halo du symbole non converti. |

### QGIS (.qml / .qlr → .lyrx → .qlr)

| Avant | Après | Perte (fichiers concernés) |
|---|---|---|
| 120 | 24 | Couche de symbole QGIS « … » non convertie. |
| 1 | 0 | Propriété « … » définie par les données dans QGIS (to_real(…) + to_real(…) + to_real(…)) : non convertie, la valeur fixe est gardée. |
| 1 | 0 | Propriété « … » définie par les données dans QGIS (toreal(coalesce(…)) / - N) : non convertie, la valeur fixe est gardée. |
| 1 | 0 | Propriété « … » définie par les données dans QGIS (z(point_n(…))) : non convertie (…), la valeur fixe est gardée. |
| 1 | 0 | Propriété « … » définie par les données dans QGIS (toreal(coalesce(…) ) / N) : non convertie, la valeur fixe est gardée. |
| 15 | 14 | Propriété « … » définie par les données dans QGIS (…) : non convertie, la valeur fixe est gardée. |
| 1 | 0 | Propriété « … » définie par les données dans QGIS (toreal(coalesce(…) ) / N) : non convertie (…), la valeur fixe est gardée. |
| 0 | 2 | Effet QGIS non converti sur toute la couche : ombre portée. |
| 0 | 3 | Effet QGIS non converti sur cette couche de symbole : halo extérieur. |
| 0 | 3 | Effet QGIS non converti sur cette couche de symbole : ombre intérieure. |
| 0 | 146 | Symbole SVG « … » introuvable : remplacé par un cercle de même taille et de même couleur. |
| 0 | 326 | Symbole SVG « … » introuvable : remplacé par un semis de points de même couleur. |

## Pertes les plus fréquentes (1.14.0)

### ArcGIS (.lyrx → .qlr → .lyrx)

| Fichiers | Perte |
|---|---|
| 109 | Aucune couche d'entités vectorielles trouvée dans le fichier. |
| 109 | Type de couche « … » non pris en charge (…). |
| 23 | Connexion de données « … » non prise en charge : source à reconnecter dans QGIS. |
| 21 | Type de source ArcGIS « … » inconnu : source à reconnecter. |
| 21 | Propriété « … » du symbole reliée à une expression dans ArcGIS Pro (…) : non convertie, la valeur fixe est gardée. |
| 18 | Variable visuelle « … » non convertie. |
| 16 | Effet géométrique « … » sur le symbole entier non converti. |
| 14 | Propriété « … » du symbole reliée à une expression dans ArcGIS Pro : non convertie (…), la valeur fixe est gardée. |
| 6 | Halo du symbole non converti. |
| 5 | Méthode de rendu « … » non prise en charge. |
| 4 | Filtres d'affichage : non converti. |
| 4 | Relations entre tables : non converti. |

### QGIS (.qml / .qlr → .lyrx → .qlr)

| Fichiers | Perte |
|---|---|
| 326 | Symbole SVG « … » introuvable : remplacé par un semis de points de même couleur. |
| 146 | Symbole SVG « … » introuvable : remplacé par un cercle de même taille et de même couleur. |
| 24 | Couche de symbole QGIS « … » non convertie. |
| 23 | Méthode de rendu QGIS « … » non prise en charge. |
| 15 | Méthode de rendu QGIS « … » non prise en charge : seul le premier symbole est repris. |
| 14 | Propriété « … » définie par les données dans QGIS (…) : non convertie, la valeur fixe est gardée. |
| 9 | Propriété « … » définie par les données dans QGIS (…) : non convertie (…), la valeur fixe est gardée. |
| 9 | Propriété « … » définie par les données dans QGIS (project_color(…)) : non convertie (…), la valeur fixe est gardée. |
| 7 | Classe « … » aux bornes non numériques (…) : ignorée. |
| 4 | Pas de rendu (…) dans la couche. |
| 4 | Propriété « … » définie par les données dans QGIS (max(…)) : non convertie (…), la valeur fixe est gardée. |
| 4 | Rotation selon un champ différente selon les marqueurs : ArcGIS n'…'une à toute la couche, « … » est reprise pour tous. |
