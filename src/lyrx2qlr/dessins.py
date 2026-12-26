"""Dessin vectoriel neutre d'un marqueur, et passage par le CIMVectorMarker d'ArcGIS Pro.

Un dessin est une liste de graphiques, dessinés dans l'ordre (le premier dessous), dans un carré qui va
de -50 à 50, y vers le haut. Un graphique :

    {"genre": "surface" ou "ligne", "contours": [[point, …], …],
     "fond": [r, v, b, a] ou None, "trait": [r, v, b, a] ou None, "largeur": nombre}

et, seulement quand le trait n'a pas les réglages ordinaires (bouts et coins ronds, épaisseur qui suit la taille) :

    "bout": "plat" ou "carre" (d'une ligne), "jointure": "angle" ou "biseau", "onglet": longueur maximale d'une
    pointe / épaisseur (jointure « angle »), "fixe": True si l'épaisseur reste la même quand la taille change

- point : [x, y] (segment droit) ou [x, y, c1x, c1y, c2x, c2y] (courbe de Bézier qui arrive en x, y) ;
- plusieurs contours d'une surface se lisent en pair-impair : un anneau dans un autre est un trou ;
- largeur du trait en unités du carré : épaisseur en points = largeur × taille du marqueur / 100.

Le carré ne dépend pas des proportions du dessin : la même « taille » (côté du carré, en points) vaut
hauteur du cadre pour ArcGIS et largeur du SVG pour QGIS.

Ce module ne connaît pas le SVG (voir svg.py). Bibliothèque standard seulement.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

DECIMALES = 3
DEMI_COTE = 50
MAX_POINTS = 20_000
MAX_GRAPHIQUES = 1_000
MAX_COORDONNEE = 1e7
BOUTS = {"rond": "Round", "plat": "Butt", "carre": "Square"}
JOINTURES = {"rond": "Round", "angle": "Miter", "biseau": "Bevel"}

Matrice = tuple  # (a, b, c, d, e, f), dans l'ordre du SVG : x' = a·x + c·y + e ; y' = b·x + d·y + f
IDENTITE: Matrice = (1, 0, 0, 1, 0, 0)


class DessinRefuse(ValueError):
    """Le dessin ne peut pas être repris (illisible, vide ou trop gros) ; le message dit pourquoi."""


# == géométrie =========================================================================================
def arrondi(x: Any) -> float:
    """Nombre du dessin, à 3 décimales (entier si possible). Lève DessinRefuse s'il est hors limites."""
    try:
        x = float(x)
    except OverflowError as e:
        raise DessinRefuse("coordonnée hors limites") from e
    if not math.isfinite(x) or abs(x) > MAX_COORDONNEE:
        raise DessinRefuse("coordonnée hors limites")
    x = round(x, DECIMALES)
    return int(x) if x == int(x) else x


def composer(m: Matrice, n: Matrice) -> Matrice:
    """Matrice qui applique n, puis m."""
    a, b, c, d, e, f = m
    g, h, i, j, k, l_ = n
    return (a * g + c * h, b * g + d * h, a * i + c * j, b * i + d * j, a * k + c * l_ + e, b * k + d * l_ + f)


def appliquer(m: Matrice, point: list) -> list:
    """Point transformé, points de contrôle compris."""
    resultat = []
    for i in range(0, len(point), 2):
        x, y = point[i], point[i + 1]
        resultat += [m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]]
    return resultat


def arc_beziers(cx: float, cy: float, ux: float, uy: float, vx: float, vy: float, debut: float, etendue: float) -> list:
    """Arc d'ellipse « centre + cos(t)·u + sin(t)·v », t allant de debut à debut + etendue (radians),
    en points de Bézier : un par quart de tour au plus."""
    nombre = max(1, math.ceil(abs(etendue) / (math.pi / 2) - 1e-9))
    pas = etendue / nombre
    k = 4 / 3 * math.tan(pas / 4)

    def position(t: float) -> tuple[float, float]:
        return cx + math.cos(t) * ux + math.sin(t) * vx, cy + math.cos(t) * uy + math.sin(t) * vy

    def direction(t: float) -> tuple[float, float]:
        return -math.sin(t) * ux + math.cos(t) * vx, -math.sin(t) * uy + math.cos(t) * vy

    points = []
    for i in range(nombre):
        t0 = debut + i * pas
        t1 = debut + (i + 1) * pas
        (x0, y0), (x1, y1) = position(t0), position(t1)
        (dx0, dy0), (dx1, dy1) = direction(t0), direction(t1)
        points.append([x1, y1, x0 + k * dx0, y0 + k * dy0, x1 - k * dx1, y1 - k * dy1])
    return points


def aplati(contour: list, morceaux: int = 6) -> list:
    """Contour en segments droits : chaque courbe devient « morceaux » segments."""
    points = [contour[0][:2]]
    for p in contour[1:]:
        if len(p) == 2:
            points.append(p)
            continue
        x0, y0 = points[-1]
        for i in range(1, morceaux + 1):
            t = i / morceaux
            u = 1 - t
            a, b, c, d = u ** 3, 3 * u * u * t, 3 * u * t * t, t ** 3
            points.append([a * x0 + b * p[2] + c * p[4] + d * p[0], a * y0 + b * p[3] + c * p[5] + d * p[1]])
    return points


def tourner(x: float, y: float, angle: float) -> tuple[float, float]:
    """Point tourné autour de l'origine, angle en degrés antihoraires (y vers le haut)."""
    co, si = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return co * x - si * y, si * x + co * y


def ecart(contours_a: list, contours_b: list, limite: int = 200) -> float:
    """Plus grande distance entre deux tracés (sommets et milieux de chacun, comparés aux segments de l'autre).
    Infini au-delà de « limite » points : une forme simple n'en a pas autant."""
    a = [aplati(c, 8) for c in contours_a]
    b = [aplati(c, 8) for c in contours_b]
    if max(sum(len(c) for c in x) for x in (a, b)) > limite:
        return math.inf
    return max(_ecart_oriente(a, b), _ecart_oriente(b, a))


def _ecart_oriente(a: list, b: list) -> float:
    points = [p for c in a for p in c]
    points += [[(p[0] + q[0]) / 2, (p[1] + q[1]) / 2] for c in a for p, q in zip(c, c[1:])]
    segments = [(p, q) for c in b for p, q in zip(c, c[1:])]
    if not points or not segments:
        return math.inf
    return max(min(_distance(p, *s) for s in segments) for p in points)


def proches(a: list, b: list, tolerance: float, limite: int = 200) -> bool:
    """Comme « ecart(…) < tolerance » pour des tracés déjà aplatis, en s'arrêtant au premier point trop loin."""
    if not (0 < sum(len(c) for c in a) <= limite and 0 < sum(len(c) for c in b) <= limite):
        return False
    # Deux tracés proches ont des cadres proches : la plupart des formes sont écartées ici.
    for axe in (0, 1):
        for extreme in (min, max):
            if abs(extreme(p[axe] for c in a for p in c) - extreme(p[axe] for c in b for p in c)) >= tolerance:
                return False
    return _couvre(a, b, tolerance) and _couvre(b, a, tolerance)


def _couvre(a: list, b: list, tolerance: float) -> bool:
    """Chaque sommet et milieu de « a » est à moins de « tolerance » d'un segment de « b »."""
    segments = [(p, q) for c in b for p, q in zip(c, c[1:])]
    if not segments:
        return False
    points = [p for c in a for p in c]
    points += [[(p[0] + q[0]) / 2, (p[1] + q[1]) / 2] for c in a for p, q in zip(c, c[1:])]
    return all(any(_distance(p, *s) < tolerance for s in segments) for p in points)


def _distance(p: list, a: list, b: list) -> float:
    """Distance d'un point à un segment."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    carre = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / carre)) if carre else 0.0
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


# == dessin ============================================================================================
def graphique(genre: str, contours: list, fond: Optional[list], trait: Optional[list], largeur: float,
              reglages: Optional[dict] = None) -> Optional[dict]:
    """Graphique du dessin, coordonnées arrondies et anneaux fermés ; None s'il ne dessine rien.
    reglages : « bout », « jointure », « onglet » et « fixe » du trait (voir en tête du module)."""
    propres = []
    for contour in contours:
        points = [[arrondi(v) for v in p] for p in contour]
        if not points:
            continue
        points[0] = points[0][:2]
        if genre == "surface" and points[-1][:2] != points[0]:
            points.append(list(points[0]))
        courbe = any(len(p) == 6 for p in points)
        if len(points) < (2 if courbe or genre == "ligne" else 3):
            continue
        propres.append(points)
    largeur = arrondi(largeur) if trait else 0
    if largeur <= 0:  # ArcGIS ne dessine pas un trait d'épaisseur nulle
        trait, largeur = None, 0
    if not propres or not (fond or trait):
        return None
    return {"genre": genre, "contours": propres, "fond": fond, "trait": trait, "largeur": largeur,
            **(_reglages_utiles(genre, reglages) if trait and reglages else {})}


def _reglages_utiles(genre: str, reglages: dict) -> dict:
    utiles: dict = {}
    if reglages.get("bout") in ("plat", "carre") and genre == "ligne":  # un anneau n'a pas de bout
        utiles["bout"] = reglages["bout"]
    if reglages.get("jointure") in ("angle", "biseau"):
        utiles["jointure"] = reglages["jointure"]
        if reglages["jointure"] == "angle":
            onglet = reglages.get("onglet")
            utiles["onglet"] = arrondi(max(1, min(1000, 10 if onglet is None else onglet)))
    if reglages.get("fixe"):
        utiles["fixe"] = True
    return utiles


def reglages(g: dict) -> dict:
    return {cle: g[cle] for cle in ("bout", "jointure", "onglet", "fixe") if cle in g}


def traits_fixes(dessin: list) -> bool:
    """Vrai si tous les traits gardent leur épaisseur quand la taille change (et s'il y en a)."""
    traits = [g for g in dessin if g["trait"]]
    return bool(traits) and all(g.get("fixe") for g in traits)


def sans_epaisseurs_fixes_melees(dessin: list) -> list:
    """QGIS ne sait garder qu'une épaisseur par symbole SVG : avec plusieurs, les traits suivent la taille."""
    if len({g["largeur"] for g in dessin if g["trait"]}) < 2 or not any("fixe" in g for g in dessin):
        return dessin
    return [{cle: v for cle, v in g.items() if cle != "fixe"} for g in dessin]


def bornes(g: dict) -> tuple[float, float, float, float]:
    """(xmin, ymin, xmax, ymax) d'un graphique, trait compris."""
    demi = g["largeur"] / 2 * (math.sqrt(2) if g.get("bout") == "carre" else 1)
    plats = [p for contour in g["contours"] for p in aplati(contour, 16)]
    xmin, xmax = min(p[0] for p in plats) - demi, max(p[0] for p in plats) + demi
    ymin, ymax = min(p[1] for p in plats) - demi, max(p[1] for p in plats) + demi
    if g.get("jointure") == "angle":
        for contour in g["contours"]:
            for x, y in _pointes(contour, g["largeur"] / 2, g["onglet"], g["genre"] == "surface"):
                xmin, xmax, ymin, ymax = min(xmin, x), max(xmax, x), min(ymin, y), max(ymax, y)
    return xmin, ymin, xmax, ymax


def _pointes(contour: list, demi: float, onglet: float, ferme: bool) -> list:
    """Bouts des coins vifs d'un trait : ils dépassent du tracé de plus d'une demi-épaisseur."""
    pointes = []
    nombre = len(contour) - 1  # segments
    for i in range(0 if ferme else 1, nombre):
        avant, ici, apres = contour[i or nombre], contour[i], contour[i + 1]
        precedent = contour[(i or nombre) - 1]
        ax, ay = _direction([avant[4:6], avant[2:4], precedent[:2]] if len(avant) == 6 else [precedent[:2]], ici)
        bx, by = _direction([apres[2:4], apres[4:6], apres[:2]] if len(apres) == 6 else [apres[:2]], ici)
        x, y = ax + bx, ay + by  # vers l'intérieur du coin
        longueur = math.hypot(x, y)
        demi_sinus = math.sqrt(max(0.0, (1 - ax * bx - ay * by) / 2))  # sinus du demi-angle
        if longueur > 1e-6 and demi_sinus > 1e-6 and 1 / demi_sinus <= onglet:
            pointes.append((ici[0] - x / longueur * demi / demi_sinus, ici[1] - y / longueur * demi / demi_sinus))
    return pointes


def _direction(vers: list, depuis: list) -> tuple[float, float]:
    """Direction unitaire du premier point distinct de « depuis »."""
    for p in vers:
        dx, dy = p[0] - depuis[0], p[1] - depuis[1]
        longueur = math.hypot(dx, dy)
        if longueur > 1e-6:
            return dx / longueur, dy / longueur
    return 0.0, 0.0


def normaliser(graphiques: list) -> tuple[list, float]:
    """Réduit un dessin qui dépasse du carré : ArcGIS dessine ce qui sort du cadre, un SVG le couperait.
    Renvoie (dessin, facteur à appliquer à la taille) ; un dessin qui tient déjà ne change pas (facteur 1)."""
    portee = 0
    for g in graphiques:
        # Les courbes restent entre leurs points de contrôle, et un coin vif entre les bouts de son onglet
        large = max((abs(v) for contour in g["contours"] for p in contour for v in p), default=0)
        large += g["largeur"] / 2 * max(1.5, g.get("onglet", 0))
        portee = max(portee, large if large <= DEMI_COTE else max(abs(v) for v in bornes(g)))
    if portee <= DEMI_COTE + 0.02:
        return graphiques, 1.0
    k = DEMI_COTE / portee
    reduits = []
    for g in graphiques:
        contours = [[[v * k for v in p] for p in contour] for contour in g["contours"]]
        reduits.append(graphique(g["genre"], contours, g["fond"], g["trait"], g["largeur"] * k, reglages(g)))
    return [g for g in reduits if g], 1 / k


# == dessin -> ArcGIS ==================================================================================
def vers_cim(dessin: list, couleur_vers_cim: Callable[[list], dict], epaisseur: float = 1.0) -> list[dict]:
    """Liste de CIMMarkerGraphic, pour un cadre de -50 à 50 et « respectFrame » vrai.
    epaisseur : 1 avec « scaleSymbolsProportionally » vrai ; sinon, points par unité du dessin."""
    resultat = []
    for g in dessin:
        surface = g["genre"] == "surface"
        courbe = any(len(p) == 6 for contour in g["contours"] for p in contour)
        if surface:
            cle = "curveRings" if courbe else "rings"
        else:
            cle = "curvePaths" if courbe else "paths"
        parties = [[list(p) if len(p) == 2 else {"b": [p[:2], p[2:4], p[4:6]]} for p in contour] for contour in g["contours"]]
        couches = []
        if g["trait"]:
            couches.append({"type": "CIMSolidStroke", "enable": True, "capStyle": BOUTS[g.get("bout", "rond")],
                            "joinStyle": JOINTURES[g.get("jointure", "rond")], "lineStyle3D": "Strip",
                            "miterLimit": g.get("onglet", 10), "width": g["largeur"] if epaisseur == 1 else round(g["largeur"] * epaisseur, 6),
                            "color": couleur_vers_cim(g["trait"])})
        if g["fond"]:
            couches.append({"type": "CIMSolidFill", "enable": True, "color": couleur_vers_cim(g["fond"])})
        resultat.append({"type": "CIMMarkerGraphic", "geometry": {cle: parties},
                         "symbol": {"type": "CIMPolygonSymbol" if surface else "CIMLineSymbol", "symbolLayers": couches}})
    return resultat


# == ArcGIS -> dessin ==================================================================================
_BOUTS_CIM = {cim: neutre for neutre, cim in BOUTS.items()}
_JOINTURES_CIM = {cim: neutre for neutre, cim in JOINTURES.items()}


@dataclass
class ElementCim:
    """Un CIMMarkerGraphic lu. Sans contour, c'est un point qui porte un caractère, un marqueur ou un texte."""
    source: dict
    surface: bool
    contours: list  # dans le carré de -50 à 50
    graphiques: list = field(default_factory=list)  # du dessin neutre, avant « normaliser »
    restes: list = field(default_factory=list)  # couches de symbole qu'un dessin ne sait pas porter


@dataclass
class MarqueurCim:
    taille: float  # « size », en points : la hauteur du cadre
    largeur: float  # du cadre, dans ses unités
    hauteur: float
    centre: tuple[float, float]
    elements: list[ElementCim] = field(default_factory=list)

    @property
    def cote(self) -> float:
        return max(self.largeur, self.hauteur)


def depuis_cim(marqueur: dict, couleur_depuis_cim: Callable[[Any], Optional[list]]) -> tuple[list, float, list]:
    """CIMVectorMarker → (dessin, facteur, restes).

    - facteur : taille neutre (côté du carré) = « size » d'ArcGIS × facteur ;
    - restes : ce qui n'est pas dans le dessin, à traiter ou à annoncer par l'appelant (graphiques sans contour,
      comme un point qui porte un autre marqueur ou un texte ; couches de symbole autres qu'un aplat ou un trait).

    Lève DessinRefuse si le marqueur est illisible."""
    lu = analyser_cim(marqueur, couleur_depuis_cim)
    dessin, facteur = normaliser([g for e in lu.elements for g in e.graphiques])
    restes = [r for e in lu.elements for r in (e.restes if e.contours else [e.source])]
    return dessin, facteur * lu.cote / lu.hauteur, restes


def analyser_cim(marqueur: dict, couleur_depuis_cim: Callable[[Any], Optional[list]]) -> MarqueurCim:
    """Contenu d'un CIMVectorMarker, graphique par graphique et dans l'ordre du dessin. Lève DessinRefuse s'il est illisible."""
    try:
        return _analyser_cim(marqueur, couleur_depuis_cim)
    except DessinRefuse:
        raise
    except (TypeError, IndexError, KeyError, AttributeError, ValueError, ArithmeticError) as e:
        raise DessinRefuse("géométrie de marqueur illisible") from e


def _analyser_cim(marqueur: dict, couleur_depuis_cim: Callable[[Any], Optional[list]]) -> MarqueurCim:
    sources = marqueur.get("markerGraphics") or []
    contours_de = [contours_cim(g.get("geometry") or {}) for g in sources]
    if len(sources) > MAX_GRAPHIQUES or sum(len(c) for contours in contours_de for c in contours) > MAX_POINTS:
        raise DessinRefuse("marqueur trop complexe")
    xmin, ymin, xmax, ymax = _cadre(marqueur, contours_de)
    taille = float(marqueur.get("size") or 0) or 10
    lu = MarqueurCim(taille, xmax - xmin, ymax - ymin, ((xmin + xmax) / 2, (ymin + ymax) / 2))
    k = 2 * DEMI_COTE / lu.cote
    matrice = (k, 0, 0, k, -k * lu.centre[0], -k * lu.centre[1])
    # ArcGIS n'agrandit les traits avec le marqueur que si « scaleSymbolsProportionally » est vrai
    fixe = not marqueur.get("scaleSymbolsProportionally")
    par_point = k * lu.hauteur / taille if fixe else k
    points = 0  # du dessin produit
    for g, contours in zip(sources, contours_de):
        element = ElementCim(g, est_surface(g.get("geometry") or {}), [[appliquer(matrice, p) for p in c] for c in contours])
        lu.elements.append(element)
        if not contours:
            continue
        couches = (g.get("symbol") or {}).get("symbolLayers") or []
        for fond, trait, epaisseur, style in _peintures(couches, element.surface, couleur_depuis_cim, element.restes):
            points += sum(len(c) for c in contours)
            if points > MAX_POINTS:  # une même forme répétée par des centaines d'aplats
                raise DessinRefuse("marqueur trop complexe")
            x = graphique("surface" if element.surface else "ligne", element.contours, fond, trait, epaisseur * par_point,
                          {**style, "fixe": fixe})
            if x:
                element.graphiques.append(x)
    return lu


def est_surface(geometrie: dict) -> bool:
    return "rings" in geometrie or "curveRings" in geometrie


def contours_cim(geometrie: dict) -> list:
    """Contours d'une géométrie CIM, dans ses propres unités."""
    return [_contour_cim(partie) for partie in _parties(geometrie)]


def _parties(geometrie: dict) -> list:
    return [p for cle in ("rings", "curveRings", "paths", "curvePaths") for p in geometrie.get(cle) or [] if p]


def _cadre(marqueur: dict, contours_de: list) -> tuple[float, float, float, float]:
    """Cadre (xmin, ymin, xmax, ymax) dont la hauteur vaut « size » et dont le centre se pose sur le point."""
    cadre = marqueur.get("frame") or {}
    xmin, ymin, xmax, ymax = (float(cadre.get(cle, 0)) for cle in ("xmin", "ymin", "xmax", "ymax"))
    if not marqueur.get("respectFrame"):
        # Mesuré dans ArcGIS Pro 3.7 : la hauteur du contenu vaut « size », et (0, 0) est sur le point
        ys = [p[1] for contours in contours_de for contour in contours for p in aplati(contour, 8)]
        if ys and max(ys) > min(ys):
            demi = (max(ys) - min(ys)) / 2
            xmin, ymin, xmax, ymax = -demi, -demi, demi, demi
    largeur, hauteur = xmax - xmin, ymax - ymin
    if not (math.isfinite(largeur) and math.isfinite(hauteur)) or largeur <= 0 or hauteur <= 0:
        raise DessinRefuse("cadre de marqueur vide")
    return xmin, ymin, xmax, ymax


def _peintures(couches: list, surface: bool, couleur_depuis_cim: Callable[[Any], Optional[list]], restes: list) -> list:
    """Couches de symbole d'un graphique → [(fond, trait, épaisseur en points, réglages du trait)], de la plus basse à la plus haute.
    Un trait posé juste au-dessus d'un fond va avec lui dans le même graphique."""
    peintures: list = []
    for sl in reversed(couches):  # CIM : la première couche est au-dessus
        if not sl.get("enable", True):
            continue
        type_ = sl.get("type")
        if type_ == "CIMSolidFill" and surface:
            couleur = couleur_depuis_cim(sl.get("color"))
            if couleur and couleur[3]:
                if couleur[3] == 255 and peintures and peintures[-1][1] is None:
                    peintures.pop()  # un aplat opaque cache celui de la même forme, juste dessous
                peintures.append((couleur, None, 0.0, {}))
        elif type_ == "CIMSolidStroke":
            couleur = couleur_depuis_cim(sl.get("color"))
            epaisseur = float(sl.get("width") or 0)
            if not couleur or not couleur[3] or epaisseur <= 0:
                continue
            onglet = sl.get("miterLimit")
            style = {"bout": _BOUTS_CIM.get(sl.get("capStyle")), "jointure": _JOINTURES_CIM.get(sl.get("joinStyle")),
                     "onglet": float(onglet) if isinstance(onglet, (int, float)) else None}
            if peintures and peintures[-1][1] is None:
                peintures[-1] = (peintures[-1][0], couleur, epaisseur, style)
            else:
                peintures.append((None, couleur, epaisseur, style))
        else:
            restes.append(sl)
    return peintures


def _contour_cim(partie: list) -> list:
    """Anneau ou chemin CIM → contour : points, courbes « b » (Bézier), arcs « a » (ellipse) et « c » (cercle)."""
    contour = [[float(partie[0][0]), float(partie[0][1])]]
    for s in partie[1:]:
        depart = contour[-1][:2]
        if isinstance(s, dict) and "b" in s:
            fin, c1, c2 = s["b"][:3]
            contour.append([float(v) for v in (*fin[:2], *c1[:2], *c2[:2])])
        elif isinstance(s, dict) and "c" in s:
            contour += _arc_trois_points(depart, s["c"][0], s["c"][1])
        elif isinstance(s, dict) and "a" in s:
            contour += _arc_centre(depart, s["a"])
        elif isinstance(s, dict):
            raise DessinRefuse("segment de courbe inconnu")
        else:
            contour.append([float(s[0]), float(s[1])])
    return contour


def _arc_trois_points(depart: list, fin: list, passage: list) -> list:
    """Arc de cercle qui part de « depart », passe par « passage » et arrive en « fin »."""
    x0, y0 = depart
    x1, y1 = float(fin[0]), float(fin[1])
    x2, y2 = float(passage[0]), float(passage[1])
    if [x1, y1] == [x0, y0] and [x2, y2] != [x0, y0]:
        raise DessinRefuse("arc de cercle fermé, au centre inconnu")
    d = 2 * (x0 * (y2 - y1) + x2 * (y1 - y0) + x1 * (y0 - y2))
    if abs(d) < 1e-9:  # trois points alignés
        return [[x1, y1]]
    a, b, c = x0 * x0 + y0 * y0, x2 * x2 + y2 * y2, x1 * x1 + y1 * y1
    cx = (a * (y2 - y1) + b * (y1 - y0) + c * (y0 - y2)) / d
    cy = (a * (x1 - x2) + b * (x0 - x1) + c * (x2 - x0)) / d
    rayon = math.hypot(x0 - cx, y0 - cy)
    return _arc(depart, [x1, y1], cx, cy, rayon, rayon, 0.0, horaire=d < 0)


def _arc_centre(depart: list, valeurs: list) -> list:
    """Arc « a » : [fin, centre, petit arc, sens horaire, rotation, demi-grand axe, rapport des axes]."""
    fin = [float(valeurs[0][0]), float(valeurs[0][1])]
    cx, cy = float(valeurs[1][0]), float(valeurs[1][1])
    horaire = bool(valeurs[3]) if len(valeurs) > 3 else True
    if len(valeurs) >= 7:
        rotation, rayon, rapport = float(valeurs[4]), float(valeurs[5]), float(valeurs[6])
    else:
        rotation, rayon, rapport = 0.0, math.hypot(depart[0] - cx, depart[1] - cy), 1.0
    return _arc(depart, fin, cx, cy, rayon, rayon * rapport, rotation, horaire)


def _arc(depart: list, fin: list, cx: float, cy: float, ra: float, rb: float, rotation: float, horaire: bool) -> list:
    ra, rb = ra or 1e-9, rb or 1e-9
    co, si = math.cos(rotation), math.sin(rotation)

    def parametre(x: float, y: float) -> float:
        return math.atan2((-si * (x - cx) + co * (y - cy)) / rb, (co * (x - cx) + si * (y - cy)) / ra)

    debut = parametre(*depart)
    etendue = parametre(*fin) - debut
    while horaire and etendue >= -1e-9:  # même départ et même fin : un tour complet
        etendue -= 2 * math.pi
    while not horaire and etendue <= 1e-9:
        etendue += 2 * math.pi
    points = arc_beziers(cx, cy, ra * co, ra * si, -rb * si, rb * co, debut, etendue)
    points[-1][:2] = fin
    return points
