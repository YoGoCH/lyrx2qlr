# Tableau de bord qualité

Chiffres de l'analyse du corpus de symbologies réelles (`docs/corpus.md`), gardés à chaque version
par `outils/entrainement/qualite.py`. Un aller-retour « instable » est un fichier dont le modèle ne
revient pas identique sans raison connue. Entre parenthèses : la variation depuis la version
précédente, suivie de « ! » quand elle va dans le mauvais sens. Le nombre de fichiers change quand
le corpus s'agrandit : comparer surtout les proportions.

## ArcGIS (.lyrx → .qlr → .lyrx)

| Version | Date | Fichiers | Sans perte | Erreurs internes | Instables | Pertes | Avertissements |
|---|---|---|---|---|---|---|---|
| 1.11.1 | 2026-12-12 | 615 | 399 (65 %) | 0 | 0 | 342 | 615 |
| 1.11.0 | 2026-12-12 | 615 (+422) | 399 (+236) (65 %) | 0 | 0 | 342 (+293 !) | 615 (+246 !) |
| 1.10.4 | 2026-12-04 | 193 | 163 (84 %) | 0 | 0 | 49 | 369 |

## QGIS (.qml / .qlr → .lyrx → .qlr)

| Version | Date | Fichiers | Sans perte | Erreurs internes | Instables | Pertes | Avertissements |
|---|---|---|---|---|---|---|---|
| 1.11.1 | 2026-12-12 | 672 | 444 (68 %) | 0 | 0 | 244 | 1122 |
| 1.11.0 | 2026-12-12 | 672 (+467) | 444 (+300) (68 %) | 0 | 0 | 244 (+170 !) | 1122 (+741 !) |
| 1.10.4 | 2026-12-04 | 205 | 144 (70 %) | 0 | 0 | 74 | 381 |

## Ce qui a changé depuis la 1.11.0

## Pertes les plus fréquentes (1.11.1)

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
