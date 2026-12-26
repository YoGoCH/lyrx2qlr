"""Couches de symbole QGIS récrites avec d'autres couches de QGIS que lyrx2qlr sait déjà convertir, même dessin :

- « HashLine » (trait à hachures) → « MarkerLine » dont le marqueur est un trait simple ;
- « FilledMarker » (marqueur rempli par un symbole de surface) → un « SimpleMarker » par couche du remplissage ;
- « EllipseMarker » → « SimpleMarker » si la largeur égale la hauteur, sinon « SvgMarker » avec le dessin de la forme.
- « PointPatternFill » dont une colonne sur deux est décalée, ou une ligne sur deux d'autre chose qu'un demi-pas → quatre
  grilles régulières de pas doubles (ArcGIS Pro ne connaît que le demi-pas d'une ligne sur deux).

Ce qui n'a pas d'équivalent exact rend None : la couche est alors annoncée comme non convertie.
"""
from __future__ import annotations

import base64
# Contrôle de sécurité (B405) : ce module écrit du XML et n'en lit jamais (la lecture passe par xml_sur)
import xml.etree.ElementTree as ET  # nosec B405
from typing import Callable, Optional

from .proprietes import Convertisseur, _texte_nombre

Lecture = Callable[[ET.Element], dict]
CLASSES = ("HashLine", "FilledMarker", "EllipseMarker", "PointPatternFill")


def equivalents(couche: ET.Element, lire: Lecture, conv: Convertisseur, ou: str) -> Optional[list[ET.Element]]:
    """Couches QGIS équivalentes, de la plus basse à la plus haute ; None si la couche n'a pas d'équivalent."""
    try:
        return {"HashLine": _hachures, "FilledMarker": _rempli, "EllipseMarker": _ellipse, "PointPatternFill": _grille}[couche.get("class", "")](couche, lire, conv, ou)
    except (TypeError, ValueError):
        return None


def _couche(classe: str, props: dict, modele: ET.Element) -> ET.Element:
    nouvelle = ET.Element("layer", {**{k: v for k, v in modele.attrib.items() if k != "class"}, "class": classe})
    carte = ET.SubElement(nouvelle, "Option", type="Map")
    for k, v in props.items():
        ET.SubElement(carte, "Option", name=k, value=v, type="QString")
    for dd in modele.findall("data_defined_properties"):
        nouvelle.append(dd)
    return nouvelle


def _nul(texte: Optional[str]) -> bool:
    return all(float(x) == 0 for x in (texte or "0").split(","))


def _sous_couches(couche: ET.Element, lire: Lecture) -> Optional[list[tuple[ET.Element, dict]]]:
    """Couches dessinées du sous-symbole ; None s'il est transparent ou s'il a des effets ou des propriétés calculées."""
    sous = couche.find("symbol")
    if sous is None or float(sous.get("alpha", "1")) != 1:
        return None
    couches = [c for c in sous.findall("layer") if c.get("enabled", "1") != "0"]
    if any(o.get("name") == "active" and o.get("value") == "true" for c in couches for o in c.findall("data_defined_properties//Option")):
        return None
    if any(e.get("enabled") == "1" for c in couches for e in c.findall("effect")):
        return None
    return [(c, lire(c)) for c in couches]


def _trait(p: dict) -> Optional[dict]:
    """« SimpleLine » continu et sans décalage → contour d'un marqueur simple."""
    if p.get("use_custom_dash") == "1" or not _nul(p.get("offset")) or p.get("line_style", "solid") not in ("solid", "no"):
        return None
    return {"outline_color": p.get("line_color", "35,35,35,255"), "outline_style": p.get("line_style", "solid"),
            "outline_width": p.get("line_width", "0.26"), "outline_width_unit": p.get("line_width_unit", "MM"),
            "cap_style": p.get("capstyle", "square"), "joinstyle": p.get("joinstyle", "bevel")}


def _hachures(couche: ET.Element, lire: Lecture, conv: Convertisseur, ou: str) -> Optional[list[ET.Element]]:
    props = lire(couche)
    traits = _sous_couches(couche, lire)
    if not traits or any(c.get("class") != "SimpleLine" for c, _ in traits):
        return None
    contours = [_trait(p) for _, p in traits]
    if any(c is None for c in contours):
        return None
    nouvelle = _couche("MarkerLine", {k: v for k, v in props.items() if not k.startswith("hash_")}, couche)
    symbole = ET.SubElement(nouvelle, "symbol", type="marker", name="@0@0", alpha="1", clip_to_extent="1", force_rhr="0")
    for (c, _), contour in zip(traits, contours):
        marqueur = {"name": "line", "color": "0,0,0,0", "size": props.get("hash_length", "3"), "size_unit": props.get("hash_length_unit", "MM"),
                    "angle": props.get("hash_angle") or "0", "offset": "0,0", "scale_method": "diameter", **(contour or {})}
        symbole.append(_couche("SimpleMarker", marqueur, ET.Element("layer", enabled="1")))
    return [nouvelle]


def _rempli(couche: ET.Element, lire: Lecture, conv: Convertisseur, ou: str) -> Optional[list[ET.Element]]:
    props = lire(couche)
    fonds = _sous_couches(couche, lire)
    if not fonds:
        return None
    sorties = []
    for c, p in fonds:
        if c.get("class") == "SimpleLine":
            contour = _trait(p)
            if contour is None:
                return None
            peinture = {"color": "0,0,0,0", **contour}
        elif c.get("class") == "SimpleFill" and p.get("style", "solid") in ("solid", "no") and _nul(p.get("offset")):
            peinture = {"color": p.get("color", "0,0,255,255") if p.get("style", "solid") == "solid" else "0,0,0,0",
                        "outline_color": p.get("outline_color", "35,35,35,255"), "outline_style": p.get("outline_style", "solid"),
                        "outline_width": p.get("outline_width", "0.26"), "outline_width_unit": p.get("outline_width_unit", "MM"),
                        "joinstyle": p.get("joinstyle", "bevel")}
        else:
            return None
        sorties.append(_couche("SimpleMarker", {**{k: v for k, v in props.items() if k != "color"}, **peinture}, couche))
    return sorties


def _grille(couche: ET.Element, lire: Lecture, conv: Convertisseur, ou: str) -> Optional[list[ET.Element]]:
    props = lire(couche)

    def points(cle: str) -> float:
        valeur = float(props.get(cle) or 0)
        return conv.vers_points(valeur, props.get(cle + "_unit") or "MM", ou) if valeur else 0.0
    pas_x, pas_y = points("distance_x"), points("distance_y")
    dep_x, dep_y = points("displacement_x"), points("displacement_y")
    if pas_x <= 0 or pas_y <= 0 or (not dep_y and (not dep_x or abs(dep_x - pas_x / 2) <= 0.05 * pas_x)):
        return None  # grille ordinaire
    if any(o.get("name") == "active" and o.get("value") == "true" for o in couche.findall("data_defined_properties//Option")) or any(
            float(props.get(f"random_deviation_{axe}") or 0) for axe in "xy"):
        return None
    if abs(dep_x) > pas_x or abs(dep_y) > pas_y:
        return None  # QGIS coupe alors une partie du motif : approché et annoncé comme avant
    tailles = [conv.vers_points(float(p["size"]), p.get("size_unit") or "MM", ou) for c in couche.findall("symbol/layer")
               for p in [lire(c)] if p.get("size")]
    if max(tailles, default=0) > min(pas_x, pas_y):
        conv.rapport.avertir(ou, "Grille de marqueurs décalée dont les marqueurs se touchent : leur ordre de dessin peut différer.")
    # Mesuré par le dessin (QGIS 3.44) : lignes impaires vers la droite, colonnes impaires vers le haut ; les colonnes
    # décalées sont les paires quand le motif est tourné.
    decalee = 0 if float(props.get("angle") or 0) else 1
    base = {k: v for k, v in props.items() if not k.startswith(("displacement_", "distance_", "offset_"))}
    grilles = []
    for i in (0, 1):
        for j in (0, 1):
            valeurs = {"distance_x": 2 * pas_x, "distance_y": 2 * pas_y, "offset_x": points("offset_x") + i * pas_x + j * dep_x,
                       "offset_y": points("offset_y") + j * pas_y - (dep_y if i == decalee else 0)}
            grille = _couche("PointPatternFill", {**base, **{k: _texte_nombre(v, 6) for k, v in valeurs.items()},
                                                  **{k + "_unit": "Point" for k in valeurs}}, couche)
            grille.extend(couche.findall("symbol"))
            grilles.append(grille)
    return grilles


def _ellipse(couche: ET.Element, lire: Lecture, conv: Convertisseur, ou: str) -> Optional[list[ET.Element]]:
    props = lire(couche)
    formes = conv.cat.d["formes"]["ellipses_qgis"]
    forme = formes.get(props.get("symbol_name", "circle"))
    if forme is None or props.get("outline_style", "solid") not in ("solid", "no"):
        return None
    if any(o.get("name") == "active" and o.get("value") == "true" for o in couche.findall("data_defined_properties//Option")):
        return None  # largeur et hauteur calculées : pas d'équivalent

    def points(cle: str, defaut: str) -> float:
        return conv.vers_points(float(props.get(cle) or defaut), props.get(cle + "_unit") or "MM", ou)
    largeur, hauteur = points("symbol_width", "4"), points("symbol_height", "3")
    if largeur <= 0 or hauteur <= 0:
        return None
    # Point d'ancrage (0 = gauche / haut, 2 = droite / bas) : la forme est décalée d'une demi-taille ; y vers le bas.
    dx, dy = (conv.vers_points(float(x), props.get("offset_unit") or "MM", ou) for x in (props.get("offset") or "0,0").split(","))
    dx += {"0": 0.5, "2": -0.5}.get(props.get("horizontal_anchor_point", "1"), 0) * largeur
    dy += {"0": 0.5, "2": -0.5}.get(props.get("vertical_anchor_point", "1"), 0) * hauteur
    def n(x: float) -> str:
        return _texte_nombre(x, 6)
    communes = {"offset": f"{n(dx)},{n(dy)}", "offset_unit": "Point", "angle": props.get("angle") or "0", "size": n(largeur), "size_unit": "Point"}
    trait = {k: props[k] for k in ("outline_color", "outline_style", "outline_width", "outline_width_unit", "joinstyle", "cap_style") if k in props}
    if abs(largeur - hauteur) < 1e-6:
        return [_couche("SimpleMarker", {"name": forme["simple"], "color": props.get("color", "255,255,255,255"), "scale_method": "diameter",
                                         **trait, **communes}, couche)]
    epaisseur = points("outline_width", "0") or float(conv.cat.unites.get("trait_fin_points", 0.75))
    fond, bord = conv.couleur_qgis_vers_pivot(props.get("color")), conv.couleur_qgis_vers_pivot(props.get("outline_color"))

    def peinture(nom: str, c: Optional[list]) -> str:
        return f'{nom}="rgb({int(c[0])},{int(c[1])},{int(c[2])})" {nom}-opacity="{n(c[3] / 255)}"' if c and c[3] else f'{nom}="none"'
    if props.get("outline_style") == "no":
        bord = None
    jointure = {"round": "round", "bevel": "bevel"}.get(props.get("joinstyle", "bevel"), "miter")
    if forme["simple"] == "circle":
        trace = f'<ellipse cx="{n(largeur / 2)}" cy="{n(hauteur / 2)}" rx="{n(largeur / 2)}" ry="{n(hauteur / 2)}"'
    else:
        trace = '<polygon points="' + " ".join(f"{n(x * largeur)},{n(y * hauteur)}" for x, y in forme["sommets"]) + '"'
    marge = 4 * epaisseur + max(largeur, hauteur) / 4  # le contour déborde de la forme, pas du SVG
    l_svg, h_svg = largeur + 2 * marge, hauteur + 2 * marge
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{n(l_svg)}" height="{n(h_svg)}" viewBox="{n(-marge)} {n(-marge)} {n(l_svg)} {n(h_svg)}">'
           f'{trace} {peinture("fill", fond)} {peinture("stroke", bord)} stroke-width="{n(epaisseur)}" stroke-linejoin="{jointure}"/></svg>')
    nom = "base64:" + base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return [_couche("SvgMarker", {"name": nom, **communes, "size": n(l_svg)}, couche)]
