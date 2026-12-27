"""Lecture d'un fichier .lyrx (ArcGIS Pro, JSON « CIM ») vers le modèle neutre."""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from . import adresses, chaleur, chemins, dynamiques, groupes, raster, services, sources, variables_lyrx
from .catalogue import Catalogue
from .marqueurs_lyrx import LecteurMarqueurs, ancre_en_decalage, sens_direct
from .modele import (Classe, ClasseEtiquette, Couche, CoucheSymbole, Document, Placement, Rendu,
                     Source, Symbole, regler_niveaux, vide_en_aucun, plages_sans_recouvrement)
from .proprietes import Convertisseur, est_trivial, lire_lyrx
from .rapport import Rapport


def _symbole_de(ref: Optional[dict]) -> Optional[dict]:
    sym = (ref or {}).get("symbol") if (ref or {}).get("type") == "CIMSymbolReference" else ref
    return sym if isinstance(sym, dict) else None


_SYMBOLES_DE_GEOMETRIE = ("CIMPointSymbol", "CIMLineSymbol", "CIMPolygonSymbol")


def _sans_couche(ref: Optional[dict]) -> bool:
    """Symbole ArcGIS présent mais sans aucune couche de symbole : il ne dessine rien. ArcGIS Pro
    n'écrit pas la liste « symbolLayers » quand elle est vide."""
    sym = _symbole_de(ref)
    return sym is not None and sym.get("type") in _SYMBOLES_DE_GEOMETRIE and not sym.get("symbolLayers")


_GEOM_MAPLEX = {"Polygon": "surface", "Line": "ligne", "Point": "point"}


def charger_json(donnees: bytes | str) -> Any:
    if isinstance(donnees, bytes):
        donnees = donnees.decode("utf-8-sig")
    # ArcGIS écrit parfois NaN ou Infinity pour une valeur non définie : on les lit comme absentes.
    return json.loads(donnees.lstrip("﻿"), parse_constant=lambda _: None)


class LecteurLyrx:
    def __init__(self, catalogue: Catalogue, rapport: Rapport):
        self.cat = catalogue
        self.rapport = rapport
        self.conv = Convertisseur(catalogue, rapport)
        self._types_effets = self._effets_connus()
        self._niveaux: Optional[dict[str, int]] = None  # dessin par niveaux de la couche en cours
        self._rotations: Optional[variables_lyrx.Rotations] = None  # rotations reliées, pendant la lecture d'un rendu
        self._remplacements: dict = {}  # « primitiveOverrides » du symbole en cours : (primitive, propriété) → objet
        self._marqueurs = LecteurMarqueurs(self)

    def _effets_connus(self) -> set[str]:
        types = set()
        for c in self.cat.couches:
            for p in c.get("proprietes", []):
                for m in re.finditer(r"effects\[type=([A-Za-z]+)\]", p.get("lyrx") or ""):
                    types.add(m.group(1))
        return types

    # -- document ------------------------------------------------------------
    def lire(self, donnees: bytes | str) -> Document:
        d = charger_json(donnees)
        doc = Document(format_source="lyrx", version_source=str(d.get("version", "")))
        if not any(doc.version_source.startswith(v) for v in self.cat.formats["lyrx"]["lecture_versions"]):
            self.rapport.avertir("fichier", f"Version de .lyrx « {doc.version_source} » non testée : conversion tentée quand même.",
                                 "Ajouter la version dans catalogues/formats.json après l'avoir testée.")
        if d.get("type") == "CIMLayerDocument":
            definitions = d.get("layerDefinitions") or []
        elif d.get("type") is None and isinstance(d.get("layerDefinitions"), list):
            # Fichier écrit par un autre outil, sans le type du document : on le lit quand même.
            self.rapport.avertir("fichier", "Type du document absent (« CIMLayerDocument » attendu) : lu comme un fichier de couche.")
            definitions = d["layerDefinitions"]
        elif str(d.get("type", "")).startswith("CIM") and "Layer" in str(d.get("type")):
            definitions = [d]
        else:
            raise ValueError("Ce fichier n'est pas un fichier de couche ArcGIS Pro (.lyrx) : type « %s »." % d.get("type"))
        for definition, chemin, parents in groupes.ordre_lyrx(d, definitions, self.rapport):
            t = definition.get("type")
            ou = f"Couche « {definition.get('name', '?')} »"
            try:  # un raster ou un service mal formé ne doit pas faire perdre les autres couches
                if t == "CIMFeatureLayer":
                    couche = None
                elif t == "CIMRasterLayer":
                    couche = raster.lire_lyrx(self.conv, definition, ou)
                else:
                    couche = services.lire_lyrx(self.conv, definition, ou)
            except (ArithmeticError, AttributeError, KeyError, IndexError, TypeError, ValueError) as e:
                self.rapport.perte(ou, f"Couche illisible ({type(e).__name__}) : non convertie.")
                continue
            if t == "CIMFeatureLayer":
                couche = self.lire_couche(definition)
            if couche is None:
                self.rapport.perte(ou, f"Type de couche « {t} » non pris en charge (couches vectorielles, rasters, WMS et tuiles le sont).")
                continue
            couche.groupes = chemin
            groupes.heriter(couche, parents, self.rapport, ou)
            doc.couches.append(couche)
        groupes.numeroter(doc)
        if not doc.couches:
            self.rapport.perte("fichier", "Aucune couche convertible trouvée dans le fichier.")
        return doc

    # -- couche ---------------------------------------------------------------
    def lire_couche(self, c: dict) -> Couche:
        ou = f"Couche « {c.get('name', '?')} »"
        couche = Couche(nom=c.get("name") or "couche")
        couche.visible = c.get("visibility", True)
        couche.opacite = round(1 - float(c.get("transparency") or 0) / 100, 4)
        couche.echelle_min = float(c["minScale"]) if c.get("minScale") else None
        couche.echelle_max = float(c["maxScale"]) if c.get("maxScale") else None
        table = c.get("featureTable") or {}
        couche.source, condition = self.lire_source(table.get("dataConnection") or {}, ou)
        definition = table.get("definitionExpression")
        if adresses.requete_secrete(self.cat, definition):
            self.rapport.perte(ou + " > source", "Filtre ou requête SQL qui contient un mot de passe ou un jeton de connexion : "
                                                 "jamais recopié, source à reconnecter.")
            couche.source, condition, definition = Source(jeu=couche.source.jeu, a_reconnecter=True), None, None
        if condition:  # WHERE d'une couche de requête : un filtre de plus
            definition = f"({condition}) AND ({definition})" if definition else condition
        if definition:
            couche.filtre = self.conv.expr.vers_qgis(definition, "SQL", ou + " > requête de définition")
        couche.champ_affichage = table.get("displayField")
        for fd in table.get("fieldDescriptions") or []:
            if fd.get("alias") and fd.get("fieldName") and fd["alias"] != fd["fieldName"]:
                couche.alias[fd["fieldName"]] = fd["alias"]
        a_signaler = dict(self.cat.rendus.get("signaler_lyrx", {}).get("couche", {}))
        if c.get("displayFilters") and not c.get("enableDisplayFilters"):  # sans effet (vérifié par le dessin)
            a_signaler.pop("displayFilters", None)
            self.rapport.info(ou, "Filtres d'affichage coupés dans ArcGIS Pro : sans effet, non repris.")
        self._signaler(c, a_signaler, ou)
        if c.get("renderer"):
            self._niveaux = self._niveaux_dessin(c.get("symbolLayerDrawing"))
            self._rotations = rotations = variables_lyrx.Rotations(self)
            try:
                couche.rendu = vide_en_aucun(self.lire_rendu(c["renderer"], ou + " > rendu"))
            finally:
                niveaux, self._niveaux, self._rotations = self._niveaux, None, None
            if couche.rendu is not None:
                couche.rendu.niveaux = niveaux is not None and couche.rendu.type != "aucun"
                regler_niveaux(couche.rendu)
            self._variables_visuelles(c["renderer"], couche.rendu, ou + " > rendu")
            rotations.poser(couche.rendu, ou + " > rendu")
        else:
            self.rapport.perte(ou, "Pas de rendu (symbologie) dans la couche.")
        couche.geometrie = self._geometrie(couche, c)
        couche.etiquettes_actives = bool(c.get("labelVisibility", False))
        for i, lc in enumerate(c.get("labelClasses") or []):
            couche.etiquettes.append(self.lire_etiquette(lc, couche.geometrie, f"{ou} > étiquettes « {lc.get('name', i + 1)} »"))
        return couche

    def _variables_visuelles(self, r: dict, rendu: Optional[Rendu], ou: str) -> None:
        """Variables visuelles ArcGIS : la rotation selon un champ est reprise, les autres annoncées."""
        cat = self.cat.rendus.get("variables_visuelles_lyrx", {})
        for v in r.get("visualVariables") or []:
            t = v.get("type")
            if t == cat.get("taille") and rendu is not None and rendu.type != "aucun":
                try:
                    variables_lyrx.appliquer_taille(self, v, rendu, r, ou)
                except (dynamiques.NonConvertible, TypeError, ValueError) as e:
                    raison = str(e) if isinstance(e, dynamiques.NonConvertible) else "réglages illisibles"
                    self.rapport.perte(ou, f"Variable visuelle « Taille selon un champ » non convertie ({raison}).",
                                       "Voir docs/limites.md ; à ajouter dans une prochaine version.")
                continue
            if t != cat.get("rotation"):
                libelle = cat.get("non_converties", {}).get(t, t)
                self.rapport.perte(ou, f"Variable visuelle « {libelle} » non convertie.",
                                   "Voir docs/limites.md ; à ajouter dans une prochaine version.")
                continue
            for axe in ("X", "Y"):
                if (v.get(f"visualVariableInfo{axe}") or {}).get("visualVariableInfoType", "None") != "None":
                    self.rapport.perte(ou, f"Rotation 3D selon un champ (axe {axe}) non convertie.")
            z = v.get("visualVariableInfoZ") or {}
            sorte = z.get("visualVariableInfoType", "None")
            if sorte == "None":
                continue
            vei = z.get("valueExpressionInfo") or {}
            if sorte != "Expression" or not (vei.get("expression") or z.get("expression")):
                self.rapport.perte(ou, f"Rotation « {sorte} » non convertie : seule la rotation selon un champ ou une expression l'est.")
                continue
            if rendu is None or rendu.type == "aucun":
                continue
            if vei.get("expression"):
                expression = self.conv.expr.vers_qgis(vei["expression"], "Arcade", ou + " > rotation")
            else:
                expression = self.conv.expr.vers_qgis(z["expression"], "VBScript", ou + " > rotation")
            # Un angle est un nombre : le « + » d'ArcGIS est une addition, pas un collage de textes.
            expression = re.sub(r"\s*\|\|\s*", " + ", expression or "") or None
            rendu.rotation_expression = expression
            rendu.rotation_type = cat.get("types_rotation", {}).get(v.get("rotationTypeZ") or "Geographic", "geographique")

    @staticmethod
    def _niveaux_dessin(sld: Optional[dict]) -> Optional[dict[str, int]]:
        """Dessin par niveaux d'ArcGIS : nom de couche de symbole → niveau (0 = dessiné en premier).
        La liste d'ArcGIS commence par le niveau dessiné au-dessus. None si le dessin par niveaux est coupé."""
        if not sld or not sld.get("useSymbolLayerDrawing"):
            return None
        noms = [i.get("symbolLayerName") for i in sld.get("symbolLayers") or [] if i.get("symbolLayerName")]
        motifs = [re.fullmatch(r"Level_(\d+)_classe_\d+", n) for n in noms]
        if noms and all(motifs):  # écrit par lyrx2qlr : un nom par niveau et par classe (voir ecriture_lyrx)
            return {nom: int(m.group(1)) for nom, m in zip(noms, motifs)}
        return {nom: len(noms) - 1 - i for i, nom in enumerate(noms)}

    def _signaler(self, objet: dict, liste: dict, ou: str) -> None:
        for chemin, libelle in liste.items():
            if chemin.startswith("_"):
                continue
            if not est_trivial(chemins.lire(objet, chemin)):
                self.rapport.perte(ou, f"{libelle} : non converti.", "Voir docs/limites.md ; à ajouter dans une prochaine version.")

    def _geometrie(self, couche: Couche, c: dict) -> str:
        r = couche.rendu
        if r and r.type == "aucun":  # « Aucun symbole » : la géométrie est celle du symbole vide
            sym = _symbole_de((c.get("renderer") or {}).get("symbol")) or {}
            genre = self.cat.genre_par_lyrx(sym.get("type"))
            if genre:
                return genre
        if r and r.type == "chaleur":
            return "point"
        if r:
            for s in [r.symbole_defaut] + [k.symbole for k in r.classes]:
                if s is not None:
                    return s.genre
        for lc in c.get("labelClasses") or []:
            g = _GEOM_MAPLEX.get(chemins.lire(lc, "maplexLabelPlacementProperties.featureType"))
            if g:
                return g
        return "inconnu"

    def lire_source(self, dc: dict, ou: str) -> tuple[Source, Optional[str]]:
        return sources.lire_lyrx(self.cat, self.rapport, dc, ou)

    # -- rendu -----------------------------------------------------------------
    def lire_rendu(self, r: dict, ou: str) -> Optional[Rendu]:
        t = r.get("type")
        pivot = self.cat.rendu_par("lyrx", t)
        if t == "CIMProportionalRenderer" and self._proportionnel_simple(r, ou):  # la variable de taille donne tout (vérifié par le dessin)
            r, pivot = {"symbol": r["minSymbol"], "label": r.get("heading")}, "unique"
        self._signaler(r, self.cat.rendus.get("signaler_lyrx", {}).get("rendu", {}), ou)
        if pivot is None:
            nom = self.cat.rendus["non_pris_en_charge"]["lyrx"].get(t, t)
            self.rapport.perte(ou, f"Méthode de rendu « {nom} » non prise en charge.",
                               "Seul le symbole par défaut est repris s'il existe.")
            if r.get("defaultSymbol"):
                return Rendu(type="unique", classes=[Classe(self.lire_symbole(r["defaultSymbol"], ou), r.get("defaultLabel", ""))])
            return None
        if pivot == "unique" and _sans_couche(r.get("symbol")):
            return Rendu(type="aucun")  # symbole vide : rien n'est dessiné (« Aucun symbole » de QGIS)
        if pivot == "chaleur":
            return Rendu(type=pivot, chaleur=chaleur.lire_lyrx(self.conv, r, ou))
        rendu = Rendu(type=pivot)
        if pivot == "unique":
            rendu.classes.append(Classe(self.lire_symbole(r.get("symbol"), ou + " > symbole"), r.get("label") or ""))
            s = rendu.classes[0].symbole
            if s is not None:  # ArcGIS Pro ne tient pas compte des échelles d'un symbole unique (vérifié par le dessin)
                s.echelle_min = s.echelle_max = None
        elif pivot == "categories":
            rendu.champs = list(r.get("fields") or [])
            if r.get("valueExpressionInfo"):
                vei = r["valueExpressionInfo"]
                rendu.expression = self.conv.expr.vers_qgis(vei.get("expression", ""), "Arcade", ou)
            for g in r.get("groups") or []:
                for k in g.get("classes") or []:
                    valeurs = []
                    for uv in k.get("values") or []:
                        # Une valeur numérique (rare, ArcGIS écrit du texte) est lue en texte, comme dans QGIS.
                        # Un texte vide reste un texte vide (« <Null> » est la valeur nulle d'ArcGIS).
                        valeurs.append([self.conv.liste_vers_pivot("valeurs_speciales", "lyrx", _texte(v), ou, _texte(v))
                                        for v in uv.get("fieldValues") or []])
                    symbole, variantes = self._symboles_de_classe(k, f"{ou} > classe « {k.get('label', '')} »")
                    rendu.classes.append(Classe(
                        symbole=symbole,
                        etiquette=k.get("label") or "", valeurs=valeurs, visible=k.get("visible", True), variantes=variantes))
            if r.get("useDefaultSymbol") and r.get("defaultSymbol"):
                rendu.symbole_defaut = self.lire_symbole(r["defaultSymbol"], ou + " > autres valeurs")
                rendu.etiquette_defaut = (r.get("defaultLabel") or "") if rendu.symbole_defaut else ""
        elif pivot == "classes":
            rendu.champs = [r["field"]] if r.get("field") else []
            if r.get("valueExpressionInfo"):
                rendu.expression = self.conv.expr.vers_qgis(r["valueExpressionInfo"].get("expression", ""), "Arcade", ou)
            if r.get("normalizationType") not in (None, "Nothing"):
                self.rapport.perte(ou, f"Normalisation « {r.get('normalizationType')} » non convertie : les bornes portent sur la valeur brute.")
            rendu.methode = self.conv.liste_vers_pivot("methodes_classification", "lyrx", r.get("classificationMethod"), ou, "manuelle")
            bas = r.get("minimumBreak")
            for i, b in enumerate(r.get("breaks") or []):
                # ArcGIS n'écrit pas les nombres nuls : une borne supérieure absente vaut 0.
                haut = _infini(float(b.get("upperBound") or 0))
                bas = None if bas is None else _infini(float(bas))
                if bas is None:
                    bas = 0.0 if haut >= 0 else haut - abs(haut)
                    self.rapport.avertir(ou, f"Borne inférieure de la première classe absente du .lyrx : fixée à {bas:g}.",
                                         "Vérifier la première classe dans QGIS.")
                symbole, variantes = self._symboles_de_classe(b, f"{ou} > classe « {b.get('label', '')} »")
                rendu.classes.append(Classe(
                    symbole=symbole,
                    etiquette=b.get("label") or "", min=float(bas), max=haut, variantes=variantes))
                bas = haut
            if r.get("useDefaultSymbol") and r.get("defaultSymbol"):
                rendu.symbole_defaut = self.lire_symbole(r["defaultSymbol"], ou + " > autres valeurs")
                rendu.etiquette_defaut = (r.get("defaultLabel") or "") if rendu.symbole_defaut else ""
        return rendu

    def _proportionnel_simple(self, r: dict, ou: str) -> bool:
        """Symboles proportionnels dont la taille vient d'une seule variable visuelle, sans fond, exclusion ni unité de carte."""
        variables = [v for v in r.get("visualVariables") or [] if v.get("type") == "CIMSizeVisualVariable"]
        fond = r.get("backgroundSymbol")
        if (len(variables) != 1 or not r.get("minSymbol") or r.get("unitSymbolization") or r.get("useExclusionSymbol")
                or fond and not _sans_couche(fond)):
            return False
        try:
            variables_lyrx.variable_de_taille(self, variables[0], ou)
        except (dynamiques.NonConvertible, TypeError, ValueError):
            return False
        return True

    def _symboles_de_classe(self, classe: dict, ou: str) -> tuple[Optional[Symbole], list[Symbole]]:
        """Symbole d'une classe, et ses autres symboles à d'autres échelles (« alternateSymbols »)."""
        principal = self.lire_symbole(classe.get("symbol"), ou)
        autres = [self.lire_symbole(s, ou) for s in classe.get("alternateSymbols") or [] if isinstance(s, dict)]
        lus = plages_sans_recouvrement([s for s in [principal] + autres if s is not None])
        return (lus[0], lus[1:]) if lus else (None, [])

    # -- symboles ------------------------------------------------------------------
    def lire_symbole(self, ref: Optional[dict], ou: str) -> Optional[Symbole]:
        if not ref or ref.get("type") != "CIMSymbolReference":
            return self._lire_symbole(ref, ou)
        avant = self._remplacements
        self._remplacements = {(o.get("primitiveName"), o.get("propertyName")): o
                               for o in ref.get("primitiveOverrides") or [] if isinstance(o, dict)}
        try:
            symbole = self._lire_symbole(ref, ou)
            if symbole is not None:
                symbole.echelle_min, symbole.echelle_max = ref.get("minScale") or None, ref.get("maxScale") or None
            for (_, propriete), o in self._remplacements.items():
                expression = (o.get("valueExpressionInfo") or {}).get("expression") or o.get("expression") or ""
                self.rapport.perte(ou, f"Propriété « {propriete} » du symbole reliée à une expression dans ArcGIS Pro "
                                       f"({' '.join(expression.split())[:80]}) : non convertie, la valeur fixe est gardée.",
                                   "À refaire dans QGIS par une propriété définie par les données.")
            return symbole
        finally:
            self._remplacements = avant

    def _lire_symbole(self, ref: Optional[dict], ou: str) -> Optional[Symbole]:
        if not ref:
            return None
        sym = ref.get("symbol") if ref.get("type") == "CIMSymbolReference" else ref
        if not sym:
            return None
        genre = self.cat.genre_par_lyrx(sym.get("type"))
        if genre is None:
            self.rapport.perte(ou, f"Type de symbole « {sym.get('type')} » non pris en charge.",
                               "Ajouter le genre dans catalogues/symboles.json (« genres »).")
            return None
        symbole = Symbole(genre=genre)
        for i, sl in enumerate(reversed(sym.get("symbolLayers") or [])):
            ou_c = f"{ou} > couche {i + 1}"
            suivre = self._rotations is not None and genre == "point" and str(sl.get("type", "")).endswith("Marker")
            angle: Optional[str] = None
            if suivre:
                sl, angle, fixe = self._rotations.prendre(sl, ou_c)
            if sl.get("type") == "CIMVectorMarker":  # peut donner plusieurs couches QGIS
                lues = self._marqueurs.lire(sl, ou_c)
            else:
                cs = self.lire_couche_symbole(sl, ou_c)
                lues = [cs] if cs is not None else []
            symbole.couches += lues
            if suivre and lues:
                self._rotations.relevees.append((angle, lues, fixe))
        if sym.get("haloSymbol") and sym.get("haloSize"):
            self.rapport.perte(ou, "Halo du symbole non converti.")
        for e in sym.get("effects") or []:
            self.rapport.perte(ou, f"Effet géométrique « {e.get('type')} » sur le symbole entier non converti.")
        return symbole

    def lire_couche_symbole(self, sl: dict, ou: str) -> Optional[CoucheSymbole]:
        sl, ancrage_repris = ancre_en_decalage(sens_direct(sl))
        if not ancrage_repris:
            self.rapport.avertir(ou, "Point d'ancrage donné en part de la taille du marqueur : non repris, position à vérifier.")
        if sl.get("type") == "CIMCharacterMarker" and sl.get("scaleX") not in (None, 0, 1):
            self.rapport.perte(ou, "Étirement en largeur d'un caractère non repris : QGIS dessine le caractère à ses proportions.")
        entree = self.cat.couche_par_lyrx(sl)
        if entree is None:
            self.rapport.perte(ou, f"Couche de symbole « {sl.get('type')} » non convertie.",
                               "Ajouter la correspondance dans catalogues/symboles.json.")
            return None
        if entree.get("pivot") is None:
            return None
        message = entree.get("avertissement_lyrx") or entree.get("avertissement")
        if message:
            self.rapport.avertir(ou, message)
        props, utilisees = lire_lyrx(self.conv, entree.get("proprietes", []), sl, ou)
        cs = CoucheSymbole(type=entree["pivot"], props=props, actif=bool(sl.get("enable", True)))
        cs.niveau = self.niveau_de(sl)
        if entree.get("sous_symbole"):
            chemin = entree["sous_symbole"]["lyrx"]
            utilisees.add(chemin)
            cs.sous_symbole = self.lire_symbole(chemins.lire(sl, chemin), ou + " > sous-symbole")
        if sl.get("markerPlacement"):
            cs.placement = self.lire_placement(sl["markerPlacement"], ou)
        cs.dynamiques = self.lire_dynamiques(cs.type, sl, ou)
        for e in sl.get("effects") or []:
            if e.get("type") not in self._types_effets:
                self.rapport.perte(ou, f"Effet géométrique « {e.get('type')} » non converti.",
                                   "Ajouter l'effet dans catalogues/symboles.json (propriété avec un chemin effects[type=…]).")
        self.signaler_non_utilisees(sl, utilisees | {"effects", "markerPlacement"}, ou)
        return cs

    def niveau_de(self, sl: dict) -> Optional[int]:
        """Niveau de dessin d'une couche de symbole, ou None si la couche n'est pas dessinée par niveaux."""
        return self._niveaux.get(sl.get("name"), 0) if self._niveaux is not None else None

    def lire_dynamiques(self, pivot: str, sl: dict, ou: str) -> dict:
        """Propriétés du symbole reliées à une expression Arcade → propriétés calculées pour chaque entité."""
        lues: dict = {}
        if not self._remplacements:
            return lues
        entree = self.cat.couche_pour_ecriture(pivot, "lyrx") or {}
        definitions = {p["nom"]: p for p in entree.get("proprietes", [])}
        for nom, c in dynamiques.correspondances(self.cat, pivot).items():
            o = None
            for porteur in [c] + c.get("lyrx_aussi", []):
                cible = chemins.lire(sl, porteur["lyrx_objet"]) if porteur.get("lyrx_objet") else sl
                primitive = cible.get("primitiveName") if isinstance(cible, dict) else None
                trouve = self._remplacements.pop((primitive, porteur["lyrx"]), None) if primitive else None
                o = o or trouve
            if o is None:
                continue
            texte = (o.get("valueExpressionInfo") or {}).get("expression") or o.get("expression") or ""
            try:
                lues[nom] = dynamiques.depuis_arcade(self.conv, texte, definitions.get(nom, {}).get("type", ""), ou)
            except dynamiques.NonConvertible as e:
                self.rapport.perte(ou, f"Propriété « {c['lyrx']} » du symbole reliée à une expression dans ArcGIS Pro : "
                                       f"non convertie ({e}), la valeur fixe est gardée.",
                                   "À refaire dans QGIS par une propriété définie par les données.")
                continue
            self.rapport.info(ou, f"Propriété « {c['lyrx']} » du symbole reliée à une expression dans ArcGIS Pro : "
                                  "convertie en propriété définie par les données.")
        return lues

    def lire_placement(self, mp: dict, ou: str) -> Optional[Placement]:
        entree = self.cat.placement_par_lyrx(mp)
        if entree is None:
            self.rapport.perte(ou, f"Placement de marqueur « {mp.get('type')} » non converti : marqueur placé simplement.",
                               "Ajouter le placement dans catalogues/placements.json.")
            return None
        if entree.get("avertissement"):
            self.rapport.avertir(ou, entree["avertissement"])
        props, utilisees = lire_lyrx(self.conv, entree.get("proprietes", []), mp, ou)
        fins = entree.get("lyrx_fins")
        if fins:
            # Une énumération absente vaut sa première valeur (ArcGIS n'écrit pas les valeurs par défaut).
            valeur = mp.get(fins["cle"]) or next(iter(fins["facteurs"]))
            utilisees |= {fins["cle"], "controlPointPlacement"}
            facteur = fins["facteurs"].get(valeur)
            if facteur is None:
                self.rapport.avertir(ou + " > placement", fins["avertissement"].format(valeur=valeur))
            elif facteur and props.get(fins["base"]) and not props.get(fins["propriete"]):
                props[fins["propriete"]] = props[fins["base"]] * facteur
        self.signaler_non_utilisees(mp, utilisees, ou + " > placement")
        return Placement(type=entree["pivot"], props=props)

    def signaler_non_utilisees(self, objet: dict, utilisees: set[str], ou: str) -> None:
        for cle, valeur in objet.items():
            if cle in utilisees or self.cat.ignore("lyrx", cle) or est_trivial(valeur):
                continue
            apercu = json.dumps(valeur, ensure_ascii=False)
            apercu = apercu if len(apercu) <= 40 else apercu[:37] + "…"
            self.rapport.info(ou, f"Propriété « {cle} » de {objet.get('type')} sans correspondance ({apercu}).",
                              "Si elle compte pour le rendu, l'ajouter dans le catalogue, ou l'ignorer dans catalogues/ignorer.json.")

    # -- étiquettes -----------------------------------------------------------------
    def lire_etiquette(self, lc: dict, geometrie: str, ou: str) -> ClasseEtiquette:
        props, _ = lire_lyrx(self.conv, self.cat.etiquettes["proprietes"], lc, ou, geometrie)
        filtre = None
        if lc.get("whereClause"):
            filtre = self.conv.expr.vers_qgis(lc["whereClause"], "SQL", ou + " > filtre")
        ts = chemins.lire(lc, "textSymbol.symbol") or {}
        if ts.get("haloSymbol") and len((ts["haloSymbol"].get("symbolLayers") or [])) > 1:
            self.rapport.info(ou, "Halo à plusieurs couches : seule la couleur d'aplat est reprise.")
        appel = ts.get("callout") or {}
        if appel and appel.get("type") not in ("CIMBalloonCallout", "CIMBackgroundCallout"):
            self.rapport.info(ou, f"Appel d'étiquette « {appel.get('type')} » non converti.")
        elif appel.get("leaderLineSymbol") and (appel.get("leaderLineSymbol").get("symbolLayers") or []):
            self.rapport.info(ou, "Ligne de rappel des étiquettes non convertie : seul le cadre est repris.")
        if ts.get("shadowColor") and ts.get("shadowOffsetX"):
            self.rapport.info(ou, "Ombre portée des étiquettes non convertie.")
        return ClasseEtiquette(nom=lc.get("name") or "", filtre=filtre, props=props)


def _texte(v):
    """Valeur de classe : un nombre devient du texte (les vrais/faux et l'absence restent tels quels)."""
    return str(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v


def _infini(x: float) -> float:
    """Le plus grand nombre possible (écrit pour une classe ouverte de QGIS) redevient l'infini."""
    return x if abs(x) < 1e308 else (float("inf") if x > 0 else float("-inf"))
