"""Traduction des expressions (étiquettes, filtres) à l'aide de catalogues/expressions.json.

Le langage neutre est celui des expressions QGIS : champs entre guillemets doubles
("CHAMP"), textes entre apostrophes ('texte'), concaténation avec ||.
Les textes littéraux sont mis de côté avant d'appliquer les règles, puis remis
avec les guillemets du langage cible : les règles ne les abîment jamais.
"""
from __future__ import annotations

import re
from typing import Optional

from .rapport import Rapport


def _proteger(texte: str, guillemets: str, barre: bool = False) -> tuple[str, list[str]]:
    """Remplace chaque texte littéral par un repère \x00N\x00 ; renvoie le texte et la liste des littéraux.
    barre : la barre oblique inverse échappe le caractère suivant (QGIS, Arcade, Python) ; la séquence
    est gardée telle quelle dans le littéral."""
    litteraux: list[str] = []
    resultat = []
    i = 0
    while i < len(texte):
        c = texte[i]
        if c in guillemets:
            j = i + 1
            contenu = []
            while j < len(texte):
                if barre and texte[j] == "\\" and j + 1 < len(texte):
                    contenu.append(texte[j:j + 2])
                    j += 2
                    continue
                if texte[j] == c:
                    if j + 1 < len(texte) and texte[j + 1] == c:  # guillemet doublé = échappé
                        contenu.append(c)
                        j += 2
                        continue
                    break
                contenu.append(texte[j])
                j += 1
            litteraux.append("".join(contenu))
            resultat.append(f"\x00{len(litteraux) - 1}\x00")
            i = j + 1
        else:
            resultat.append(c)
            i += 1
    return "".join(resultat), litteraux


def _restaurer(texte: str, litteraux: list[str], guillemet: str, barre: bool = False,
               barre_sortie: bool = True) -> str:
    """barre : les littéraux contiennent des séquences « \\x ». Elles restent telles quelles si la cible
    comprend la barre oblique inverse (barre_sortie) ; sinon un guillemet échappé est écrit doublé."""
    def remettre(m: re.Match) -> str:
        contenu = litteraux[int(m.group(1))]
        morceaux = re.split(r"(\\.)", contenu, flags=re.S) if barre else [contenu]
        sortie = []
        for i, x in enumerate(morceaux):
            if i % 2 == 0:
                sortie.append(x.replace(guillemet, guillemet * 2))
            elif barre_sortie or x[1] not in "\"'":
                sortie.append(x)
            else:
                sortie.append(x[1].replace(guillemet, guillemet * 2))
        return guillemet + "".join(sortie) + guillemet
    return re.sub(r"\x00(\d+)\x00", remettre, texte)


class Traducteur:
    def __init__(self, catalogue, rapport: Rapport):
        self.cat = catalogue.expressions
        self.rapport = rapport

    def vers_qgis(self, texte: str, moteur: str, ou: str) -> Optional[str]:
        """Expression ArcGIS (moteur VBScript, Python, Arcade ou SQL) → expression QGIS."""
        if texte is None or texte.strip() == "":
            return None
        regles = self.cat["vers_qgis"].get(moteur)
        if regles is None:
            self.rapport.avertir(ou, f"Langage d'expression « {moteur} » inconnu : expression recopiée telle quelle ({texte!r}).",
                                 "Ajouter le langage dans catalogues/expressions.json.")
            return texte
        if regles.get("simple_champ"):
            m = re.match(regles["simple_champ"], texte)
            if m:
                champ = next(g for g in m.groups() if g)
                return '"' + champ.replace('"', '""') + '"'
        barre = bool(regles.get("barre_oblique"))
        protege, litteraux = _proteger(texte, regles.get("chaines", "\""), barre)
        if regles.get("champ_litteral"):
            # Nom de champ écrit comme un texte ($feature["nom"]) : il redevient un champ QGIS.
            motif = re.escape(regles["champ_litteral"]).replace(re.escape("{litteral}"), "\x00(\\d+)\x00")
            protege = re.sub(motif, lambda m: '"' + litteraux[int(m.group(1))].replace('"', '""') + '"', protege)
        for r in regles.get("regles", []):
            protege = re.sub(r["motif"], r["remplace"], protege)
        resultat = _restaurer(protege, litteraux, "'", barre).strip()
        douteux = [m for m in regles.get("a_verifier", []) if re.search(m, texte)]
        if douteux:
            self.rapport.avertir(ou, f"Expression {moteur} complexe, traduction à vérifier : {texte!r} → {resultat!r}.",
                                 "Corriger l'expression dans QGIS, ou ajouter une règle dans catalogues/expressions.json.")
        elif moteur != "SQL":
            self.rapport.info(ou, f"Expression {moteur} traduite : {texte!r} → {resultat!r}.")
        return resultat

    def depuis_qgis(self, expression: str, cible: str, ou: str) -> tuple[str, str]:
        """Expression QGIS → (expression dans le langage cible, nom du langage)."""
        regles = self.cat["depuis_qgis"][cible]
        m = re.fullmatch(r'\s*"((?:[^"]|"")+)"\s*', expression)
        if m and "champ_simple" in regles:
            champ = m.group(1).replace('""', '"')
            modele = regles["champ_simple"] if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", champ) else regles["champ_simple_special"]
            # un guillemet dans le nom est doublé, comme dans les autres textes écrits
            return modele.format(champ=champ.replace('"', '""')), cible
        protege, litteraux = _proteger(expression, regles.get("chaines_qgis", "'"), True)
        # les noms de champs QGIS entre guillemets doubles ne sont pas des textes : on les a laissés dans « protege »
        for r in regles.get("regles", []):
            protege = re.sub(r["motif"], r["remplace"], protege)
        resultat = _restaurer(protege, litteraux, regles.get("chaine_sortie", "'"), True,
                              bool(regles.get("barre_oblique"))).strip()
        douteux = [m for m in regles.get("a_verifier", []) if re.search(m, expression)]
        if douteux:
            self.rapport.avertir(ou, f"Expression QGIS complexe, traduction en {cible} à vérifier : {expression!r} → {resultat!r}.",
                                 "Corriger l'expression dans ArcGIS Pro, ou ajouter une règle dans catalogues/expressions.json.")
        elif cible != "SQL":
            self.rapport.info(ou, f"Expression QGIS traduite en {cible} : {expression!r} → {resultat!r}.")
        return resultat, cible
