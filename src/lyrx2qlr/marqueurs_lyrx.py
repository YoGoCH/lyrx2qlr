"""Marqueurs vectoriels d'ArcGIS Pro (CIMVectorMarker) → couches de marqueur du modèle neutre.

Un marqueur vectoriel est une petite pile de graphiques : formes, mais aussi points qui portent eux-mêmes un
caractère de police, un autre marqueur vectoriel ou un texte. Tous sont lus, dans l'ordre du dessin :

- une forme que QGIS connaît exactement (cercle, carré, étoile…) devient un « marqueur_simple », facile à modifier ;
- le reste des formes devient un « marqueur_vectoriel » (un dessin, écrit en SVG intégré dans QGIS) ;
- un caractère ou un texte d'un seul caractère devient un « marqueur_police », à sa place dans la pile.

Mesuré dans ArcGIS Pro 3.7 : l'ancrage (« anchorPoint ») tourne avec le marqueur, le décalage (« offsetX »,
« offsetY ») ne tourne pas ; un élément porté par un point suit toujours l'échelle taille / hauteur du cadre.
"""
from __future__ import annotations

import json
from dataclasses import replace
from typing import Any, Optional

from . import dessins, dynamiques, images
from .modele import CoucheSymbole

MAX_PROFONDEUR = 4
MAX_POINTS_FICHIER = 200_000
MAX_TAILLE = 1e6  # points
TOLERANCE_FORME = 1.5  # écart qu'on ne voit pas, dans un carré de 100
_CADRE_ECRIT = {"xmin": -dessins.DEMI_COTE, "ymin": -dessins.DEMI_COTE, "xmax": dessins.DEMI_COTE, "ymax": dessins.DEMI_COTE}
_CLES_LUES = {"markerGraphics", "size", "rotation", "offsetX", "offsetY", "anchorPoint", "anchorPointUnits", "frame",
              "respectFrame", "scaleSymbolsProportionally", "markerPlacement", "effects", "clippingPath"}


def sens_direct(sl: dict) -> dict:
    """Couche dont l'angle est en sens horaire (« rotateClockwise ») → la même en sens antihoraire, comme les autres."""
    angle = sl.get("rotation")
    if not sl.get("rotateClockwise") or not isinstance(angle, (int, float, type(None))):
        return sl
    return {**{k: v for k, v in sl.items() if k != "rotateClockwise"}, "rotation": -(angle or 0) % 360}


def ancre_en_decalage(sl: dict) -> tuple[dict, bool]:
    """Caractère ou image dont le point d'ancrage n'est pas au centre → (même couche avec ce déplacement dans son
    décalage, vrai). Faux si le déplacement est inconnu : ancrage donné en part d'un caractère dont on n'a pas la mesure."""
    ancre = sl.get("anchorPoint")
    if sl.get("type") not in ("CIMCharacterMarker", "CIMPictureMarker") or not isinstance(ancre, dict):
        return sl, True
    x, y, angle, dx, dy, taille = (v if isinstance(v, (int, float)) and abs(v) < MAX_TAILLE else 0 for v in (
        ancre.get("x"), ancre.get("y"), sl.get("rotation"), sl.get("offsetX"), sl.get("offsetY"), sl.get("size")))
    if not (x or y):
        return sl, True
    if sl.get("anchorPointUnits") != "Absolute":
        mesure = images.dimensions(sl.get("url")) if sl["type"] == "CIMPictureMarker" else None
        if mesure is None:
            return sl, False
        etirement = sl.get("scaleX") if isinstance(sl.get("scaleX"), (int, float)) else 1
        x, y = x * taille * mesure[0] / mesure[1] * etirement, y * taille
    x, y = dessins.tourner(x, y, angle)
    return {**{k: v for k, v in sl.items() if k != "anchorPoint"}, "offsetX": dx - x, "offsetY": dy - y}, True


class _Repere:
    """Passage des positions internes d'un marqueur (en points, depuis le centre du cadre) au décalage neutre."""

    def __init__(self, sl: dict, lu: dessins.MarqueurCim):
        self.lu = lu
        self.rotation = float(sl.get("rotation") or 0)
        self.echelle = lu.taille / lu.hauteur  # points par unité du cadre
        self.decalage = (float(sl.get("offsetX") or 0), float(sl.get("offsetY") or 0))
        ancre = sl.get("anchorPoint") or {}
        x, y = float(ancre.get("x") or 0), float(ancre.get("y") or 0)
        if sl.get("anchorPointUnits") != "Absolute":
            x, y = x * lu.largeur * self.echelle, y * lu.hauteur * self.echelle
        self.ancre = (x, y)
        if not all(abs(v) < MAX_TAILLE for v in (lu.taille * lu.cote / lu.hauteur, *self.ancre, *self.decalage, self.rotation)):
            raise dessins.DessinRefuse("taille ou position hors limites")

    @property
    def ancre_nulle(self) -> bool:
        return max(abs(v) for v in self.ancre) < 1e-6

    def props(self, x: float = 0.0, y: float = 0.0, angle: float = 0.0) -> dict:
        """Angle et décalage neutres d'un élément posé en (x, y) points dans le marqueur."""
        x, y = dessins.tourner(x - self.ancre[0], y - self.ancre[1], self.rotation)
        props = {"angle": round((self.rotation + angle) % 360, 6)}
        for nom, valeur in (("decalage_x", x + self.decalage[0]), ("decalage_y", y + self.decalage[1])):
            if abs(valeur) > 1e-3:  # au millième de point, un décalage ne se voit pas
                props[nom] = round(valeur, 6)
        return props


class LecteurMarqueurs:
    def __init__(self, lecteur: Any):
        self.lecteur = lecteur  # LecteurLyrx
        self.cat = lecteur.cat
        self.rapport = lecteur.rapport
        self.points = 0  # points de contour lus dans tout le fichier
        self._formes: Optional[list] = None
        self._deja: dict[str, list[CoucheSymbole]] = {}  # marqueurs convertis sans aucun message

    def lire(self, sl: dict, ou: str) -> list[CoucheSymbole]:
        """Couches neutres du marqueur, de la plus basse à la plus haute, avec le même placement et le même niveau."""
        couches = self._lire_une_fois(sl, ou)
        if sl.get("markerPlacement") and couches:
            placement = self.lecteur.lire_placement(sl["markerPlacement"], ou)
            for cs in couches:
                cs.placement = placement
        niveau = self.lecteur.niveau_de(sl)
        for cs in couches:
            cs.niveau = niveau
            cs.actif = cs.actif and bool(sl.get("enable", True))
        return couches

    def _lire_une_fois(self, sl: dict, ou: str) -> list[CoucheSymbole]:
        """Le même marqueur revient souvent d'une classe à l'autre : sa conversion est reprise, dessin compris."""
        cle = json.dumps({k: v for k, v in sl.items() if k not in ("name", "enable", "markerPlacement")})
        if cle not in self._deja:
            messages = self._messages()
            couches = self._lire(sl, ou, 0)
            if not couches and self._messages() == messages:
                self.rapport.info(ou, "Marqueur ArcGIS sans aucun dessin (ni forme, ni texte) : la couche n'est pas reprise.")
            if self._messages() != messages or '"primitiveName"' in cle:
                return couches
            self._deja[cle] = couches
        return [replace(cs, props=dict(cs.props)) for cs in self._deja[cle]]

    def _messages(self) -> int:
        return sum(e.nombre for e in self.rapport.entrees)  # répétitions comprises

    def _lire(self, sl: dict, ou: str, profondeur: int) -> list[CoucheSymbole]:
        sl = sens_direct(sl)
        if sl.get("size") == 0 and not isinstance(sl.get("size"), bool):  # rien n'est dessiné : même chose dans QGIS
            couches = self._lire({**sl, "size": 1}, ou, profondeur)
            for cs in couches:
                cs.props["taille"] = 0
            return couches
        if profondeur > MAX_PROFONDEUR:
            self.rapport.perte(ou, "Marqueurs placés les uns dans les autres trop profondément : le plus profond n'est pas converti.")
            return []
        try:
            lu = dessins.analyser_cim(sl, lambda c: self.lecteur.conv.couleur_lyrx_vers_pivot(c, ou))
            repere = _Repere(sl, lu)
            self.points += sum(len(c) for e in lu.elements for c in e.contours) + sum(
                len(c) for e in lu.elements for g in e.graphiques[1:] for c in g["contours"])  # aplats qui répètent la forme
            if self.points > MAX_POINTS_FICHIER:
                raise dessins.DessinRefuse("trop de points dans le fichier")
            forme = self._forme_exacte(sl, lu, repere)
            if forme is None:
                return self._decomposer(sl, lu, repere, ou, profondeur)
        except (ValueError, ArithmeticError, TypeError, AttributeError, IndexError, KeyError) as e:
            raison = str(e) if isinstance(e, dessins.DessinRefuse) else "géométrie de marqueur illisible"
            self.rapport.perte(ou, f"Marqueur vectoriel non repris ({raison}) : remplacé par un cercle de même taille.")
            return [self._cercle(sl)]
        graphique = {**sl["markerGraphics"][0], "geometry": forme["cim_geometrie"]}
        demi_l, demi_h = lu.largeur / 2, lu.hauteur / 2  # cadre réel : sans « respectFrame », celui du contenu
        cadre = {"xmin": lu.centre[0] - demi_l, "ymin": lu.centre[1] - demi_h, "xmax": lu.centre[0] + demi_l, "ymax": lu.centre[1] + demi_h}
        # Le placement est lu à part (voir lire), une seule fois pour toutes les couches du marqueur
        cs = self.lecteur.lire_couche_symbole({**sl, "markerGraphics": [graphique], "frame": cadre, "markerPlacement": None}, ou)
        rapport = lu.cote / lu.hauteur
        if cs is not None and rapport != 1:  # « size » est la hauteur du cadre ; la forme de QGIS remplit le carré
            cs.props["taille"] = round(cs.props["taille"] * rapport, 6)
            if cs.dynamiques.get("taille"):
                cs.dynamiques["taille"] = dynamiques.multiplier(cs.dynamiques["taille"], rapport)
        return [cs] if cs is not None else []

    # -- formes simples ------------------------------------------------------------
    def _forme_exacte(self, sl: dict, lu: dessins.MarqueurCim, repere: _Repere) -> Optional[dict]:
        """Forme du catalogue qui donne le même dessin, ou None. Le dessin écrit par lyrx2qlr reste un dessin."""
        if len(lu.elements) != 1 or not repere.ancre_nulle or sl.get("effects"):
            return None
        if sl.get("respectFrame") and sl.get("frame") == _CADRE_ECRIT:
            return None
        element = lu.elements[0]
        symbole = element.source.get("symbol") or {}
        couches = symbole.get("symbolLayers") or []
        types = [c.get("type") for c in couches]
        # Un trait n'a pas de fond : la couleur d'aplat d'une croix est lue avec la forme, sans être dessinée
        if (element.surface and element.restes) or symbole.get("effects") or types not in (
                [], ["CIMSolidFill"], ["CIMSolidStroke"], ["CIMSolidStroke", "CIMSolidFill"]):
            return None
        if any(c.get("effects") or not c.get("enable", True) for c in couches) or not self._decoupe_sans_effet(sl, lu):
            return None
        trace = [dessins.aplati(c, 8) for c in element.contours]
        for forme, surface, contours in self._catalogue():
            if surface == element.surface and dessins.proches(trace, contours, TOLERANCE_FORME):
                return forme
        return None

    def _catalogue(self) -> list:
        if self._formes is None:
            k = dessins.DEMI_COTE / 2  # les formes du catalogue sont dessinées dans un cadre de -2 à 2
            self._formes = []
            for f in self.cat.formes["formes"]:
                geometrie = f.get("cim_geometrie")
                if geometrie and f.get("signature") and f.get("lecture_seule") != "qgis":
                    contours = [dessins.aplati([dessins.appliquer((k, 0, 0, k, 0, 0), p) for p in c], 8) for c in dessins.contours_cim(geometrie)]
                    self._formes.append((f, dessins.est_surface(geometrie), contours))
        return self._formes

    # -- dessins et éléments portés par un point -----------------------------------------
    def _decomposer(self, sl: dict, lu: dessins.MarqueurCim, repere: _Repere, ou: str, profondeur: int) -> list[CoucheSymbole]:
        couches: list[CoucheSymbole] = []
        pile: list = []

        def poser_dessin() -> None:
            if not pile:
                return
            dessin, facteur = dessins.normaliser(list(pile))
            pile.clear()
            dessin = dessins.sans_epaisseurs_fixes_melees(dessin)
            if dessin:
                taille = round(lu.taille * lu.cote / lu.hauteur * facteur, 6)
                couches.append(CoucheSymbole("marqueur_vectoriel", {"dessin": dessin, "taille": taille, **repere.props()}))

        for element in lu.elements:
            symbole = element.source.get("symbol") or {}
            for e in symbole.get("effects") or []:
                self._perte_effet(e, ou)
            if element.contours:
                pile += element.graphiques
                if any(c.get("type") in ("CIMSolidFill", "CIMSolidStroke") and c.get("enable", True) and (
                        not isinstance(c.get("color"), dict) or not c["color"].get("values")) for c in symbole.get("symbolLayers") or []):
                    self.rapport.perte(ou, "Couleur illisible d'un élément du marqueur : non dessiné.")
                for c in symbole.get("symbolLayers") or []:
                    for e in c.get("effects") or [] if c.get("enable", True) else []:
                        self._perte_effet(e, ou)
                for c in element.restes:
                    self.rapport.perte(ou, f"Couche « {c.get('type')} » d'un élément du marqueur non convertie.")
            else:
                poser_dessin()  # ce qui précède est dessiné dessous
                couches += self._element_ponctuel(element.source, lu, repere, ou, profondeur)
        poser_dessin()
        for e in sl.get("effects") or []:
            self._perte_effet(e, ou)
        if not self._decoupe_sans_effet(sl, lu):
            self.rapport.perte(ou, "Découpe du marqueur (« clippingPath ») non convertie : ce qui dépasse est dessiné.")
        self._taille_calculee(sl, lu, repere, couches, ou)
        self.lecteur.signaler_non_utilisees(sl, _CLES_LUES, ou)
        return couches

    def _perte_effet(self, effet: dict, ou: str) -> None:
        self.rapport.perte(ou, f"Effet géométrique « {effet.get('type')} » d'un marqueur non converti.")

    def _taille_calculee(self, sl: dict, lu: dessins.MarqueurCim, repere: _Repere, couches: list, ou: str) -> None:
        """Taille reliée à une expression : toutes les couches du marqueur la suivent, chacune à son échelle."""
        dyn = self.lecteur.lire_dynamiques("marqueur_vectoriel", sl, ou).get("taille")
        if dyn is None:
            return
        for cs in couches:
            cs.dynamiques["taille"] = dynamiques.multiplier(dyn, cs.props["taille"] / lu.taille)
        if any(cs.props.get(k) for cs in couches for k in ("decalage_x", "decalage_y")) and not (
                repere.ancre_nulle and all(e.contours for e in lu.elements)):
            self.rapport.avertir(ou, "Taille du marqueur reliée à une expression : dans QGIS, la position de ses éléments "
                                     "reste celle de la taille fixe.")
        if not sl.get("scaleSymbolsProportionally") and any(
                g["trait"] and "fixe" not in g for cs in couches for g in cs.props.get("dessin") or []):
            self.rapport.avertir(ou, "Taille du marqueur reliée à une expression : dans QGIS, l'épaisseur de ses traits "
                                     "grandit avec lui.")

    def _element_ponctuel(self, graphique: dict, lu: dessins.MarqueurCim, repere: _Repere, ou: str, profondeur: int) -> list:
        """Point du marqueur qui porte un caractère, un autre marqueur vectoriel ou un texte."""
        geometrie, symbole = graphique.get("geometry") or {}, graphique.get("symbol") or {}
        if "x" not in geometrie or "y" not in geometrie:
            self.rapport.perte(ou, "Élément du marqueur sans géométrie lisible : non converti.")
            return []
        k = repere.echelle
        x = (float(geometrie["x"]) - lu.centre[0]) * k
        y = (float(geometrie["y"]) - lu.centre[1]) * k
        if symbole.get("type") == "CIMTextSymbol":
            portees = self._texte(graphique, symbole, ou)
        else:
            portees = []
            if symbole.get("angle"):
                self.rapport.perte(ou, "Angle propre au symbole d'un élément du marqueur non repris : à tourner à la main.")
            if symbole.get("scaleX") not in (None, 0, 1):
                self.rapport.perte(ou, "Étirement en largeur du symbole d'un élément du marqueur non repris.")
            if symbole.get("haloSymbol") and symbole.get("haloSize"):
                self.rapport.perte(ou, "Halo d'un élément du marqueur non converti.")
            for sl in reversed(symbole.get("symbolLayers") or []):
                if sl.get("type") == "CIMVectorMarker":
                    if sl.get("enable", True):
                        portees += self._lire(sl, ou, profondeur + 1)
                elif sl.get("type") == "CIMCharacterMarker":
                    portees.append(self.lecteur.lire_couche_symbole(sl, ou))
                else:
                    self.rapport.perte(ou, f"Couche « {sl.get('type')} » d'un élément du marqueur non convertie.")
        couches = [cs for cs in portees if cs is not None]
        for cs in couches:
            for nom in ("taille", "largeur_contour"):
                if cs.props.get(nom):
                    cs.props[nom] = round(cs.props[nom] * k, 6)
            if cs.dynamiques.get("taille"):
                cs.dynamiques["taille"] = dynamiques.multiplier(cs.dynamiques["taille"], k)
            dx, dy = cs.props.pop("decalage_x", 0) * k, cs.props.pop("decalage_y", 0) * k
            cs.props.update(repere.props(x + dx, y + dy, cs.props.get("angle") or 0))
        return couches

    def _texte(self, graphique: dict, symbole: dict, ou: str) -> list[CoucheSymbole]:
        texte = str(graphique.get("textString") or "").strip()
        if not texte:
            return []
        if len(texte) > 1:
            self.rapport.perte(ou, f"Texte « {texte[:20]} » dans un marqueur : non converti (QGIS n'y accepte qu'un caractère).",
                               "Dans QGIS, le remettre avec une étiquette.")
            return []
        if (symbole.get("horizontalAlignment"), symbole.get("verticalAlignment")) != ("Center", "Center"):
            self.rapport.avertir(ou, "Caractère non centré dans un marqueur : centré dans QGIS, position à vérifier.")
        if symbole.get("offsetX") or symbole.get("offsetY"):
            self.rapport.perte(ou, "Décalage d'un texte dans un marqueur non repris : position à vérifier.")
        if symbole.get("haloSymbol") and symbole.get("haloSize"):
            self.rapport.perte(ou, "Halo d'un élément du marqueur non converti.")
        caractere = {"type": "CIMCharacterMarker", "enable": True, "characterIndex": ord(texte), "size": symbole.get("height") or 10,
                     "fontFamilyName": symbole.get("fontFamilyName"), "fontStyleName": symbole.get("fontStyleName"),
                     "rotation": symbole.get("angle") or 0, "symbol": symbole.get("symbol") or {}}
        cs = self.lecteur.lire_couche_symbole(caractere, ou)
        return [cs] if cs is not None else []

    # -- divers --------------------------------------------------------------------------
    @staticmethod
    def _decoupe_sans_effet(sl: dict, lu: dessins.MarqueurCim) -> bool:
        """Vrai si « clippingPath » ne coupe rien : un rectangle droit qui contient tout le dessin."""
        decoupe = sl.get("clippingPath")
        if not decoupe:
            return True
        contours = dessins.contours_cim(decoupe.get("path") or {})
        if not contours:
            return True
        if len(contours) != 1 or decoupe.get("clippingType", "Intersect") != "Intersect" or \
                any(len(p) == 6 for p in contours[0]) or any(p[0] != q[0] and p[1] != q[1] for p, q in zip(contours[0], contours[0][1:])):
            return False
        k = 2 * dessins.DEMI_COTE / lu.cote
        xs = [(p[0] - lu.centre[0]) * k for p in contours[0]]
        ys = [(p[1] - lu.centre[1]) * k for p in contours[0]]
        for g in (g for e in lu.elements for g in e.graphiques):
            for p in (p for c in g["contours"] for p in dessins.aplati(c)):
                if not (min(xs) - TOLERANCE_FORME <= p[0] <= max(xs) + TOLERANCE_FORME and
                        min(ys) - TOLERANCE_FORME <= p[1] <= max(ys) + TOLERANCE_FORME):
                    return False
        return True

    def _cercle(self, sl: dict) -> CoucheSymbole:
        """Remplaçant visible d'un marqueur illisible : cercle de même taille, de la première couleur d'aplat lisible."""
        couleur = None
        graphiques = sl.get("markerGraphics")
        for g in graphiques if isinstance(graphiques, list) else []:
            symbole = g.get("symbol") if isinstance(g, dict) else None
            for c in (symbole.get("symbolLayers") if isinstance(symbole, dict) else None) or []:
                if couleur is None and isinstance(c, dict) and c.get("type") == "CIMSolidFill":
                    try:
                        couleur = self.lecteur.conv.couleur_lyrx_vers_pivot(c.get("color"), "")
                    except (ValueError, TypeError, IndexError):
                        continue
        props = {"forme": "circle", "couleur": couleur or [128, 128, 128, 255], "couleur_contour": [0, 0, 0, 255], "largeur_contour": 0.5}
        for nom, cle, defaut in (("taille", "size", 6.0), ("decalage_x", "offsetX", 0.0), ("decalage_y", "offsetY", 0.0)):
            valeur = sl.get(cle)
            valeur = float(valeur) if isinstance(valeur, (int, float)) and abs(valeur) < MAX_TAILLE else defaut
            if valeur:
                props[nom] = valeur
        return CoucheSymbole("marqueur_simple", props)
