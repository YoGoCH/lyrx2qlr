#!/usr/bin/env bash
# Tous les contrôles automatiques en parallèle, résumés en quelques lignes (moins d'une minute).
#   bash outils/controles.sh [GRAINE]      depuis Git Bash ; GRAINE de la boucle d'entraînement (défaut : le jour)
# Détails dans sorties/controles/. Le corpus n'est analysé que s'il est sur le poste. Code de sortie 1 au moindre défaut.
# Dans une copie de travail : LYRX2QLR_CORPUS=C:/chemin/du/depot/corpus bash outils/controles.sh
cd "$(dirname "$0")/.." || exit 1
S=sorties/controles; mkdir -p "$S"; rm -f "$S"/*.txt
P="powershell -NoProfile -File outils/py.ps1"
GRAINE="${1:-$(date +%j%H)}"
for t in tests/test_*.py; do $P -m pytest -q "$t" </dev/null >"$S/$(basename "$t" .py).txt" 2>&1 & done
$P outils/verifier_depot.py </dev/null >"$S/depot.txt" 2>&1 &
$P outils/entrainement/boucle.py --cas 200 --graine "$GRAINE" </dev/null >"$S/boucle.txt" 2>&1 &
if [ -d "${LYRX2QLR_CORPUS:-corpus}/fichiers" ]; then
  for s in lyrx qgis; do for j in travail reserve; do
    $P outils/entrainement/corpus.py analyser --sens $s --jeu $j </dev/null >"$S/corpus_${s}_$j.txt" 2>&1 &
  done; done
fi
wait
DEFAUT=0
echo "Tests : $(cat "$S"/test_*.txt | grep -oE '[0-9]+ passed' | awk '{n+=$1} END {print n+0}') réussis"
for f in "$S"/test_*.txt; do
  tail -1 "$f" | grep -qE '^[0-9]+ passed' || { DEFAUT=1; echo "  ÉCHEC $(basename "$f" .txt)"; grep -E '^(FAILED|ERROR|E  )' "$f" | cut -c1-220 | head -6; }
done
for f in "$S"/corpus_*.txt; do
  [ -f "$f" ] || continue
  r=$(grep -oE '[0-9]+ convertis|[0-9]+ sans aucune perte|[0-9]+ erreur\(s\) interne|[0-9]+ fichier\(s\) instable' "$f" | tr '\n' ',')
  echo "$(basename "$f" .txt) : ${r:-ÉCHEC}"
  echo "$r" | grep -q ',0 erreur.*,0 fichier(s) instable' || DEFAUT=1
done
echo "Boucle (graine $GRAINE) : $(grep -iE 'silencieu|erreur' "$S/boucle.txt" | head -2 | tr '\n' ' ' | cut -c1-200)"
echo "Dépôt : $(tail -1 "$S/depot.txt" | cut -c1-200)"
grep -q '^- 0 cas' "$S/boucle.txt" && grep -q '^- 0 erreur' "$S/boucle.txt" || DEFAUT=1
grep -q "rien de privé" "$S/depot.txt" || DEFAUT=1
[ $DEFAUT = 0 ] && echo "TOUT EST BON" || echo "À CORRIGER (détails : $S/)"
exit $DEFAUT
