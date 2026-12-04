"""Tableau de bord qualité : garde, version après version, les chiffres de l'analyse du corpus.

    .\\outils\\py.ps1 outils\\entrainement\\corpus.py analyser
    .\\outils\\py.ps1 outils\\entrainement\\corpus.py analyser --sens qgis
    .\\outils\\py.ps1 outils\\entrainement\\qualite.py

Lit sorties/corpus/resultats_lyrx.json et resultats_qgis.json (faits par corpus.py analyser), en tire
quelques chiffres, les range sous la version en cours (src/lyrx2qlr/__init__.py) dans docs/qualite.json
(une version déjà présente est remplacée), puis réécrit docs/qualite.md : l'évolution d'une version à
l'autre, ce qui a changé depuis la précédente et les pertes les plus fréquentes.

Le dépôt est public : seuls des nombres et des familles de messages y vont, sans nom de fichier ni de
couche (tout texte entre « » est remplacé par « … »).
"""
from __future__ import annotations

import datetime
import json
import re
import sys
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
RESULTATS = RACINE / "sorties" / "corpus"
HISTORIQUE = RACINE / "docs" / "qualite.json"
TABLEAU = RACINE / "docs" / "qualite.md"
SENS = {"lyrx": "ArcGIS (.lyrx → .qlr → .lyrx)", "qgis": "QGIS (.qml / .qlr → .lyrx → .qlr)"}
NB_MESSAGES = 12


def version() -> str:
    texte = (RACINE / "src" / "lyrx2qlr" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__\s*=\s*"([^"]+)"', texte).group(1)


def anonyme(message: str) -> str:
    """Famille de message sans aucun nom propre au fichier (couche, classe, champ, police…)."""
    m = re.sub(r"« [^»]* »", "« … »", message)
    m = re.sub(r"'[^']*'|\"[^\"]*\"", "'…'", m)
    return m


def chiffres(sens: str) -> dict | None:
    chemin = RESULTATS / f"resultats_{sens}.json"
    if not chemin.exists():
        return None
    donnees = json.loads(chemin.read_text(encoding="utf-8"))
    fichiers = donnees["fichiers"]
    ok = [f for f in fichiers if f.get("etat") == "ok"]
    pertes: Counter = Counter()
    for m in donnees["messages"]:
        if m["niveau"] == "perte":
            pertes[anonyme(m["message"])] += len(m["fichiers"])
    return {
        "fichiers": len(fichiers),
        "convertis": len(ok),
        "sans_perte": sum(1 for f in ok if not f.get("pertes")),
        "illisibles": sum(1 for f in fichiers if str(f.get("etat", "")).startswith("illisible")),
        "erreurs_internes": sum(1 for f in fichiers if f.get("etat") == "erreur interne"),
        "instables": sum(1 for f in ok if f.get("ecarts_inattendus")),
        "pertes": sum(f.get("pertes", 0) for f in ok),
        "avertissements": sum(f.get("avertissements", 0) for f in ok),
        "date_analyse": datetime.date.fromtimestamp(chemin.stat().st_mtime).isoformat(),
        "pertes_frequentes": dict(pertes.most_common(40)),
    }


def pourcent(a: int, b: int) -> str:
    return f"{100 * a / b:.0f} %" if b else "—"


def ecart(avant: dict | None, apres: dict, cle: str, mieux: str = "haut") -> str:
    """Valeur, suivie de la variation depuis la version précédente."""
    valeur = apres[cle]
    if not avant or cle not in avant or avant[cle] == valeur:
        return str(valeur)
    d = valeur - avant[cle]
    bien = (d > 0) == (mieux == "haut")
    return f"{valeur} ({'+' if d > 0 else ''}{d}{'' if bien else ' !'})"


def tableau(historique: list[dict]) -> str:
    lignes = [
        "# Tableau de bord qualité",
        "",
        "Chiffres de l'analyse du corpus de symbologies réelles (`docs/corpus.md`), gardés à chaque version",
        "par `outils/entrainement/qualite.py`. Un aller-retour « instable » est un fichier dont le modèle ne",
        "revient pas identique sans raison connue. Entre parenthèses : la variation depuis la version",
        "précédente, suivie de « ! » quand elle va dans le mauvais sens. Le nombre de fichiers change quand",
        "le corpus s'agrandit : comparer surtout les proportions.",
        "",
    ]
    for sens, titre in SENS.items():
        lignes += [f"## {titre}", "",
                   "| Version | Date | Fichiers | Sans perte | Erreurs internes | Instables | Pertes | Avertissements |",
                   "|---|---|---|---|---|---|---|---|"]
        precedent = None
        rangs = []
        for v in historique:
            c = v.get(sens)
            if not c:
                continue
            rangs.append(f"| {v['version']} | {v['date']} | {ecart(precedent, c, 'fichiers')} | "
                         f"{ecart(precedent, c, 'sans_perte')} ({pourcent(c['sans_perte'], c['convertis'])}) | "
                         f"{ecart(precedent, c, 'erreurs_internes', 'bas')} | {ecart(precedent, c, 'instables', 'bas')} | "
                         f"{ecart(precedent, c, 'pertes', 'bas')} | {ecart(precedent, c, 'avertissements', 'bas')} |")
            precedent = c
        lignes += list(reversed(rangs)) or ["| — | | | | | | | |"]
        lignes.append("")
    dernier = historique[-1]
    avant = historique[-2] if len(historique) > 1 else None
    if avant:
        lignes += [f"## Ce qui a changé depuis la {avant['version']}", ""]
        for sens, titre in SENS.items():
            a = (avant.get(sens) or {}).get("pertes_frequentes", {})
            b = (dernier.get(sens) or {}).get("pertes_frequentes", {})
            changes = sorted(((m, a.get(m, 0), b.get(m, 0)) for m in set(a) | set(b) if a.get(m, 0) != b.get(m, 0)),
                             key=lambda x: x[2] - x[1])
            if not changes:
                continue
            lignes += [f"### {titre}", "", "| Avant | Après | Perte (fichiers concernés) |", "|---|---|---|"]
            lignes += [f"| {x} | {y} | {m.replace('|', '/')} |" for m, x, y in changes[:20]]
            lignes.append("")
    lignes += [f"## Pertes les plus fréquentes ({dernier['version']})", ""]
    for sens, titre in SENS.items():
        frequentes = (dernier.get(sens) or {}).get("pertes_frequentes", {})
        if not frequentes:
            continue
        lignes += [f"### {titre}", "", "| Fichiers | Perte |", "|---|---|"]
        lignes += [f"| {n} | {m.replace('|', '/')} |" for m, n in list(frequentes.items())[:NB_MESSAGES]]
        lignes.append("")
    return "\n".join(lignes).rstrip() + "\n"


def main() -> int:
    nouveau = {"version": version(), "date": datetime.date.today().isoformat()}
    for sens in SENS:
        c = chiffres(sens)
        if c is None:
            print(f"Pas de résultats pour le sens « {sens} » : lancer d'abord corpus.py analyser"
                  + (" --sens qgis" if sens == "qgis" else "") + ".")
        else:
            nouveau[sens] = c
    if not any(s in nouveau for s in SENS):
        return 1
    historique = json.loads(HISTORIQUE.read_text(encoding="utf-8"))["versions"] if HISTORIQUE.exists() else []
    historique = [v for v in historique if v["version"] != nouveau["version"]] + [nouveau]
    historique.sort(key=lambda v: tuple(int(x) for x in re.findall(r"\d+", v["version"])))
    HISTORIQUE.write_text(json.dumps({"versions": historique}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    TABLEAU.write_text(tableau(historique), encoding="utf-8")
    for sens in SENS:
        c = nouveau.get(sens)
        if c:
            print(f"{sens} : {c['fichiers']} fichiers, {c['sans_perte']} sans perte, "
                  f"{c['erreurs_internes']} erreur(s) interne(s), {c['instables']} instable(s).")
    print(f"→ {TABLEAU.relative_to(RACINE)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
