"""Ensembles de règles QGIS simples (une classe par règle), lecture et écriture.

L'écriture sert quand des symboles ont leurs propres échelles : dans QGIS, seul un ensemble de règles le permet.
Une classe devient une règle par symbole, avec un filtre « sujet = valeur », « sujet IN (…) », « sujet IS NULL »
ou deux bornes ; les « autres valeurs » portent un filtre qui écarte toutes les classes. La lecture reconnaît ces
filtres, et ceux qu'écrivent les utilisateurs de la même façon.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
# Contrôle de sécurité (B405) : ce module écrit du XML et n'en lit jamais (la lecture passe par xml_sur)
import xml.etree.ElementTree as ET  # nosec B405
from typing import Optional

from .modele import Classe, Rendu, Symbole

_BORNES = re.compile(r"(.+) (>=?) (-?[\d.]+(?:e[+-]?\d+)?) AND (.+) <= (-?[\d.]+(?:e[+-]?\d+)?)", re.S)


@dataclass
class ClasseLue:
    etiquette: str
    regles: list = field(default_factory=list)
    valeurs: list = field(default_factory=list)
    min: Optional[float] = None
    max: Optional[float] = None
    defaut: bool = False


@dataclass
class ReglesLues:
    type: str
    sujet: str
    classes: list[ClasseLue]


def echelles(regle: ET.Element) -> tuple[Optional[float], Optional[float]]:
    """(dénominateur le plus zoomé, le plus dézoomé) d'une règle QGIS ; 0 ou absent : pas de limite."""
    def nombre(cle: str) -> Optional[float]:
        try:
            v = float(regle.get(cle) or 0)
        except ValueError:
            return None
        return v if v > 0 else None
    return nombre("scalemindenom"), nombre("scalemaxdenom")


def _se_touchent(regles: list) -> bool:
    plages = sorted((b or 0, h or float("inf")) for b, h in map(echelles, regles))
    return any(a[1] > b[0] for a, b in zip(plages, plages[1:]))


def _constantes(texte: str) -> Optional[list]:
    sortie = []
    for v in (x.strip() for x in re.split(r",(?=(?:[^']*'[^']*')*[^']*$)", texte)):
        if v.startswith("'") and v.endswith("'") and len(v) >= 2:
            sortie.append(v[1:-1].replace("''", "'"))
        elif re.fullmatch(r"-?\d+(?:\.\d+)?", v):
            sortie.append(v)
        else:
            return None
    return sortie


def _filtre(cat, texte: str) -> Optional[tuple]:
    """Filtre → (sujet, valeurs, (min, max)) ou None."""
    m = _BORNES.fullmatch(texte)
    if m and m.group(1) == m.group(4) and (m.group(1).startswith("(") or re.fullmatch(r'"(?:[^"]|"")+"', m.group(1))):
        return _sujet(m.group(1)), None, (float(m.group(3)), float(m.group(5)))
    motifs = cat.rendus.get("regles_qgis_simples", {})
    for motif in ("egal", "dans", "nul"):
        for texte_motif in (motifs.get(motif), motifs.get(motif + "_expression")):
            m = re.fullmatch(texte_motif, texte, re.S | re.I) if texte_motif else None
            if m is None:
                continue
            if texte_motif == motifs.get(motif):
                sujet = '"' + m.group(1) + '"' if m.group(1) else '"' + m.group(2) + '"'
            else:
                sujet = m.group(1)
            valeurs = [None] if motif == "nul" else _constantes(m.group(m.lastindex))
            return (sujet, valeurs, None) if valeurs else None
    return None


def _sujet(texte: str) -> str:
    return texte[1:-1] if texte.startswith("(") else texte


def lire_simples(cat, regles: list) -> Optional[ReglesLues]:
    """Règles d'un seul niveau, « une classe par règle », sur un même sujet ; sinon None."""
    if any(x.find("rule") is not None or x.get("symbol") is None for x in regles):
        return None
    if all(not (x.get("filter") or "").strip() and x.get("else") != "1" for x in regles):
        if len(regles) > 1 or any(echelles(regles[0])) or regles[0].get("checkstate", "1") == "0":
            return None
        return ReglesLues("unique", "", [ClasseLue(regles[0].get("label") or "", list(regles))])
    sujets, classes, sinon = set(), [], []
    for x in regles:
        filtre = (x.get("filter") or "").strip()
        libelle = x.get("label") or ""
        if filtre.upper() == "ELSE" or x.get("else") == "1":
            sinon.append(ClasseLue(libelle, [x], defaut=True))
            continue
        lu = _filtre(cat, filtre)
        if lu is None:
            if x is regles[-1] and classes and len(sujets) == 1 and filtre == _reste(_entre(next(iter(sujets))), classes):
                sinon.append(ClasseLue(libelle, [x], defaut=True))
                continue
            return None
        sujet, valeurs, bornes = lu
        sujets.add(sujet)
        k = ClasseLue(libelle, [x], [[v] for v in valeurs or []], *(bornes or (None, None)))
        jumelle = next((c for c in classes if (c.valeurs, c.min, c.max) == (k.valeurs, k.min, k.max)), None)
        if jumelle is None:
            classes.append(k)
        else:
            if jumelle.regles[0].get("checkstate", "1") != x.get("checkstate", "1") or _se_touchent(jumelle.regles + [x]):
                return None
            jumelle.regles.append(x)
    if len(sujets) != 1 or len(sinon) > 1 or not classes:
        return None
    if any(k.min is not None for k in classes):
        if any(k.min is None for k in classes) or any(a.max != b.min for a, b in zip(classes, classes[1:])) or \
                any((">= " in (x.get("filter") or "")) != (k is classes[0]) for k in classes for x in k.regles) or sinon:
            return None
        return ReglesLues("classes", next(iter(sujets)), classes)
    vues = [v[0] for k in classes for v in k.valeurs]
    if len(set(vues)) != len(vues):
        return None  # une entité répond à plusieurs règles : voir regles.py
    return ReglesLues("categories", next(iter(sujets)), classes + sinon)


# -- écriture --------------------------------------------------------------------------------------
def _entre(sujet: str) -> str:
    return sujet if re.fullmatch(r'"(?:[^"]|"")+"', sujet) else f"({sujet})"


def _texte(v: str) -> str:
    return "'" + str(v).replace("'", "''") + "'"


def _condition(sujet: str, valeurs: list) -> str:
    if valeurs == [None]:
        return f"{sujet} IS NULL"
    textes = [_texte(v) for v in valeurs if v is not None]
    corps = f"{sujet} = {textes[0]}" if len(textes) == 1 else f"{sujet} IN ({', '.join(textes)})"
    return f"{corps} OR {sujet} IS NULL" if None in valeurs else corps


def _reste(sujet: str, classes: list) -> str:
    """Filtre des « autres valeurs » : ni les valeurs des classes, ni NULL si une classe le dessine."""
    valeurs = [v[0] for k in classes for v in k.valeurs]
    textes = ", ".join(_texte(v) for v in valeurs if v is not None)
    if None in valeurs:
        return f"{sujet} NOT IN ({textes})" if textes else f"{sujet} IS NOT NULL"
    return f"{sujet} IS NULL OR {sujet} NOT IN ({textes})"


def ecrire(ecrivain, r: ET.Element, rendu: Rendu, symboles: ET.Element, geometrie: str, ou: str) -> ET.Element:
    """Remplit <renderer-v2 type="RuleRenderer"> ; ecrivain : EcrivainQlr."""
    from .ecriture_qlr import _nombre, _symbole_vide, _uuid
    regles = ET.SubElement(r, "rules", key=_uuid(ou, "regles"))
    sujet = ""
    if rendu.type != "unique":
        sujet = ecrivain._attribut(rendu, ou)
        if len(rendu.champs) == 1 and not rendu.expression:
            sujet = '"' + sujet.replace('"', '""') + '"'
        sujet = _entre(sujet)

    def poser(classe: Classe, filtre: str, lieu: str) -> None:
        for s in [classe.symbole or _symbole_vide(geometrie)] + classe.variantes:
            n = str(len(symboles))
            attributs = {"key": _uuid(ou, "regle" + n), "symbol": n}
            if classe.etiquette:
                attributs["label"] = classe.etiquette
            if filtre:
                attributs["filter"] = filtre
            if s.echelle_max:
                attributs["scalemindenom"] = _nombre(s.echelle_max)
            if s.echelle_min:
                attributs["scalemaxdenom"] = _nombre(s.echelle_min)
            if not classe.visible:
                attributs["checkstate"] = "0"
            ET.SubElement(regles, "rule", attributs)
            symboles.append(ecrivain.ecrire_symbole(s, n, lieu))

    classes = [ClasseLue(k.etiquette, valeurs=[[ecrivain._valeur(v)] for v in k.valeurs]) for k in rendu.classes]
    for i, (k, c) in enumerate(zip(rendu.classes, classes)):
        lieu = f"{ou} > classe « {k.etiquette} »"
        if rendu.type == "unique":
            poser(k, "", ou)
        elif rendu.type == "categories":
            poser(k, _condition(sujet, [v[0] for v in c.valeurs] or [""]), lieu)
        else:
            poser(k, f"{sujet} {'>' if i else '>='} {_nombre(k.min, 12)} AND {sujet} <= {_nombre(k.max, 12)}", lieu)
    if rendu.symbole_defaut is not None:
        if rendu.type == "classes":
            ecrivain.rapport.perte(ou, "Symbole « autres valeurs » des classes : QGIS n'a pas d'équivalent pour les valeurs hors classes.")
        elif rendu.type == "categories":
            defaut: Symbole = rendu.symbole_defaut
            poser(Classe(defaut, rendu.etiquette_defaut), _reste(sujet, classes) if classes else "", ou + " > autres valeurs")
    r.append(symboles)
    return r
