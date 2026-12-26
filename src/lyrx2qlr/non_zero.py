"""Remplissage d'un tracé SVG selon la règle « non nulle », récrit pour la règle « pair-impair » d'ArcGIS.

Les deux règles ne diffèrent que là où le tracé entoure deux fois (quatre fois…) la même zone : étoile qui se
recoupe, contours qui se chevauchent dans le même sens. On coupe alors les contours à leurs croisements, on
compte de chaque côté de chaque morceau combien de fois la zone est entourée, et on ne garde que les morceaux
entre « entouré » et « pas entouré » : le bord exact de la zone remplie, sans recouvrement.

Bibliothèque standard seulement.
"""
from __future__ import annotations

import math
from typing import Optional

from .dessins import aplati


class _TropLong(Exception):
    pass


def remplir(contours: list, limite: int) -> tuple[Optional[list], int]:
    """Contours d'un tracé SVG → (contours à lire en pair-impair, travail fait).

    Les contours sont rendus tels quels (le même objet) quand les deux règles donnent le même dessin, et None
    quand le tracé est trop complexe pour le savoir avec ce travail (« limite »)."""
    if sum(len(c) for c in contours) < 5 and len(contours) == 1 and all(len(p) == 2 for p in contours[0]):
        return contours, 1  # un triangle
    if limite <= 0:
        return None, 0
    calcul = _Calcul(contours, 8, limite)
    try:
        resultat = calcul.lire()
        if resultat is None:  # il faut couper : les courbes sont suivies de plus près
            fin = _Calcul(contours, 24, limite)
            fin.travail += calcul.travail
            calcul = fin
            resultat = calcul.lire() or calcul.couper()
    except _TropLong:
        return None, calcul.travail
    return resultat, calcul.travail


class _Calcul:
    def __init__(self, contours: list, morceaux: int, limite: int):
        self.contours = contours
        self.limite = limite
        self.anneaux = [self._propre(aplati(c, morceaux)) for c in contours]
        xs = [p[0] for a in self.anneaux for p in a]
        ys = [p[1] for a in self.anneaux for p in a]
        self.cote = max(max(xs) - min(xs), max(ys) - min(ys)) or 1.0
        self.pres = self.cote * 1e-7  # deux points plus proches que cela se confondent
        # segment : (x min, x max, y min, y max, a, b, anneau, rang)
        self.segments = []
        for i, anneau in enumerate(self.anneaux):
            for j, a in enumerate(anneau):
                b = anneau[(j + 1) % len(anneau)]
                if a != b:
                    self.segments.append((min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1]), a, b, i, j))
        self.travail = len(self.segments)

    @staticmethod
    def _propre(points: list) -> list:
        propres: list = []
        for p in points:
            p = (float(p[0]), float(p[1]))
            if not propres or p != propres[-1]:
                propres.append(p)
        while len(propres) > 1 and propres[0] == propres[-1]:
            propres.pop()
        return propres

    def _compter(self, nombre: int) -> None:
        self.travail += nombre
        if self.travail > self.limite:
            raise _TropLong

    # -- croisements ------------------------------------------------------------
    def _croisements(self) -> dict:
        """(anneau, rang du segment) → positions (0 à 1) où un autre morceau de tracé le touche ou le coupe."""
        coupes: dict = {}
        tries = sorted(self.segments)
        actifs: list = []
        for s in tries:
            self._compter(len(actifs) + 1)
            actifs = [t for t in actifs if t[1] >= s[0] - self.pres]
            for t in actifs:
                if t[3] >= s[2] - self.pres and t[2] <= s[3] + self.pres:
                    self._compter(10)
                    self._croiser(s, t, coupes)
            actifs.append(s)
        return coupes

    def _croiser(self, s: tuple, t: tuple, coupes: dict) -> None:
        a, b, c, d = s[4], s[5], t[4], t[5]
        voisins = s[6] == t[6] and (b == c or a == d)
        ux, uy, vx, vy = b[0] - a[0], b[1] - a[1], d[0] - c[0], d[1] - c[1]
        touche = False
        for p, (q, r, wx, wy, autre, moi) in ((c, (a, b, ux, uy, s, t)), (d, (a, b, ux, uy, s, t)),
                                              (a, (c, d, vx, vy, t, s)), (b, (c, d, vx, vy, t, s))):
            if voisins and (p == q or p == r):  # le sommet commun de deux segments qui se suivent
                continue
            position = ((p[0] - q[0]) * wx + (p[1] - q[1]) * wy) / (wx * wx + wy * wy)
            if -1e-12 <= position <= 1 + 1e-12 and \
                    math.hypot(p[0] - q[0] - position * wx, p[1] - q[1] - position * wy) <= self.pres:
                coupes.setdefault((autre[6], autre[7]), []).append((min(max(position, 0.0), 1.0), p))
                coupes.setdefault((moi[6], moi[7]), []).append((0.0 if p is moi[4] else 1.0, p))
                touche = True
        if touche or voisins:
            return
        d_ = ux * vy - uy * vx
        if not d_:
            return
        e = ((c[0] - a[0]) * vy - (c[1] - a[1]) * vx) / d_
        f = ((c[0] - a[0]) * uy - (c[1] - a[1]) * ux) / d_
        if 0 < e < 1 and 0 < f < 1:
            p = (a[0] + e * ux, a[1] + e * uy)
            coupes.setdefault((s[6], s[7]), []).append((e, p))
            coupes.setdefault((t[6], t[7]), []).append((f, p))

    def _pieces(self) -> None:
        """Contours coupés à chaque croisement : (points, anneau, tours à gauche, tours à droite)."""
        coupes = self._croisements()
        self.croises = bool(coupes)
        self.pieces = []
        for i, anneau in enumerate(self.anneaux):
            if len(anneau) < 2:
                continue
            suite: list = []  # (point, coupe ici ?)
            for j, a in enumerate(anneau):
                marques = sorted(coupes.get((i, j), ()))
                suite.append((a, any(m[0] == 0 for m in marques)))
                suite += [(p, True) for position, p in marques if 0 < position < 1]
                if any(m[0] == 1 for m in marques):  # la fin du segment est le début du suivant
                    coupes.setdefault((i, (j + 1) % len(anneau)), []).append((0.0, anneau[(j + 1) % len(anneau)]))
                    if j == len(anneau) - 1:
                        suite[0] = (suite[0][0], True)
            debut = next((n for n, (_, coupe) in enumerate(suite) if coupe), None)
            if debut is None:
                self._ajouter_piece([p for p, _ in suite] + [suite[0][0]], i)
                continue
            suite = suite[debut:] + suite[:debut + 1]
            courante = [suite[0][0]]
            for p, coupe in suite[1:]:
                courante.append(p)
                if coupe:
                    self._ajouter_piece(courante, i)
                    courante = [p]

    def _ajouter_piece(self, points: list, anneau: int) -> None:
        longueur, a, b = max((math.hypot(q[0] - p[0], q[1] - p[1]), p, q) for p, q in zip(points, points[1:]))
        if longueur <= self.pres * 2:
            return
        x, y = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        ecart = min(self.cote * 1e-6, longueur / 4)
        nx, ny = -(b[1] - a[1]) / longueur * ecart, (b[0] - a[0]) / longueur * ecart
        self.pieces.append((points, anneau, self._tours(x + nx, y + ny), self._tours(x - nx, y - ny)))

    def _tours(self, x: float, y: float) -> int:
        """Combien de fois le tracé entoure ce point (positif dans le sens direct)."""
        self._compter(len(self.segments) // 4 + 1)
        tours = 0
        for _, xmax, ymin, ymax, a, b, _, _ in self.segments:
            if ymin <= y < ymax and x < xmax and x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
                tours += 1 if b[1] > a[1] else -1
        return tours

    # -- résultat -----------------------------------------------------------------
    def lire(self) -> Optional[list]:
        """Contours d'origine s'ils suffisent (tous, ou ceux du bord), ou None s'il faut les couper."""
        self._pieces()
        if not any(n and n % 2 == 0 for _, _, gauche, droite in self.pieces for n in (gauche, droite)):
            return self.contours
        if self.croises:
            return None
        return [self.contours[i] for _, i, gauche, droite in self.pieces if (gauche == 0) != (droite == 0)]

    def _cle(self, p: tuple) -> tuple:
        pas = self.cote * 1e-5
        return round(p[0] / pas), round(p[1] / pas)

    def couper(self) -> Optional[list]:
        """Bord de la zone remplie, fait des morceaux de contours mis bout à bout."""
        vues, departs = set(), {}
        for points, _, gauche, droite in self.pieces:
            if (gauche == 0) == (droite == 0):
                continue
            if not gauche:  # la zone remplie toujours à gauche
                points = points[::-1]
            cle = tuple(sorted({self._cle(points[0]), self._cle(points[-1])})), self._cle(points[len(points) // 2])
            if cle in vues and len(points) <= 3:  # deux contours posés l'un sur l'autre
                continue
            vues.add(cle)
            departs.setdefault(self._cle(points[0]), []).append(points)
        contours = []
        while departs:
            depart, liste = next(iter(departs.items()))
            contour = list(liste[-1][:1])
            ici = depart
            while True:
                liste = departs.get(ici)
                if not liste:
                    return None  # morceaux qui ne se rejoignent pas : on ne devine pas
                piece = liste.pop()
                if not liste:
                    del departs[ici]
                contour += piece[1:]
                ici = self._cle(piece[-1])
                if ici == depart:
                    break
            contours.append([list(p) for p in contour])
        return contours
