"""Symbole calculé pour chaque entité dans ArcGIS Pro, hors des propriétés simples de dynamiques.py :

- variable visuelle « Taille selon un champ » (aussi celle des symboles proportionnels) → taille ou épaisseur
  définie par les données de chaque couche du symbole ;
- rotation d'un marqueur reliée à une expression → rotation selon un champ de toute la couche.

Mesuré par le dessin (ArcGIS Pro 3.7) : « Graduated » est linéaire entre les deux bornes et borné au-delà ;
« Expression » donne directement la taille, sans borne ; « valueRepresentation » (rayon, largeur…) ne change rien ;
la plus grande couche du symbole reçoit cette taille, les autres suivent en proportion, décalages compris ;
sans valeur, le symbole garde sa taille fixe. La rotation reliée remplace celle du marqueur.
"""
from __future__ import annotations

import re
from dataclasses import replace
from typing import Any, Optional

from . import dynamiques
from .marqueurs_lyrx import sens_direct
from .modele import CoucheSymbole, Dynamique, Rendu, Symbole


def symboles(rendu: Rendu) -> list[Symbole]:
    return [s for s in [rendu.symbole_defaut] + [x for k in rendu.classes for x in [k.symbole] + k.variantes] if s is not None]


def expression_de_variable(lecteur: Any, v: dict, ou: str) -> Optional[str]:
    """Valeur d'entrée d'une variable visuelle, en langage QGIS."""
    vei = v.get("valueExpressionInfo") or {}
    if vei.get("expression"):
        if re.search(r"\$view\b|\b(var|return)\b", vei["expression"]):
            raise dynamiques.NonConvertible("expression Arcade non traduite")
        return lecteur.conv.expr.vers_qgis(vei["expression"], "Arcade", ou)
    if v.get("expression"):
        return lecteur.conv.expr.vers_qgis(v["expression"], "VBScript", ou)
    return '"' + v["field"].replace('"', '""') + '"' if v.get("field") else None


def variable_de_taille(lecteur: Any, v: dict, ou: str) -> Dynamique:
    """CIMSizeVisualVariable → taille calculée du symbole entier, en points (« nul » : à remplir, taille fixe)."""
    sorte = v.get("variableType")
    if sorte not in ("Graduated", "Expression"):
        raise dynamiques.NonConvertible(f"variable « {sorte} »")
    if v.get("normalizationType") not in (None, "Nothing") or v.get("normalizationField"):
        raise dynamiques.NonConvertible("valeurs normalisées")
    if v.get("sizeValues") or v.get("dataValues"):
        raise dynamiques.NonConvertible("plusieurs paliers de taille")
    expression = expression_de_variable(lecteur, v, ou)
    if not expression:
        raise dynamiques.NonConvertible("sans champ ni expression")
    if sorte == "Expression":
        return Dynamique(expression=expression, unite="Point")
    # ArcGIS n'écrit pas les nombres nuls
    val_min, val_max, mini, maxi = (float(v.get(k) or 0) for k in ("minValue", "maxValue", "minSize", "maxSize"))
    if val_max <= val_min:
        raise dynamiques.NonConvertible("bornes de valeurs vides")
    return Dynamique(expression=expression, transformation={
        "sorte": "taille", "methode": "lineaire", "exposant": 1.0, "val_min": round(val_min, 6), "val_max": round(val_max, 6),
        "min": round(mini, 6), "max": round(maxi, 6), "nul": 0.0})


def appliquer_taille(lecteur: Any, v: dict, rendu: Rendu, brut: dict, ou: str) -> None:
    """Pose la variable de taille sur toutes les couches des symboles du rendu ; lève NonConvertible sans rien changer."""
    dyn = variable_de_taille(lecteur, v, ou)
    poses: list[tuple[CoucheSymbole, str, Dynamique]] = []
    decale = False
    for s in symboles(rendu):
        cle = {"point": "taille", "ligne": "largeur"}.get(s.genre)
        if cle is None:
            raise dynamiques.NonConvertible("symbole de surface")
        if s.genre == "ligne" and any(c.type != "trait_uni" or c.props.get("tirets") or c.props.get("decalage") for c in s.couches):
            raise dynamiques.NonConvertible("ligne qui n'est pas un trait simple")
        reference = max((float(c.props.get(cle) or 0) for c in s.couches), default=0)
        if reference <= 0 or any(cle in c.dynamiques for c in s.couches):
            raise dynamiques.NonConvertible("taille fixe du symbole nulle ou déjà calculée")
        for c in s.couches:
            fixe = float(c.props.get(cle) or 0)
            d = dynamiques.multiplier(dyn, round(fixe / reference, 9))
            if d.transformation:
                d = replace(d, transformation={**d.transformation, "nul": round(fixe, 6)})
            poses.append((c, cle, d))
            decale = decale or bool(c.props.get("decalage_x") or c.props.get("decalage_y"))
    for c, cle, d in poses:
        c.dynamiques[cle] = d
    if decale:
        lecteur.rapport.avertir(ou, "Taille selon un champ : dans QGIS, le décalage du marqueur reste celui de la taille fixe.")
    if _contours_proportionnels(brut):
        lecteur.rapport.avertir(ou, "Taille selon un champ : dans QGIS, l'épaisseur du contour des marqueurs ne grandit pas avec eux.")
    lecteur.rapport.info(ou, "Variable visuelle « Taille selon un champ » convertie en taille définie par les données.")


def _contours_proportionnels(objet: Any) -> bool:
    """Vrai si un marqueur du rendu ArcGIS agrandit ses contours avec lui (« scaleSymbolsProportionally »)."""
    if isinstance(objet, list):
        return any(_contours_proportionnels(x) for x in objet)
    if not isinstance(objet, dict):
        return False
    if objet.get("type") == "CIMVectorMarker" and objet.get("scaleSymbolsProportionally"):
        for g in objet.get("markerGraphics") or []:
            couches = ((g or {}).get("symbol") or {}).get("symbolLayers") or [] if isinstance(g, dict) else []
            if any(isinstance(c, dict) and c.get("type") == "CIMSolidStroke" and c.get("enable", True) and c.get("width") for c in couches):
                return True
    return any(_contours_proportionnels(x) for x in objet.values())


class Rotations:
    """Rotations reliées à une expression, relevées pendant la lecture des marqueurs d'une couche."""

    def __init__(self, lecteur: Any):
        self.lecteur = lecteur
        self.relevees: list[tuple[Optional[str], list[CoucheSymbole], float]] = []

    def prendre(self, sl: dict, ou: str) -> tuple[dict, Optional[str], float]:
        """Marqueur à lire sans sa rotation reliée, l'angle QGIS correspondant (None sinon) et l'angle fixe retiré."""
        cle = (sl.get("primitiveName"), "Rotation")
        o = self.lecteur._remplacements.get(cle) if sl.get("primitiveName") else None
        texte = ((o or {}).get("valueExpressionInfo") or {}).get("expression") or ""
        if not texte or re.search(r"\b(var|return|if|for)\b|;", texte):
            return sl, None, 0.0
        expression = self.lecteur.conv.expr.vers_qgis(texte, "Arcade", ou + " > rotation")
        if not expression:
            return sl, None, 0.0
        del self.lecteur._remplacements[cle]
        expression = re.sub(r"\s*\|\|\s*", " + ", expression)  # un angle est un nombre
        if not sl.get("rotateClockwise"):  # QGIS tourne dans le sens des aiguilles d'une montre
            expression = f"-{expression}" if re.fullmatch(r'"(?:[^"]|"")+"', expression) else f"-({expression})"
        return {**sl, "rotation": 0}, expression, float(sens_direct(sl).get("rotation") or 0)

    def poser(self, rendu: Optional[Rendu], ou: str) -> None:
        """Une seule rotation pour tous les marqueurs → rotation de la couche ; sinon, les angles fixes reviennent."""
        trouvees = {e for e, _, _ in self.relevees if e}
        if not trouvees or rendu is None:
            return
        if len(trouvees) == 1 and all(e for e, _, _ in self.relevees) and not rendu.rotation_expression:
            rendu.rotation_expression, rendu.rotation_type = trouvees.pop(), "geographique"
            return
        for e, couches, angle in self.relevees:
            for c in couches if e else []:
                c.props["angle"] = float(c.props.get("angle") or 0) + angle
        self.lecteur.rapport.perte(ou, "Rotations reliées à des expressions différentes selon les marqueurs : non converties, "
                                       "les angles fixes sont gardés.", "À refaire dans QGIS par une propriété définie par les données.")
