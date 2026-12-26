# Méthode : améliorer lyrx2qlr avec une équipe d'agents

Bilan de l'itération 1 (v1.14.0, 26 décembre 2026) et version allégée, utilisée pour les itérations 2 et 3.

## Bilan de l'itération 1

Six agents : évaluateur, imaginateur, deux correcteurs, testeur, critique. Mesure faite dans les journaux de la session :

| Agent | Appels | Contexte relu | Contexte maximal | Part du coût |
|---|---|---|---|---|
| Correcteur 1 | 128 | 28,1 M | 366 000 | 32 % |
| Testeur | 120 | 25,4 M | 363 000 | 22 % |
| Correcteur 2 | 79 | 17,7 M | 366 000 | 18 % |
| Critique | 45 | 8,1 M | 359 000 | 11 % |
| Session principale | 52 | 10,8 M | 303 000 | 9 % |
| Imaginateur | 20 | 3,5 M | 264 000 | 6 % |
| Évaluateur | 18 | 2,0 M | 149 000 | 3 % |
| **Total** | **462** | **95,7 M** | | |

La part du coût est une estimation : relecture × 0,1, écriture × 1,25, sortie × 5, sans tenir compte du modèle.

**Efficace** : la réserve de fichiers jamais étudiés, le critique (il a trouvé le défaut bloquant alors que tous les tests
passaient), les dessins réels dans les deux logiciels, les essais faits avant de coder.

**Coûteux** : des agents gardés et réveillés jusqu'à 366 000 tokens de contexte, relus à chaque appel (plus de la moitié du
coût) ; critique et testeur séparés, passés deux fois ; un script de contrôle réécrit par chacun ; des sorties trop longues.

## Version allégée

- Trois ou quatre agents au lieu de six : des correcteurs qui conçoivent et codent leur lot, puis **un seul vérificateur**.
- Des agents courts (50 appels, 120 000 tokens environ), remplacés par un agent neuf avec une note de passage.
- Une seule commande de contrôle, `bash outils/controles.sh`, qui lance tout en parallèle et répond en quelques lignes.
- Un passage de vérification au lieu de deux ; seuls les défauts bloquants et importants sont repris.
- Aucun contrôle retiré : tests, corpus, réserve, boucle d'entraînement, dessins ArcGIS Pro et QGIS, contrôle du dépôt.
