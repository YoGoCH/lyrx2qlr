"""Rampes de couleurs continues : liste neutre d'arrêts [[position de 0 à 1, [R, V, B, A]], …] des deux côtés.

Sert aux rasters (étirement) et aux cartes de chaleur."""
from __future__ import annotations

import colorsys
import re
# Contrôle de sécurité (B405) : éléments seulement ; la lecture passe par xml_sur.lire
import xml.etree.ElementTree as ET  # nosec B405
from typing import Any, Optional

from .proprietes import Convertisseur

NOIR, BLANC = [0, 0, 0, 255], [255, 255, 255, 255]
GRIS = [[0.0, NOIR], [1.0, BLANC]]
_TOLERANCE = 1.013  # écart de couleur (sur 255) sous lequel un arrêt est inutile ; pas un entier : les écarts tombent souvent juste sur 1
_ARRET = re.compile(r":(?=[\d.eE+-]+;)")  # les couleurs récentes de QGIS contiennent aussi des « : » (« rgb:0.1,… »)


def melange(a: list, b: list, t: float) -> list[int]:
    return [round(x + (y - x) * t) for x, y in zip(a, b)]


def couleur_a(arrets: list, p: float) -> list[int]:
    """Couleur de la rampe à la position p."""
    if p <= arrets[0][0]:
        return list(arrets[0][1])
    for (p0, c0), (p1, c1) in zip(arrets, arrets[1:]):
        if p <= p1:
            return melange(c0, c1, (p - p0) / (p1 - p0)) if p1 > p0 else list(c1)
    return list(arrets[-1][1])


def inverser(arrets: list) -> list:
    return [[round(1 - p, 6), c] for p, c in reversed(arrets)]


def simplifier(arrets: list) -> list:
    """Retire les arrêts alignés avec leurs voisins (ArcGIS découpe parfois une rampe en 256 morceaux).
    Refaire la simplification ne change plus rien."""
    # À une même position (changement net), deux arrêts suffisent ; un seul au début et à la fin.
    arrets = [a for i, a in enumerate(arrets) if not (0 < i < len(arrets) - 1 and arrets[i - 1][0] == a[0] == arrets[i + 1][0])]
    while len(arrets) > 2 and arrets[1][0] == arrets[0][0]:
        arrets = arrets[1:]
    while len(arrets) > 2 and arrets[-2][0] == arrets[-1][0]:
        arrets = arrets[:-1]
    garder = {0, len(arrets) - 1}
    a_voir = [(0, len(arrets) - 1)]
    while a_voir:
        i, j = a_voir.pop()
        (p0, c0), (p1, c1) = arrets[i], arrets[j]
        pire, rang = _TOLERANCE, None
        for k in range(i + 1, j):
            p, c = arrets[k]
            t = (p - p0) / (p1 - p0) if p1 > p0 else 0
            e = round(max(abs(x0 + (x1 - x0) * t - x) for x0, x1, x in zip(c0, c1, c)), 3)
            if e > pire:
                pire, rang = e, k
        if rang is not None:
            garder.add(rang)
            a_voir += [(i, rang), (rang, j)]
    return [arrets[i] for i in sorted(garder)]


# == ArcGIS =====================================================================
def _morceau(conv: Convertisseur, r: dict, ou: str) -> Optional[list]:
    t = r.get("type")
    if t == "CIMMultipartColorRamp":
        parties = [(p, _morceau(conv, p, ou)) for p in r.get("colorRamps") or [] if isinstance(p, dict)]
        poids = r.get("weights") or []
        if len(poids) != len(parties) or not all(isinstance(x, (int, float)) and x >= 0 for x in poids) or sum(poids) <= 0:
            poids = [1] * len(parties)
        total, debut, arrets = sum(poids), 0.0, []
        for (_, partie), w in zip(parties, poids):
            if partie is None:
                return None
            for p, c in partie:
                arret = [round((debut + p * w) / total, 6), c]
                if not arrets or arrets[-1] != arret:
                    arrets.append(arret)
            debut += w
        return arrets or None
    if t == "CIMFixedColorRamp":
        couleurs = [conv.couleur_lyrx_vers_pivot(c, ou) for c in r.get("colors") or []]
        if len(couleurs) < 2 or None in couleurs:
            return None
        return [[round(i / (len(couleurs) - 1), 6), c] for i, c in enumerate(couleurs)]
    if t not in ("CIMLinearContinuousColorRamp", "CIMPolarContinuousColorRamp"):
        return None
    bruts = [r.get("fromColor"), r.get("toColor")]
    couleurs = [conv.couleur_lyrx_vers_pivot(c, ou) for c in bruts]
    if None in couleurs:
        return None
    a, b = couleurs
    if t == "CIMPolarContinuousColorRamp":
        return _polaire(a, b, r.get("polarDirection") or "Auto", bruts)
    if all(c.get("type") == "CIMLABColor" for c in bruts):  # ArcGIS interpole alors en CIELAB
        va, vb = (list(c["values"][:3]) + [c["values"][3] if len(c["values"]) > 3 else 100] for c in bruts)
        return [[i / 8, conv.couleur_lyrx_vers_pivot({"type": "CIMLABColor", "values": [x + (y - x) * i / 8 for x, y in zip(va, vb)]}, ou)]
                for i in range(9)]
    return [[0.0, a], [1.0, b]]


def _polaire(a: list, b: list, sens: str, bruts: list) -> list:
    """Interpolation dans le cercle des teintes (HSV)."""
    (h0, s0, v0), (h1, s1, v1) = (colorsys.rgb_to_hsv(*(x / 255 for x in c[:3])) for c in (a, b))
    teintes = [c["values"][0] / 360 if c.get("type") == "CIMHSVColor" and c.get("values") and c["values"][0] >= 0 else h
               for c, h in zip(bruts, (h0, h1))]
    h0, h1 = teintes
    if s0 == 0:
        h0 = h1
    if s1 == 0:
        h1 = h0
    # Mesuré dans ArcGIS Pro : « Clockwise » suit les teintes croissantes, les autres sens prennent le plus court chemin.
    ecart = (h1 - h0) % 1.0
    if sens != "Clockwise" and ecart > 0.5:
        ecart -= 1
    n = 16
    arrets = []
    for i in range(n + 1):
        t = i / n
        rvb = colorsys.hsv_to_rgb((h0 + ecart * t) % 1.0, s0 + (s1 - s0) * t, v0 + (v1 - v0) * t)
        arrets.append([t, [round(x * 255) for x in rvb] + [round(a[3] + (b[3] - a[3]) * t)]])
    arrets[0][1], arrets[-1][1] = a, b
    return arrets


def lire_lyrx(conv: Convertisseur, r: Any, ou: str) -> list:
    arrets = _morceau(conv, r, ou) if isinstance(r, dict) else None
    if not arrets or len(arrets) < 2:
        conv.rapport.perte(ou, f"Rampe de couleurs « {(r or {}).get('type', '?') if isinstance(r, dict) or not r else '?'} » non convertie : "
                               "dégradé du noir au blanc utilisé.")
        return [list(x) for x in GRIS]
    return simplifier(arrets)


def ecrire_lyrx(conv: Convertisseur, arrets: list) -> dict:
    def partie(c0: list, c1: list) -> dict:
        espace = {"type": "CIMICCColorSpace", "url": "Default RGB"}
        return {"type": "CIMLinearContinuousColorRamp", "colorSpace": espace,
                "fromColor": conv.couleur_pivot_vers_lyrx(c0), "toColor": conv.couleur_pivot_vers_lyrx(c1)}
    morceaux = [(p1 - p0, partie(c0, c1)) for (p0, c0), (p1, c1) in zip(arrets, arrets[1:]) if p1 > p0]
    if len(morceaux) == 1:
        return morceaux[0][1]
    return {"type": "CIMMultipartColorRamp", "colorRamps": [m for _, m in morceaux], "weights": [round(w, 6) for w, _ in morceaux]}


# == QGIS =======================================================================
def lire_qgis(conv: Convertisseur, r: Optional[ET.Element], ou: str) -> list:
    """Élément <colorramp> de QGIS."""
    props = {}
    if r is not None:
        props = {o.get("name"): o.get("value", "") for o in r.iter("Option") if o.get("name")}
        props.update({p.get("k"): p.get("v", "") for p in r.findall("prop") if p.get("k") not in props})
    try:
        debut, fin = (conv.couleur_qgis_vers_pivot(props.get(k)) for k in ("color1", "color2"))
        if r is None or r.get("type") not in ("gradient", "cpt-city") or not debut or not fin:
            raise ValueError
        arrets = [[0.0, debut]]
        for morceau in filter(None, _ARRET.split(props.get("stops") or "")):
            champs = morceau.split(";")
            c = conv.couleur_qgis_vers_pivot(champs[1])
            if c is None:
                raise ValueError
            arrets.append([round(min(1.0, max(0.0, float(champs[0]))), 6), c])
        arrets.append([1.0, fin])
        arrets.sort(key=lambda a: a[0])
        if len(champs := _ARRET.split(props.get("stops", ""))[0].split(";")) > 2 and champs[2] not in ("rgb", ""):
            conv.rapport.avertir(ou, f"Rampe de couleurs interpolée en « {champs[2]} » dans QGIS : interpolée en RVB dans ArcGIS Pro.")
        if props.get("discrete") == "1":  # paliers : chaque couleur reste jusqu'à l'arrêt suivant
            arrets = [x for (p0, c0), (p1, _) in zip(arrets, arrets[1:]) for x in ([p0, c0], [p1, c0])] + [arrets[-1]]
        return simplifier(arrets)
    except (ValueError, IndexError):
        conv.rapport.perte(ou, f"Rampe de couleurs « {r.get('type') if r is not None else '?'} » non convertie : dégradé du noir au blanc utilisé.")
        return [list(x) for x in GRIS]


def ecrire_qgis(conv: Convertisseur, arrets: list) -> ET.Element:
    e = ET.Element("colorramp", type="gradient", name="[source]")
    carte = ET.SubElement(e, "Option", type="Map")
    props = {"color1": conv.couleur_pivot_vers_qgis(arrets[0][1]), "color2": conv.couleur_pivot_vers_qgis(arrets[-1][1]),
             "discrete": "0", "rampType": "gradient",
             "stops": ":".join(f"{p:.6g};{conv.couleur_pivot_vers_qgis(c)}" for p, c in arrets[1:-1])}
    for cle, valeur in props.items():
        if valeur:
            ET.SubElement(carte, "Option", name=cle, value=valeur, type="QString")
    return e
