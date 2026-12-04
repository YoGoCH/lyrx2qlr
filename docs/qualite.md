# Tableau de bord qualité

Chiffres de l'analyse du corpus de symbologies réelles (`docs/corpus.md`), gardés à chaque version
par `outils/entrainement/qualite.py`. Un aller-retour « instable » est un fichier dont le modèle ne
revient pas identique sans raison connue. Entre parenthèses : la variation depuis la version
précédente, suivie de « ! » quand elle va dans le mauvais sens. Le nombre de fichiers change quand
le corpus s'agrandit : comparer surtout les proportions.

## ArcGIS (.lyrx → .qlr → .lyrx)

| Version | Date | Fichiers | Sans perte | Erreurs internes | Instables | Pertes | Avertissements |
|---|---|---|---|---|---|---|---|
| 1.11.0 | 2026-12-04 | 615 (+422) | 399 (+236) (65 %) | 0 | 9 (+9 !) | 342 (+293 !) | 613 (+244 !) |
| 1.10.4 | 2026-12-04 | 193 | 163 (84 %) | 0 | 0 | 49 | 369 |

## QGIS (.qml / .qlr → .lyrx → .qlr)

| Version | Date | Fichiers | Sans perte | Erreurs internes | Instables | Pertes | Avertissements |
|---|---|---|---|---|---|---|---|
| 1.11.0 | 2026-12-04 | 672 (+467) | 444 (+300) (68 %) | 0 | 47 (+47 !) | 244 (+170 !) | 1138 (+757 !) |
| 1.10.4 | 2026-12-04 | 205 | 144 (70 %) | 0 | 0 | 74 | 381 |

## Ce qui a changé depuis la 1.10.4

### ArcGIS (.lyrx → .qlr → .lyrx)

| Avant | Après | Perte (fichiers concernés) |
|---|---|---|
| 19 | 0 | Dessin par niveaux de symboles (…) : non converti. |
| 13 | 0 | Variables visuelles (…) : non converti. |
| 0 | 1 | Aucun champ de classement trouvé. |
| 0 | 1 | Normalisation par un champ : non converti. |
| 0 | 1 | Normalisation « … » non convertie : les bornes portent sur la valeur brute. |
| 0 | 2 | Relations entre tables : non converti. |
| 0 | 3 | Type de symbole « … » non pris en charge. |
| 1 | 4 | Couche de symbole « … » non convertie. |
| 0 | 4 | Placement de marqueur « … » non converti : marqueur placé simplement. |
| 0 | 4 | Effet géométrique « … » non converti. |
| 0 | 5 | Méthode de rendu « … » non prise en charge. |
| 0 | 16 | Effet géométrique « … » sur le symbole entier non converti. |
| 1 | 17 | Classe « … » sans borne supérieure : ignorée. |
| 0 | 18 | Variable visuelle « … » non convertie. |
| 1 | 21 | Type de source ArcGIS « … » inconnu : source à reconnecter. |
| 0 | 23 | Connexion de données « … » non prise en charge : source à reconnecter dans QGIS. |
| 5 | 109 | Aucune couche d'entités vectorielles trouvée dans le fichier. |
| 5 | 109 | Type de couche « … » non pris en charge (…). |

### QGIS (.qml / .qlr → .lyrx → .qlr)

| Avant | Après | Perte (fichiers concernés) |
|---|---|---|
| 1 | 0 | Rotation selon un champ non convertie. |
| 0 | 1 | Rotation selon un champ différente selon les marqueurs : ArcGIS n'…',TO_REAL(…)) » est reprise pour tous. |
| 1 | 4 | Pas de rendu (…) dans la couche. |
| 0 | 4 | Rotation selon un champ différente selon les marqueurs : ArcGIS n'…'une à toute la couche, « … » est reprise pour tous. |
| 0 | 7 | Classe « … » aux bornes non numériques (…) : ignorée. |
| 10 | 23 | Méthode de rendu QGIS « … » non prise en charge. |
| 59 | 107 | Couche de symbole QGIS « … » non convertie. |
| 3 | 98 | Méthode de rendu QGIS « … » non prise en charge : seul le premier symbole est repris. |

## Pertes les plus fréquentes (1.11.0)

### ArcGIS (.lyrx → .qlr → .lyrx)

| Fichiers | Perte |
|---|---|
| 109 | Aucune couche d'entités vectorielles trouvée dans le fichier. |
| 109 | Type de couche « … » non pris en charge (…). |
| 23 | Connexion de données « … » non prise en charge : source à reconnecter dans QGIS. |
| 21 | Type de source ArcGIS « … » inconnu : source à reconnecter. |
| 18 | Variable visuelle « … » non convertie. |
| 17 | Classe « … » sans borne supérieure : ignorée. |
| 16 | Effet géométrique « … » sur le symbole entier non converti. |
| 5 | Méthode de rendu « … » non prise en charge. |
| 4 | Effet géométrique « … » non converti. |
| 4 | Filtres d'affichage : non converti. |
| 4 | Placement de marqueur « … » non converti : marqueur placé simplement. |
| 4 | Couche de symbole « … » non convertie. |

### QGIS (.qml / .qlr → .lyrx → .qlr)

| Fichiers | Perte |
|---|---|
| 107 | Couche de symbole QGIS « … » non convertie. |
| 98 | Méthode de rendu QGIS « … » non prise en charge : seul le premier symbole est repris. |
| 23 | Méthode de rendu QGIS « … » non prise en charge. |
| 7 | Classe « … » aux bornes non numériques (…) : ignorée. |
| 4 | Pas de rendu (…) dans la couche. |
| 4 | Rotation selon un champ différente selon les marqueurs : ArcGIS n'…'une à toute la couche, « … » est reprise pour tous. |
| 1 | Rotation selon un champ différente selon les marqueurs : ArcGIS n'…',TO_REAL(…)) » est reprise pour tous. |
