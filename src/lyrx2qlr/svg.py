"""Lecture et écriture du SVG d'un marqueur QGIS, vers et depuis le dessin neutre (voir dessins.py).

La lecture reçoit l'élément racine déjà lu par xml_sur.lire. Aucun lien externe n'est suivi ; les scripts,
les images et les contenus étrangers sont laissés de côté. Le SVG écrit est refait depuis le dessin : rien
du SVG d'origine n'y passe. Ce qui n'est pas repris est rendu dans les « notes », jamais en silence.

Bibliothèque standard seulement.
"""
from __future__ import annotations

import json
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from .dessins import (DEMI_COTE, IDENTITE, MAX_GRAPHIQUES, MAX_POINTS, DessinRefuse, Matrice, appliquer,
                      arc_beziers, arrondi, bornes, composer, graphique, normaliser, traits_fixes)
from .non_zero import remplir

COTE = 2 * DEMI_COTE
MAX_PROFONDEUR = 32
MAX_STYLE = 100_000  # caractères d'une feuille de style
MAX_REGLES = 500
MAX_TRANSFORMATION = 10_000  # caractères d'un attribut « transform »
MAX_TRAVAIL = 1_500_000  # calculs de remplissage pour tous les SVG d'un fichier : environ une demi-seconde
DEBORDEMENT = 1  # ce qui sort du cadre du SVG sans qu'on le voie, pour un dessin de 100 de côté

_NOMBRE = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_PARAMETRE = re.compile(r"param\(\s*([\w-]+)\s*\)\s*(.*)", re.S)
_LONGUEUR = re.compile(rf"\s*({_NOMBRE})\s*(px|pt|mm|cm|in|pc|%)?")
_PIXELS = {None: 1, "px": 1, "pt": 4 / 3, "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96, "pc": 16}

# Attributs de style transmis aux éléments contenus
_STYLES = ("fill", "stroke", "stroke-width", "fill-opacity", "stroke-opacity", "fill-rule", "color", "display",
           "visibility", "stroke-dasharray", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit")
_STYLES_PROPRES = ("opacity", "clip-path", "mask", "filter")
_TEXTES = {"path": "d", "polyline": "points", "polygon": "points"}  # attribut qui décrit la forme
_SANS_DESSIN = {"defs", "metadata", "title", "desc", "symbol", "clipPath", "mask", "pattern", "marker", "linearGradient",
                "radialGradient", "filter", "script", "style", "namedview", "RDF"}
_PERDUS = {"text": "texte du SVG non repris", "image": "image du SVG non reprise",
           "foreignObject": "contenu étranger du SVG non repris"}
_JOINTURES = {"miter": "angle", "bevel": "biseau", "round": "rond"}
_BOUTS = {"butt": "plat", "square": "carre", "round": "rond"}
_MOTS = {"plat": "butt", "carre": "square", "rond": "round", "angle": "miter", "biseau": "bevel"}


@lru_cache(maxsize=1)
def _noms_de_couleurs() -> dict:
    with open(Path(__file__).parent / "catalogues" / "couleurs_svg.json", encoding="utf-8") as f:
        return json.load(f)["noms"]


# == valeurs ===========================================================================================
def nombres(texte: Optional[str]) -> list[float]:
    return [float(x) for x in re.findall(_NOMBRE, texte or "")]


def longueur(texte: Optional[str], defaut: float = 0.0, reference: float = 100.0) -> float:
    """Longueur en unités du SVG ; un pourcentage se compte sur « reference »."""
    m = _LONGUEUR.match(texte or "")
    if not m:
        return defaut
    if m.group(2) == "%":
        return float(m.group(1)) * reference / 100
    return float(m.group(1)) * _PIXELS[m.group(2)]


def transformation(texte: Optional[str]) -> Matrice:
    """Attribut « transform » → matrice."""
    matrice = IDENTITE
    for bloc in (texte or "")[:MAX_TRANSFORMATION].split(")"):
        if "(" not in bloc:
            continue
        nom, arguments = bloc.split("(", 1)
        nom = nom.strip(" ,\t\r\n")
        v = nombres(arguments)
        if not v:
            continue
        if nom == "matrix" and len(v) == 6:
            etape = tuple(v)
        elif nom == "translate":
            etape = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0)
        elif nom == "scale":
            etape = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif nom == "rotate":
            co, si = math.cos(math.radians(v[0])), math.sin(math.radians(v[0]))
            etape = (co, si, -si, co, 0, 0)
            if len(v) == 3:
                etape = composer(composer((1, 0, 0, 1, v[1], v[2]), etape), (1, 0, 0, 1, -v[1], -v[2]))
        elif nom == "skewX":
            etape = (1, 0, math.tan(math.radians(v[0])), 1, 0, 0)
        elif nom == "skewY":
            etape = (1, math.tan(math.radians(v[0])), 0, 1, 0, 0)
        else:
            continue
        matrice = composer(matrice, etape)
    return matrice


def couleur(texte: Optional[str], courante: Optional[list] = None) -> tuple[Optional[list], bool]:
    """Couleur SVG → ([r, v, b, a] ou None pour « aucune », couleur reconnue)."""
    t = (texte or "").strip().lower()
    if t in ("", "none", "transparent"):
        return None, True
    if t == "currentcolor":
        return list(courante or [0, 0, 0, 255]), True
    t = _noms_de_couleurs().get(t, t)
    if re.fullmatch(r"#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})", t):
        chiffres = t[1:] if len(t) > 5 else "".join(c * 2 for c in t[1:])
        valeurs = [int(chiffres[i:i + 2], 16) for i in range(0, len(chiffres), 2)]
        return (valeurs + [255])[:4], True
    m = re.match(r"rgba?\(([^)]*)\)", t)
    if m:
        v = re.findall(rf"({_NOMBRE})\s*(%?)", m.group(1))
        if len(v) >= 3:
            rvb = [float(x) * (2.55 if pourcent else 1) for x, pourcent in v[:3]]
            alpha = float(v[3][0]) * (2.55 if v[3][1] else 255) if len(v) > 3 else 255
            return [round(max(0, min(255, x))) for x in (*rvb, alpha)], True
    return [0, 0, 0, 255], False


# == tracé (attribut « d ») ============================================================================
class _FinDuTrace(Exception):
    """Tracé fautif : le SVG demande de dessiner ce qui précède l'erreur."""


class _LecteurTrace:
    """Lit un attribut « d ». Les drapeaux d'un arc peuvent être collés aux nombres (« a1 1 0 01.5.5 »)."""

    _separateurs = re.compile(r"[\s,]*")
    _nombre = re.compile(_NOMBRE)

    def __init__(self, texte: str):
        self.texte = texte
        self.i = 0
        self.x = self.y = 0.0
        self.x_debut = self.y_debut = 0.0
        self.controle = (0.0, 0.0)  # dernier point de contrôle, pour les courbes enchaînées (S, T)
        self.precedente = ""
        self.contours: list = []  # [points, fermé]
        self.courant: Optional[list] = None
        self.commandes = 0  # lues : le travail fait, même pour un tracé qui ne dessine rien

    def lire(self) -> list:
        commande = ""
        try:
            while self._reste():
                self.commandes += 1
                if self.commandes > MAX_POINTS:
                    raise DessinRefuse("SVG trop complexe")
                if self.texte[self.i].isalpha():
                    commande = self.texte[self.i]
                    self.i += 1
                elif commande in ("", "Z", "z"):
                    break
                self._executer(commande)
                self.precedente = commande.upper()
                if commande in "Mm":  # les points qui suivent un « M » sont des segments
                    commande = "l" if commande == "m" else "L"
        except _FinDuTrace:
            pass
        return [c for c in self.contours if len(c[0]) > 1]

    def _reste(self) -> bool:
        self.i = self._separateurs.match(self.texte, self.i).end()
        return self.i < len(self.texte)

    def _lire_nombre(self) -> float:
        self._reste()
        m = self._nombre.match(self.texte, self.i)
        if not m:
            raise _FinDuTrace
        self.i = m.end()
        return float(m.group())

    def _lire_drapeau(self) -> bool:
        if not self._reste() or self.texte[self.i] not in "01":
            raise _FinDuTrace
        self.i += 1
        return self.texte[self.i - 1] == "1"

    def _lire_point(self, relatif: bool) -> tuple[float, float]:
        x = self._lire_nombre()
        y = self._lire_nombre()
        return (self.x + x, self.y + y) if relatif else (x, y)

    def _ajouter(self, points: list) -> None:
        if self.courant is None:
            self.courant = [[self.x, self.y]]
            self.contours.append([self.courant, False])
        self.courant += points
        self.x, self.y = points[-1][:2]

    def _executer(self, commande: str) -> None:
        c = commande.upper()
        relatif = commande.islower()
        if c == "Z":
            if self.courant is not None:
                self.contours[-1][1] = True
            self.x, self.y, self.courant = self.x_debut, self.y_debut, None
        elif c == "M":
            self.x, self.y = self._lire_point(relatif)
            self.x_debut, self.y_debut, self.courant = self.x, self.y, None
        elif c == "L":
            self._ajouter([list(self._lire_point(relatif))])
        elif c == "H":
            self._ajouter([[self._lire_nombre() + (self.x if relatif else 0), self.y]])
        elif c == "V":
            self._ajouter([[self.x, self._lire_nombre() + (self.y if relatif else 0)]])
        elif c in ("C", "S"):
            c1 = self._lire_point(relatif) if c == "C" else self._reflet("CS")
            c2 = self._lire_point(relatif)
            fin = self._lire_point(relatif)
            self._ajouter([[*fin, *c1, *c2]])
            self.controle = c2
        elif c in ("Q", "T"):
            q = self._lire_point(relatif) if c == "Q" else self._reflet("QT")
            fin = self._lire_point(relatif)
            c1 = [self.x + 2 / 3 * (q[0] - self.x), self.y + 2 / 3 * (q[1] - self.y)]
            c2 = [fin[0] + 2 / 3 * (q[0] - fin[0]), fin[1] + 2 / 3 * (q[1] - fin[1])]
            self._ajouter([[*fin, *c1, *c2]])
            self.controle = q
        elif c == "A":
            rx, ry, rotation = abs(self._lire_nombre()), abs(self._lire_nombre()), self._lire_nombre()
            grand, horaire = self._lire_drapeau(), self._lire_drapeau()
            fin = self._lire_point(relatif)
            points = _arc_svg((self.x, self.y), fin, rx, ry, rotation, grand, horaire)
            if points:
                self._ajouter(points)
        else:
            raise _FinDuTrace

    def _reflet(self, commandes: str) -> tuple[float, float]:
        """Premier point de contrôle d'une courbe enchaînée : le reflet du dernier."""
        if self.precedente and self.precedente in commandes:
            return 2 * self.x - self.controle[0], 2 * self.y - self.controle[1]
        return self.x, self.y


def _arc_svg(debut: tuple, fin: tuple, rx: float, ry: float, rotation: float, grand: bool, horaire: bool) -> list:
    """Arc d'ellipse du SVG (extrémités et rayons) → points de Bézier. Les calculs passent par des rapports
    (u, v) : des rayons énormes ou minuscules ne font pas déborder les nombres."""
    if fin == debut:
        return []
    if rx == 0 or ry == 0:
        return [list(fin)]
    if not all(math.isfinite(v) for v in (*debut, *fin, rx, ry, rotation)):
        raise DessinRefuse("coordonnée hors limites")
    co, si = math.cos(math.radians(rotation)), math.sin(math.radians(rotation))
    dx, dy = (debut[0] - fin[0]) / 2, (debut[1] - fin[1]) / 2
    u = (co * dx + si * dy) / rx
    v = (-si * dx + co * dy) / ry
    ecart = math.hypot(u, v)
    if not math.isfinite(ecart):
        raise DessinRefuse("arc de rayon hors limites")
    if ecart == 0 or (ecart < 1e-6 and not grand):  # rayon immense : un segment droit
        return [list(fin)]
    if ecart > 1:  # rayons trop petits pour joindre les deux points : agrandis juste assez
        rx, ry, u, v, ecart = rx * ecart, ry * ecart, u / ecart, v / ecart, 1.0
    q = math.sqrt(max(0.0, 1 - ecart * ecart)) / ecart * (-1 if grand == horaire else 1)
    cx, cy = q * rx * v, -q * ry * u
    t0 = math.atan2(v + q * u, u - q * v)
    etendue = math.atan2(-v + q * u, -u - q * v) - t0
    if horaire and etendue < 0:
        etendue += 2 * math.pi
    elif not horaire and etendue > 0:
        etendue -= 2 * math.pi
    centre = co * cx - si * cy + (debut[0] + fin[0]) / 2, si * cx + co * cy + (debut[1] + fin[1]) / 2
    points = arc_beziers(*centre, rx * co, rx * si, -ry * si, ry * co, t0, etendue)
    points[-1][:2] = fin
    return points


def tracer(texte: Optional[str]) -> list:
    """Attribut « d » → [(points, fermé)]."""
    return [(points, ferme) for points, ferme in _LecteurTrace(texte or "").lire()]


def _polygone(texte: str, ferme: bool) -> list:
    v = nombres(texte)
    points = [[x, y] for x, y in zip(v[::2], v[1::2])]
    return [(points, ferme)] if len(points) > 1 else []


# Gardés d'un SVG à l'autre : le même symbole revient souvent, avec d'autres couleurs. Ne pas modifier le résultat.
@lru_cache(maxsize=32)
def _forme(nom: str, texte: str) -> tuple[list, int]:
    """Tracé ou polygone → ([(points, fermé)], travail fait)."""
    if nom != "path":
        return _polygone(texte, nom == "polygon"), 1
    lecteur = _LecteurTrace(texte)
    contours = [(points, ferme) for points, ferme in lecteur.lire()]
    return contours, lecteur.commandes


@lru_cache(maxsize=32)
def _forme_remplie(nom: str, texte: str, limite: int) -> tuple[Optional[list], bool, int]:
    """(contours à remplir en pair-impair, ou None si on ne sait pas ; ce sont les contours d'origine ; travail fait)."""
    contours = [points for points, _ in _forme(nom, texte)[0]]
    resultat, travail = remplir(contours, limite)
    return resultat, resultat is contours, travail


# == SVG -> dessin =====================================================================================
def budget_neuf() -> dict:
    """Calculs de remplissage permis pour un fichier, et ceux déjà faits : un même tracé n'est compté qu'une fois."""
    return {"reste": MAX_TRAVAIL, "faits": {}}


def depuis_svg(racine: Any, parametres: dict, budget: Optional[dict] = None) -> tuple[list, float, float, list[str]]:
    """Élément racine d'un SVG → (dessin, facteur, proportion, notes).

    - parametres : {"fond": [r, v, b, a], "trait": [r, v, b, a], "largeur": épaisseur du trait / largeur du SVG},
      les valeurs de la couche QGIS qui remplacent « param(fill) », « param(outline) » et « param(outline-width) » ;
    - budget : voir budget_neuf, commun aux SVG d'un même fichier : une fois épuisé, les tracés à remplir ne sont
      plus calculés (une note le dit) ;
    - facteur : taille neutre (côté du carré) = taille QGIS (largeur du SVG) × facteur ;
    - proportion : hauteur / largeur du SVG ;
    - notes : ce qui n'a pas été repris tel quel, en français.

    Lève DessinRefuse (ou une autre ValueError) si le SVG est illisible ou trop complexe."""
    return _LecteurSvg(racine, parametres, budget).lire()


def _nom(element: Any) -> str:
    return element.tag.rsplit("}", 1)[-1] if isinstance(element.tag, str) else ""


def _lien(element: Any) -> str:
    """Attribut « href », avec ou sans son espace de noms."""
    return next((v for cle, v in element.attrib.items() if cle.rsplit("}", 1)[-1] == "href"), "").strip()


def _declarations(texte: Optional[str]) -> dict[str, str]:
    """« a: b; c: d » → {"a": "b", "c": "d"}."""
    paires = [d.split(":", 1) for d in (texte or "").split(";") if ":" in d]
    return {cle.strip(): valeur.replace("!important", "").strip() for cle, valeur in paires}


class _LecteurSvg:
    def __init__(self, racine: Any, parametres: dict, budget: Optional[dict] = None):
        self.racine = racine
        self.parametres = parametres
        self.notes: set[str] = set()
        self.graphiques: list = []
        self.compte = 0  # points et éléments déjà lus
        self.budget = budget_neuf() if budget is None else budget
        self.deja: dict[tuple, Any] = {}  # style et forme des éléments déjà lus : <use> peut les répéter
        self.regles: dict[str, dict] = {}  # sélecteur → propriétés
        self.nombre_regles = 0
        self.par_id: dict[str, Any] = {}
        self.largeur = self.hauteur = 0.0  # du cadre du SVG (« viewBox »)

    def lire(self) -> tuple[list, float, float, list[str]]:
        if _nom(self.racine) != "svg":
            raise DessinRefuse("ce n'est pas un SVG")
        self.par_id = {e.get("id"): e for e in self.racine.iter() if e.get("id")}
        for e in self.racine.iter():
            if _nom(e) == "style":
                self._lire_feuille(e.text or "")
        vue = nombres(self.racine.get("viewBox"))
        if len(vue) != 4 or vue[2] <= 0 or vue[3] <= 0:
            vue = [0, 0, longueur(self.racine.get("width")), longueur(self.racine.get("height"))]
            if vue[2] <= 0 or vue[3] <= 0:  # sans cadre ni taille : QGIS cadre sur le contenu
                vue = self._cadre_du_contenu()
        cote = self._dessiner(*vue)
        dessin, facteur = normaliser(self._couper_au_cadre(cote))
        return dessin, facteur * cote / self.largeur, self.hauteur / self.largeur, sorted(self.notes)

    def _dessiner(self, x: float, y: float, largeur: float, hauteur: float) -> float:
        """Lit tout le SVG dans le carré de -50 à 50, pour ce cadre ; renvoie le grand côté du cadre."""
        if not all(math.isfinite(v) for v in (x, y, largeur, hauteur)) or largeur <= 0 or hauteur <= 0:
            raise DessinRefuse("cadre du SVG illisible")
        self.largeur, self.hauteur, self.graphiques = largeur, hauteur, []
        cote = max(largeur, hauteur)
        k = COTE / cote
        self._visiter(self.racine, (k, 0, 0, -k, -k * (x + largeur / 2), k * (y + hauteur / 2)), {}, 1.0, 0)
        return cote

    def _cadre_du_contenu(self) -> list:
        self._dessiner(-DEMI_COTE, -DEMI_COTE, COTE, COTE)  # une unité du SVG = une unité du dessin
        if not self.graphiques:
            return [0, 0, COTE, COTE]
        boites = [bornes(g) for g in self.graphiques]
        gauche, bas = min(b[0] for b in boites), min(b[1] for b in boites)
        droite, haut = max(b[2] for b in boites), max(b[3] for b in boites)
        return [gauche, -haut, droite - gauche, haut - bas]

    def _couper_au_cadre(self, cote: float) -> list:
        """QGIS coupe un SVG à son cadre : ce qui est tout entier dehors est retiré, ce qui dépasse est annoncé."""
        droite, haut = DEMI_COTE * self.largeur / cote, DEMI_COTE * self.hauteur / cote
        gardes = []
        for g in self.graphiques:
            x0, y0, x1, y1 = bornes(g)
            if x0 >= droite or x1 <= -droite or y0 >= haut or y1 <= -haut:
                continue
            gardes.append(g)
            if max(x1 - droite, -droite - x0, y1 - haut, -haut - y0) > DEBORDEMENT:
                self.notes.add("dessin qui dépasse du cadre du SVG : QGIS coupe ce qui dépasse, ici il est dessiné en entier")
        return gardes

    # -- style ----------------------------------------------------------------
    def _lire_feuille(self, texte: str) -> None:
        """Feuille de style : sélecteurs simples (élément, « .classe », « #identifiant ») seulement."""
        if len(texte) > MAX_STYLE:
            self.notes.add("feuille de style du SVG trop longue : la fin est ignorée")
        morceaux = texte[:MAX_STYLE].split("/*")
        texte = morceaux[0] + "".join(m.partition("*/")[2] for m in morceaux[1:])
        for bloc in texte.split("}"):
            if "{" not in bloc:
                continue
            selecteurs, corps = bloc.split("{", 1)
            proprietes = _declarations(corps)
            for s in selecteurs.split(","):
                s = s.strip()
                if "{" in corps or not re.fullmatch(r"[.#]?[\w-]+", s) or self.nombre_regles >= MAX_REGLES:
                    self.notes.add("règle de style complexe du SVG ignorée")
                else:
                    self.nombre_regles += 1
                    self.regles.setdefault(s, {}).update(proprietes)

    def _style_propre(self, e: Any, attributs: tuple) -> dict[str, str]:
        """Style posé sur l'élément lui-même : feuille de style (élément, classe, puis identifiant), attributs,
        puis « style ». La norme place les attributs en premier ; QGIS les fait passer devant la feuille de style."""
        cle = (e, attributs)
        if cle not in self.deja:
            propre: dict[str, str] = {}
            if self.regles:
                classes = set((e.get("class") or "").split())
                for selecteur in (_nom(e), *(s for s in self.regles if s[0] == "." and s[1:] in classes), f"#{e.get('id')}"):
                    propre.update(self.regles.get(selecteur, {}))
            propre.update({a: e.get(a) for a in attributs if e.get(a) is not None})
            propre.update(_declarations(e.get("style")))
            self.deja[cle] = {a: v for a, v in propre.items() if a in attributs and v != "inherit"}
        return self.deja[cle]

    # -- couleurs ---------------------------------------------------------------
    def _peinture(self, brut: str, style: dict) -> Optional[list]:
        """Valeur de « fill » ou « stroke » → [r, v, b, a] ou None."""
        brut = brut.strip()
        m = _PARAMETRE.match(brut)
        if m:
            cle = {"fill": "fond", "outline": "trait"}.get(m.group(1))
            if cle is None:
                self.notes.add("paramètre du SVG inconnu de QGIS : valeur par défaut du SVG gardée")
            valeur = self.parametres.get(cle) if cle else None
            if valeur:
                return [*valeur[:3], 255]  # l'opacité vient à part, par « param(fill-opacity) »
            return self._peinture(m.group(2) or "none", style) if not _PARAMETRE.match(m.group(2)) else None
        m = re.match(r"url\(\s*['\"]?#([^)'\"]+)", brut)
        if m:
            return self._degrade(m.group(1))
        c, reconnue = couleur(brut, couleur(style.get("color", "black"))[0])
        if not reconnue:
            self.notes.add("couleur du SVG non reconnue, dessinée en noir")
        return c

    def _degrade(self, identifiant: str) -> list:
        e = self.par_id.get(identifiant)
        for _ in range(5):  # un dégradé peut renvoyer à un autre pour ses couleurs
            if e is None or _nom(e) == "pattern":
                break
            arrets = [self._arret(s) for s in e.iter() if _nom(s) == "stop"]
            if arrets:
                moyenne = _moyenne(arrets)
                if any(c[3] != arrets[0][1][3] for _, c in arrets):
                    self.notes.add("dégradé du SVG remplacé par sa couleur et sa transparence moyennes")
                elif any(c != arrets[0][1] for _, c in arrets):
                    self.notes.add("dégradé du SVG remplacé par sa couleur moyenne")
                return moyenne
            e = self.par_id.get(_lien(e)[1:])
        self.notes.add("motif de remplissage du SVG remplacé par un gris")
        return [128, 128, 128, 255]

    def _arret(self, e: Any) -> tuple[float, list]:
        """Arrêt d'un dégradé → (position de 0 à 1, [r, v, b, a])."""
        style = self._style_propre(e, ("stop-color", "stop-opacity"))
        c = couleur(style.get("stop-color", "black"))[0] or [0, 0, 0, 0]
        return max(0.0, min(1.0, longueur(e.get("offset"), 0.0, 1.0))), [*c[:3], c[3] * self._opacite(style.get("stop-opacity", "1"))]

    def _opacite(self, brut: str, cle: Optional[str] = None) -> float:
        if _PARAMETRE.match(brut.strip()):
            valeur = self.parametres.get(cle) if cle else None
            return valeur[3] / 255 if valeur and len(valeur) > 3 else 1.0
        v = nombres(brut)
        return max(0.0, min(1.0, v[0] / (100 if "%" in brut else 1))) if v else 1.0

    # -- éléments -----------------------------------------------------------------
    def _compter(self, nombre: int) -> None:
        self.compte += nombre
        if self.compte > MAX_POINTS or len(self.graphiques) > MAX_GRAPHIQUES:
            raise DessinRefuse("SVG trop complexe")

    def _visiter(self, e: Any, matrice: Matrice, herite: dict, opacite: float, profondeur: int, par_use: bool = False) -> None:
        nom = _nom(e)
        if profondeur > MAX_PROFONDEUR:
            raise DessinRefuse("SVG trop imbriqué")
        self._compter(1)
        if nom in _PERDUS:
            self.notes.add(_PERDUS[nom])
            return
        if nom in _SANS_DESSIN and not (par_use and nom == "symbol"):
            return
        propre = self._style_propre(e, _STYLES + _STYLES_PROPRES)
        style = {**herite, **{cle: v for cle, v in propre.items() if cle in _STYLES}}
        if style.get("display") == "none":
            return
        if any(propre.get(a, "none") not in ("", "none") for a in ("mask", "filter")):  # QGIS ignore « clip-path »
            self.notes.add("découpe, masque ou filtre du SVG ignoré")
        opacite *= self._opacite(propre.get("opacity", "1"))
        if e.get("transform"):
            if (e, "transform") not in self.deja:
                self.deja[e, "transform"] = transformation(e.get("transform"))
            matrice = composer(matrice, self.deja[e, "transform"])
        if nom in ("svg", "g", "a", "symbol", "switch"):
            if nom == "svg" and profondeur or e.get("viewBox") and profondeur:
                self.notes.add("cadre d'un SVG imbriqué ignoré : position ou taille à vérifier")
            for enfant in e:
                self._visiter(enfant, matrice, style, opacite, profondeur + 1)
        elif nom == "use":
            lien = _lien(e)
            if lien.startswith("#") and lien[1:] in self.par_id:
                place = composer(matrice, (1, 0, 0, 1, self._mesure(e, "x"), self._mesure(e, "y")))
                self._visiter(self.par_id[lien[1:]], place, style, opacite, profondeur + 1, True)
            elif lien:
                self.notes.add("lien externe du SVG ignoré")
        elif nom:
            contours = self._contours(e, nom)
            if contours and style.get("visibility") not in ("hidden", "collapse"):
                self._ajouter(e, nom, contours, matrice, style, opacite)

    def _mesure(self, e: Any, attribut: str) -> float:
        """Longueur d'un attribut ; un pourcentage se compte sur la largeur, la hauteur ou la diagonale du SVG."""
        if attribut in ("x", "cx", "rx", "x1", "x2", "width"):
            reference = self.largeur
        elif attribut == "r":
            reference = math.hypot(self.largeur, self.hauteur) / math.sqrt(2)
        else:
            reference = self.hauteur
        return longueur(e.get(attribut), 0.0, reference)

    def _contours(self, e: Any, nom: str) -> list:
        """Élément de forme → [(points, fermé)]."""
        if nom in _TEXTES:
            if (e, "forme") not in self.deja:
                contours, commandes = _forme(nom, e.get(_TEXTES[nom]) or "")
                self._compter(commandes)
                self.deja[e, "forme"] = contours
            return self.deja[e, "forme"]
        if nom == "rect":
            return self._rectangle(e)
        if nom in ("circle", "ellipse"):
            rx, ry = (self._mesure(e, "r"),) * 2 if nom == "circle" else (self._mesure(e, "rx"), self._mesure(e, "ry"))
            if rx <= 0 or ry <= 0:
                return []
            cx, cy = self._mesure(e, "cx"), self._mesure(e, "cy")
            return [([[cx + rx, cy]] + arc_beziers(cx, cy, rx, 0, 0, ry, 0, 2 * math.pi), True)]
        if nom == "line":
            return [([[self._mesure(e, "x1"), self._mesure(e, "y1")], [self._mesure(e, "x2"), self._mesure(e, "y2")]], False)]
        self.notes.add(f"élément « {nom[:20]} » du SVG ignoré")
        return []

    def _rectangle(self, e: Any) -> list:
        x, y, largeur, hauteur = (self._mesure(e, a) for a in ("x", "y", "width", "height"))
        if largeur <= 0 or hauteur <= 0:
            return []
        droite, bas = x + largeur, y + hauteur
        # Un seul rayon donné vaut pour les deux sens
        rx = min(self._mesure(e, "rx") or self._mesure(e, "ry"), largeur / 2)
        ry = min(self._mesure(e, "ry") or self._mesure(e, "rx"), hauteur / 2)
        if rx <= 0 or ry <= 0:
            return [([[x, y], [droite, y], [droite, bas], [x, bas]], True)]
        quart = math.pi / 2
        points = [[x + rx, y], [droite - rx, y]]
        points += arc_beziers(droite - rx, y + ry, rx, 0, 0, ry, -quart, quart)
        points.append([droite, bas - ry])
        points += arc_beziers(droite - rx, bas - ry, rx, 0, 0, ry, 0, quart)
        points.append([x + rx, bas])
        points += arc_beziers(x + rx, bas - ry, rx, 0, 0, ry, quart, quart)
        points.append([x, y + ry])
        points += arc_beziers(x + rx, y + ry, rx, 0, 0, ry, 2 * quart, quart)
        return [(points, True)]

    def _largeur_trait(self, style: dict, matrice: Matrice) -> tuple[float, bool]:
        """Épaisseur du trait en unités du dessin, et vrai si c'est celle de la couche QGIS : elle reste alors la
        même quand la taille change. Elle suit aussi les transformations du SVG."""
        brut = style.get("stroke-width", "1").strip()
        m = _PARAMETRE.match(brut)
        fixe = bool(m and self.parametres.get("trait"))
        if fixe:
            valeur = self.parametres.get("largeur", 0) * self.largeur
        else:
            valeur = longueur(m.group(2) if m else brut, 1, math.hypot(self.largeur, self.hauteur) / math.sqrt(2))
        return valeur * math.sqrt(abs(matrice[0] * matrice[3] - matrice[1] * matrice[2])), fixe

    def _ajouter(self, e: Any, nom: str, contours: list, matrice: Matrice, style: dict, opacite: float) -> None:
        self._compter(sum(len(points) for points, _ in contours))
        fond = self._peinture(style.get("fill", "black"), style)
        if fond:
            fond[3] = round(fond[3] * opacite * self._opacite(style.get("fill-opacity", "1"), "fond"))
        trait = self._peinture(style.get("stroke", "none"), style)
        if trait:
            trait[3] = round(trait[3] * opacite * self._opacite(style.get("stroke-opacity", "1"), "trait"))
        largeur, fixe = self._largeur_trait(style, matrice)
        fond = fond if fond and fond[3] else None
        trait = trait if trait and trait[3] and largeur > 0 else None
        reglages = {"fixe": fixe, "bout": _BOUTS.get(style.get("stroke-linecap", "butt"), "plat"),
                    "jointure": _JOINTURES.get(style.get("stroke-linejoin", "miter"), "angle"),
                    "onglet": (nombres(style.get("stroke-miterlimit")) or [4])[0]}
        if trait and style.get("stroke-dasharray", "none") not in ("none", "0", ""):
            self.notes.add("tirets d'un trait du SVG non repris : trait continu")
        if trait and _etirement(matrice) > 1.1:
            self.notes.add("trait du SVG étiré plus dans un sens que dans l'autre : épaisseur moyenne partout")
        places = [([appliquer(matrice, p) for p in points], ferme) for points, ferme in contours]
        fermes = [points for points, ferme in places if ferme]
        ouverts = [points for points, ferme in places if not ferme]
        pleins, ensemble = [], not ouverts
        if fond:  # le SVG remplit aussi un tracé ouvert, sans le fermer d'un trait
            pleins = [points for points, _ in places]
            if style.get("fill-rule") != "evenodd" and nom in _TEXTES:
                cle = nom, e.get(_TEXTES[nom]) or ""
                if cle not in self.budget["faits"]:
                    self.budget["faits"][cle] = _forme_remplie(*cle, self.budget["reste"])
                    self.budget["reste"] -= self.budget["faits"][cle][2]
                remplis, inchanges, _ = self.budget["faits"][cle]
                if remplis is None:
                    self.notes.add("tracé du SVG à très nombreux contours : trous à vérifier")
                elif not inchanges:
                    pleins, ensemble = [[appliquer(matrice, p) for p in points] for points in remplis], False
                    self._compter(sum(len(points) for points in remplis))
        if ensemble:
            self._garder("surface", fermes, fond, trait, largeur, reglages)
        else:  # le fond et le trait n'ont pas les mêmes contours
            self._garder("surface", pleins, fond, None, 0, reglages)
            self._garder("surface", fermes, None, trait, largeur, reglages)
            self._garder("ligne", ouverts, None, trait, largeur, reglages)

    def _garder(self, genre: str, contours: list, fond: Optional[list], trait: Optional[list], largeur: float, reglages: dict) -> None:
        x = graphique(genre, contours, fond, trait, largeur, reglages) if contours else None
        if x:
            self.graphiques.append(x)


def _etirement(m: Matrice) -> float:
    """Rapport entre le plus grand et le plus petit agrandissement d'une matrice."""
    somme = m[0] ** 2 + m[1] ** 2 + m[2] ** 2 + m[3] ** 2
    ecart = math.hypot(m[0] ** 2 + m[1] ** 2 - m[2] ** 2 - m[3] ** 2, 2 * (m[0] * m[2] + m[1] * m[3]))
    return math.sqrt((somme + ecart) / (somme - ecart)) if somme - ecart > 1e-12 * somme else math.inf


def _moyenne(arrets: list) -> list:
    """Couleur moyenne d'un dégradé, chaque arrêt pesant selon sa place, et sa couleur selon son opacité."""
    suite, avant = [], 0.0
    for position, c in arrets:
        avant = max(avant, position)  # un arrêt ne recule jamais
        suite.append((avant, c))
    poids = [0.0] * len(suite)
    poids[0] += suite[0][0]
    poids[-1] += 1 - suite[-1][0]
    for i in range(len(suite) - 1):
        largeur = suite[i + 1][0] - suite[i][0]
        poids[i] += largeur / 2
        poids[i + 1] += largeur / 2
    alpha = sum(p * c[3] for p, (_, c) in zip(poids, suite))
    if alpha <= 0:
        return [*suite[0][1][:3], 0]
    return [*(round(sum(p * c[3] * c[i] for p, (_, c) in zip(poids, suite)) / alpha) for i in range(3)), round(alpha)]


# == dessin -> SVG =====================================================================================
def vers_svg(dessin: list) -> tuple[str, dict]:
    """Dessin → (texte SVG, {"fond": couleur ou None, "trait": couleur ou None, "largeur": épaisseur ou None}).

    Une couleur commune à tous les fonds (à tous les traits) s'écrit « param(fill) » (« param(outline) ») :
    elle se règle alors dans QGIS, et l'appelant doit l'écrire dans la couche. Sinon None."""
    fond = _couleur_commune(dessin, "fond")
    trait = _couleur_commune(dessin, "trait")
    # Des traits qui ne suivent pas la taille : une épaisseur commune se règle aussi dans la couche QGIS
    largeurs = {g["largeur"] for g in dessin if g["trait"]}
    largeur = largeurs.pop() if traits_fixes(dessin) and len(largeurs) == 1 else None
    morceaux = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{COTE}" height="{COTE}" '
                f'viewBox="{-DEMI_COTE} {-DEMI_COTE} {COTE} {COTE}">']
    for g in dessin:
        trace = "".join(_trace(contour, g["genre"] == "surface") for contour in g["contours"])
        attributs = _attributs_couleur("fill", "fill", g["fond"], fond) + _attributs_couleur("stroke", "outline", g["trait"], trait)
        if g["trait"]:
            epaisseur = f'param(outline-width) {g["largeur"]}' if largeur else g["largeur"]
            attributs += f' stroke-width="{epaisseur}" stroke-linejoin="{_MOTS[g.get("jointure", "rond")]}"'
            attributs += f' stroke-linecap="{_MOTS[g.get("bout", "rond")]}"'
            if "onglet" in g:
                attributs += f' stroke-miterlimit="{g["onglet"]}"'
        morceaux.append(f'<path d="{trace}" fill-rule="evenodd"{attributs}/>')
    morceaux.append("</svg>")
    return "".join(morceaux), {"fond": fond, "trait": trait, "largeur": largeur}


def _couleur_commune(dessin: list, cle: str) -> Optional[list]:
    couleurs = {tuple(g[cle]) for g in dessin if g[cle]}
    return list(couleurs.pop()) if len(couleurs) == 1 else None


def _trace(contour: list, ferme: bool) -> str:
    morceaux = [f"M{contour[0][0]} {-contour[0][1]}"]
    for p in contour[1:]:
        if len(p) == 2:
            morceaux.append(f"L{p[0]} {-p[1]}")
        else:
            morceaux.append(f"C{p[2]} {-p[3]} {p[4]} {-p[5]} {p[0]} {-p[1]}")
    return "".join(morceaux) + ("Z" if ferme else "")


def _attributs_couleur(attribut: str, parametre: str, valeur: Optional[list], commune: Optional[list]) -> str:
    if not valeur:
        return f' {attribut}="none"'
    hexa = "#{:02x}{:02x}{:02x}".format(*valeur[:3])
    opacite = arrondi(valeur[3] / 255)
    if commune:
        return f' {attribut}="param({parametre}) {hexa}" {attribut}-opacity="param({parametre}-opacity) {opacite}"'
    return f' {attribut}="{hexa}" {attribut}-opacity="{opacite}"'
