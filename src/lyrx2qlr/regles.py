"""Ensemble de règles QGIS : ce qu'une entité reçoit vraiment, règle par règle et échelle par échelle.

QGIS dessine toutes les règles qui conviennent ; ArcGIS Pro ne donne qu'une classe à chaque entité. Ce module
cherche les combinaisons de filtres qui peuvent être vraies ensemble (deux filtres comme « type = 1 » et
« type = 2 » s'excluent) et simule QGIS pour chacune : une combinaison devient une classe, dont le symbole
empile ceux des règles dessinées. Avec des échelles propres aux règles, une classe a un symbole par plage.

Comportement de QGIS (vérifié dans QGIS 3.44) : une règle « ELSE » ne dessine que si aucune règle sœur n'a
retenu l'entité ; une sœur décochée, ou hors de ses échelles avec un symbole, compte comme l'ayant retenue, et un
groupe sans symbole aussi dès qu'un de ses enfants l'a retenue.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from . import syntaxe

MAX_COMBINAISONS = 400  # essayées
MAX_FORMES = 64         # cas distincts (« OU ») gardés pour juger une combinaison
_NOMBRE = re.compile(r"-?\d{1,30}(?:\.\d{1,30})?")
_INVERSE = {"=": "<>", "<>": "=", "<": ">=", ">=": "<", ">": "<=", "<=": ">"}
_RETOURNE = {"=": "=", "<>": "<>", "<": ">", ">": "<", "<=": ">=", ">=": "<="}


@dataclass
class Regle:
    """Une règle QGIS ; symbole = position du symbole lu, ou None."""
    filtre: Optional[tuple] = None  # arbre de syntaxe.py, None = pas de filtre
    libelle: str = ""
    sinon: bool = False
    active: bool = True
    symbole: Optional[int] = None
    bas: float = 0.0                 # dénominateur le plus zoomé où elle dessine
    haut: float = float("inf")       # le plus dézoomé
    parent: Optional["Regle"] = None
    enfants: list["Regle"] = field(default_factory=list)

    _cle: Optional[str] = field(default=None, repr=False)

    def cle(self) -> Optional[str]:
        """Texte du filtre, qui ne change plus après la lecture : gardé, il est demandé très souvent."""
        if self._cle is None and self.filtre is not None:
            self._cle = syntaxe.ecrire_qgis(self.filtre)
        return self._cle

    def lignee(self) -> list["Regle"]:
        return (self.parent.lignee() if self.parent else []) + [self]

    def nom(self) -> str:
        return " / ".join(r.libelle for r in self.lignee() if r.libelle)


# -- filtres qui s'excluent ------------------------------------------------------------------------
@dataclass(frozen=True)
class _Domaine:
    """Ce qu'un filtre vrai impose à une même grandeur (un champ, le plus souvent)."""
    valeurs: Optional[frozenset] = None
    exclues: frozenset = frozenset()
    bas: tuple = (float("-inf"), 0)  # (borne, 1 si elle est exclue)
    haut: tuple = (float("inf"), 0)  # (borne, -1 si elle est exclue)
    nul: bool = False

    def _garde(self, v) -> bool:
        return v not in self.exclues and (not isinstance(v, float) or (self.bas <= (v, 0) <= self.haut))

    def et(self, o: "_Domaine") -> Optional["_Domaine"]:
        if self.nul != o.nul:
            return None
        valeurs = self.valeurs if o.valeurs is None else o.valeurs if self.valeurs is None else self.valeurs & o.valeurs
        d = _Domaine(valeurs, self.exclues | o.exclues, max(self.bas, o.bas), min(self.haut, o.haut), self.nul)
        if d.valeurs is not None:
            d = _Domaine(frozenset(v for v in d.valeurs if d._garde(v)), d.exclues, d.bas, d.haut, d.nul)
            return d if d.valeurs else None
        return d if d.bas <= d.haut and not (d.bas[0] == d.haut[0] and (d.bas[1] or d.haut[1])) else None

    def dans(self, o: "_Domaine") -> bool:
        """Toute valeur de self convient aussi à o (False dans le doute)."""
        if self.nul or o.nul:
            return self.nul == o.nul
        if self.valeurs is not None:
            borne = o.bas != (float("-inf"), 0) or o.haut != (float("inf"), 0)
            return all((o.valeurs is None or v in o.valeurs) and o._garde(v) and (isinstance(v, float) or not borne)
                       for v in self.valeurs)
        return o.valeurs is None and self.bas >= o.bas and self.haut <= o.haut and \
            all(v in self.exclues or (isinstance(v, float) and not self.bas <= (v, 0) <= self.haut) for v in o.exclues)


def _valeur(n):
    """Constante d'un filtre : nombre (écrit tel quel ou en texte, QGIS les compare pareil) ou texte ; sinon None."""
    while n[0] == "par":
        n = n[1]
    texte = n[1] if n[0] in ("txt", "num") else "-" + n[1][1] if n[0] == "moins" and n[1][0] == "num" else None
    if texte is None:
        return None
    return float(texte) if _NOMBRE.fullmatch(texte.strip()) else texte


def _comparaison(op: str, valeur) -> _Domaine:
    if op == "=":
        return _Domaine(frozenset([valeur]))
    if op == "<>":
        return _Domaine(exclues=frozenset([valeur]))
    if op[0] == "<":
        return _Domaine(haut=(valeur, 0 if op == "<=" else -1))
    return _Domaine(bas=(valeur, 0 if op == ">=" else 1))


class _TropDeCas(Exception):
    pass


def _joindre(a: list[dict], b: list[dict]) -> list[dict]:
    """Formes possibles de « a ET b », sans celles qui se contredisent."""
    if len(a) * len(b) > MAX_FORMES ** 2 // 4:
        raise _TropDeCas
    formes = []
    for x in a:
        for y in b:
            z = dict(x)
            for cle, d in y.items():
                commun = z[cle].et(d) if cle in z else d
                if commun is None:
                    break
                z[cle] = commun
            else:
                if z not in formes:
                    formes.append(z)
    return formes


def formes(n) -> list[dict]:
    """Filtre → ses cas possibles, chacun {grandeur: domaine}. Liste vide : jamais vrai."""
    try:
        return _formes(n, False)
    except _TropDeCas:
        return _quelconque(n, False)


def _quelconque(n, nie: bool) -> list[dict]:
    """Condition non analysée : elle ne contredit que son contraire."""
    return [{"? " + syntaxe.ecrire_qgis(n): _Domaine(frozenset([not nie]))}]


def _formes(n, nie: bool) -> list[dict]:
    s = n[0]
    if s == "par":
        return _formes(n[1], nie)
    if s == "non":
        return _formes(n[1], not nie)
    if s == "bool":
        return [{}] if n[1] != nie else []
    if s == "bin" and n[1].upper() in ("AND", "OR"):
        a, b = _formes(n[2], nie), _formes(n[3], nie)
        if (n[1].upper() == "AND") != nie:
            return _joindre(a, b)
        if len(a) + len(b) > MAX_FORMES:
            raise _TropDeCas
        return a + [x for x in b if x not in a]
    op = {"!=": "<>", "==": "="}.get(n[1], n[1]) if s == "bin" else None
    if op in _INVERSE:
        a, b = _valeur(n[2]), _valeur(n[3])
        sujet, valeur = (n[2], b) if a is None else (n[3], a)
        if (a is None) != (b is None) and (op in ("=", "<>") or isinstance(valeur, float)):  # ordre de textes : non analysé
            op = op if a is None else _RETOURNE[op]
            return [{syntaxe.ecrire_qgis(sujet): _comparaison(_INVERSE[op] if nie else op, valeur)}]
    if s == "dans":
        valeurs = [_valeur(x) for x in n[2]]
        if None not in valeurs:
            ens = frozenset(valeurs)
            return [{syntaxe.ecrire_qgis(n[1]): _Domaine(exclues=ens) if n[3] != nie else _Domaine(ens)}]
    if s == "estnul":
        return [{syntaxe.ecrire_qgis(n[1]): _Domaine(nul=n[2] == nie)}]
    if s == "comme":
        n, nie = ("comme", n[1], n[2], False), nie != n[3]
    return _quelconque(n, nie)


def _implique(cas: list[dict], autre: list[dict]) -> bool:
    return all(any(all(cle in x and x[cle].dans(d) for cle, d in y.items()) for y in autre) for x in cas)


# -- simulation de QGIS ----------------------------------------------------------------------------
def _aplatir(regles: list[Regle]) -> list[Regle]:
    """Dans l'ordre de la liste, enfants avant leur parent, « ELSE » après ses sœurs."""
    sortie = []
    for r in sorted(regles, key=lambda r: r.sinon):
        sortie += _aplatir(r.enfants) + [r]
    return sortie


def dessinees(regles: list[Regle], vrais: frozenset, echelle: float) -> list[Regle]:
    """Règles dessinées par QGIS, dans l'ordre du dessin, pour une entité dont les filtres « vrais » sont remplis."""
    def une(r: Regle, pile: list) -> str:
        if r.filtre is not None and r.cle() not in vrais:
            return "ecartee"
        if not r.active:
            return "inactive"
        if not r.bas <= echelle <= r.haut:
            return "inactive" if r.symbole is not None or plusieurs(r.enfants, []) != "ecartee" else "ecartee"
        if r.symbole is not None:
            pile.append(r)
        etat = plusieurs(r.enfants, pile)
        return "dessinee" if r.symbole is not None else etat

    def plusieurs(liste: list[Regle], pile: list) -> str:
        etats = [une(r, pile) for r in liste if not r.sinon]
        if all(e == "ecartee" for e in etats):
            etats += [une(r, pile) for r in liste if r.sinon]
        return "dessinee" if "dessinee" in etats else "inactive" if "inactive" in etats else "ecartee"
    pile: list[Regle] = []
    plusieurs(regles, pile)
    return pile


@dataclass
class Combinaison:
    """Une classe à écrire : condition, règles dessinées par plage d'échelles [(bas, haut, règles)]."""
    vrais: frozenset
    condition: Optional[tuple]
    plages: list[tuple]
    ordre: int
    regles: list[Regle] = field(default_factory=list)  # toutes, dans l'ordre du fichier
    masquee: Optional[Regle] = None  # rien n'est dessiné parce que cette règle est décochée

    def libelle(self) -> str:
        vues = {id(r): r for _, _, p in self.plages for r in p} or ({id(self.masquee): self.masquee} if self.masquee else {})
        vues = [r for r in self.regles if id(r) in vues]
        parents = {id(a) for r in vues for a in r.lignee()[:-1]}
        return " + ".join(dict.fromkeys(r.nom() or r.cle() or "" for r in vues if id(r) not in parents))


def combiner(regles: list[Regle]) -> tuple[list[Combinaison], Combinaison, bool]:
    """(classes, la première condition remplie l'emporte ; ce que reçoivent les autres entités ; exact).

    exact est faux quand les règles se recouvrent trop : chaque règle a alors sa classe, et une entité qui répond
    à plusieurs règles ne reçoit que la première."""
    toutes = _aplatir(regles)
    for r in toutes:  # une règle décochée ne compte que devant une « ELSE »
        if not r.active:
            r.enfants = []
    toutes = _aplatir(regles)
    filtres, arbres, cas = [], {}, {}
    for r in toutes:
        c = r.cle()
        if c is not None and c not in arbres:
            filtres.append(c)
            arbres[c], cas[c] = r.filtre, formes(r.filtre)
    # Un filtre n'est évalué que si ceux des règles parentes sont vrais.
    exiges = {c: {frozenset(a.cle() for a in r.lignee()[:-1] if a.filtre is not None) for r in toutes if r.cle() == c}
              for c in filtres}
    hauteur = {c: max(len(r.lignee()) for r in toutes if r.cle() == c) for c in filtres}
    ordre_essai = sorted(filtres, key=lambda c: hauteur[c])
    rang = {c: i for i, c in enumerate(ordre_essai)}
    # Seules les échelles des règles dont le filtre est rempli comptent : sans cela, le calcul est en n³.
    avec_echelles = [(r, r.cle()) for r in toutes if r.bas > 0 or r.haut < float("inf")]

    def plages(vrais: frozenset) -> list[tuple]:
        sortie: list[tuple] = []
        limites = sorted({0.0, float("inf")} | {b for r, c in avec_echelles if c is None or c in vrais for b in (r.bas, r.haut) if b > 0})
        for bas, haut in zip(limites, limites[1:]):
            milieu = (bas + haut) / 2 if haut < float("inf") else bas * 2 + 1
            p = dessinees(regles, vrais, milieu)
            if p and sortie and sortie[-1][1] == bas and [id(r) for r in sortie[-1][2]] == [id(r) for r in p]:
                sortie[-1] = (sortie[-1][0], haut, p)
            elif p:
                sortie.append((bas, haut, p))
        return sortie

    def fabriquer(vrais: frozenset) -> Combinaison:
        condition = None
        noms: set[str] = set()
        for r in toutes:
            chaine = [a for a in r.lignee() if a.filtre is not None]
            if chaine and all(a.cle() in vrais for a in chaine):
                for a in chaine:
                    if a.cle() not in noms:
                        noms.add(a.cle())
                        condition = syntaxe.et(condition, a.filtre)
        rangs = [i for i, r in enumerate(toutes) if r.filtre is not None and r.cle() in vrais]
        pl = plages(vrais)
        masquee = None if pl else next((toutes[i] for i in rangs if not toutes[i].active and toutes[i].symbole is not None), None)
        return Combinaison(vrais, condition, pl, min(rangs, default=0), toutes, masquee)

    possibles: Optional[list] = []
    essais, essais_max = 0, max(MAX_COMBINAISONS, 2 * len(filtres))

    def essayer(i: int, vrais: frozenset, etat: list[dict]) -> None:
        nonlocal possibles, essais
        if possibles is None:
            return
        if i == len(ordre_essai):
            essais += 1
            if essais > essais_max:
                possibles = None
                return
            # Le même filtre peut être ailleurs au-dessus de son parent : vérifié ici, quand tous sont choisis.
            manque = any(not any(e <= vrais for e in exiges[c]) for c in vrais) or any(c not in vrais and any(e <= vrais for e in exiges[c]) and _implique(etat, cas[c]) for c in filtres)
            if vrais and not manque:
                possibles.append(vrais)
            return
        c = ordre_essai[i]
        if any(all(x in vrais or rang[x] > i for x in e) for e in exiges[c]):
            try:
                suite = _joindre(etat, cas[c])
            except _TropDeCas:
                suite = etat  # condition élargie : au pire une classe de trop
            if suite:
                essayer(i + 1, vrais | {c}, suite)
        essayer(i + 1, vrais, etat)

    autres = fabriquer(frozenset())
    if len(ordre_essai) <= 300:
        essayer(0, frozenset(), [{}])
    else:
        possibles = None

    def identite(k: Combinaison):
        return [(b, h, [id(r) for r in p]) for b, h, p in k.plages]
    if possibles is not None:
        gardees: list[Combinaison] = []
        for vrais in sorted(possibles, key=len):
            k = fabriquer(vrais)
            recue = next((g for g in sorted(gardees, key=lambda g: (-len(g.vrais), g.ordre)) if g.vrais < vrais), autres)
            if identite(recue) != identite(k):
                gardees.append(k)
        if len(gardees) <= max(60, 3 * len(toutes)):
            return sorted(gardees, key=lambda g: (-len(g.vrais), g.ordre)), autres, True
    # Trop de recouvrements : une classe par règle, dans l'ordre
    gardees = []
    for r in toutes:
        vrais = frozenset(a.cle() for a in r.lignee() if a.filtre is not None)
        if vrais and all(k.vrais != vrais for k in gardees) and (r.symbole is not None or not r.active):
            k = fabriquer(vrais)
            if k.plages or not r.active:
                gardees.append(k)
    return gardees, autres, False
