"""Écriture d'un fichier .qlr (QGIS, XML « Layer Definition ») depuis le modèle neutre."""
from __future__ import annotations

import copy
import hashlib
import re
# Contrôle de sécurité (B405) : écrit du XML ; seule lecture : notre gabarit (plus bas)
import xml.etree.ElementTree as ET  # nosec B405
from typing import Optional

from . import chaleur, dessins, dynamiques, groupes, raster, regles_xml, services, sources
from .catalogue import DOSSIER_MODELES, Catalogue
from .modele import Classe, ClasseEtiquette, Couche, CoucheSymbole, Document, Rendu, Symbole, rotation_vers_qgis
from .proprietes import Convertisseur, ProprietesXml, ecrire_qgis, largeur_image
from .rapport import Rapport

_GEOM_QGIS = {"point": "Point", "ligne": "Line", "surface": "Polygon"}
_GEOM_ETIQUETTES = {"point": "PointGeometry", "ligne": "LineGeometry", "surface": "PolygonGeometry"}


def identifiant(nom: str, graine: str = "") -> str:
    """Identifiant stable (le même nom donne toujours le même identifiant)."""
    propre = re.sub(r"[^A-Za-z0-9_]", "_", nom)[:40] or "couche"
    return f"{propre}_{hashlib.md5((graine + nom).encode('utf-8'), usedforsecurity=False).hexdigest()[:8]}"


def _couche_symbole(classe: str, actif: bool, niveau: Optional[int] = None) -> ET.Element:
    """Élément <layer> d'une couche de symbole QGIS. « pass » est l'ordre de dessin (niveaux de
    symboles), pas un mot de passe : posé par set() pour ne pas tromper les contrôles."""
    couche = ET.Element("layer", {"class": classe, "enabled": "1" if actif else "0"})
    couche.set("pass", str(niveau or 0))
    couche.set("locked", "0")
    return couche


def _uuid(*morceaux: str) -> str:
    h = hashlib.md5("|".join(morceaux).encode("utf-8"), usedforsecurity=False).hexdigest()
    return "{%s-%s-%s-%s-%s}" % (h[:8], h[8:12], h[12:16], h[16:20], h[20:32])


def _option_map(parent: ET.Element, props: dict) -> ET.Element:
    carte = ET.SubElement(parent, "Option", type="Map")
    for cle in sorted(props):
        ET.SubElement(carte, "Option", name=cle, value=str(props[cle]), type="QString")
    return carte


class EcrivainQlr:
    def __init__(self, catalogue: Catalogue, rapport: Rapport):
        self.cat = catalogue
        self.rapport = rapport
        self.conv = Convertisseur(catalogue, rapport)
        self._rotation: Optional[str] = None  # angle QGIS de la rotation selon un champ du rendu en cours
        self._rotations_posees = 0
        self._profondeur = 0  # 0 : symbole d'une classe ; 1 et plus : sous-symbole

    # -- document -------------------------------------------------------------
    def ecrire(self, doc: Document) -> bytes:
        racine = ET.Element("qlr")
        groupe = ET.SubElement(racine, "layer-tree-group", expanded="1", checked="Qt::Checked", name="")
        ET.SubElement(groupe, "customproperties")
        couches_xml = ET.SubElement(racine, "maplayers")
        noms_vus: dict[str, int] = {}

        def ouvrir(parent: ET.Element, g) -> ET.Element:
            e = ET.SubElement(parent, "layer-tree-group", expanded="1" if g.deplie else "0", name=g.nom,
                              checked="Qt::Checked" if g.visible else "Qt::Unchecked")
            ET.SubElement(e, "customproperties")
            return e

        for couche, parent in groupes.parcourir(doc, groupe, ouvrir):
            n = noms_vus.get(couche.nom, 0)
            noms_vus[couche.nom] = n + 1
            ident = identifiant(couche.nom, str(n))
            if couche.raster is not None or couche.service is not None:
                module = raster if couche.raster is not None else services
                maplayer = module.ecrire_qgis(self.conv, couche, ident, f"Couche « {couche.nom} »")
            else:
                maplayer = self.ecrire_couche(couche, ident)
            couches_xml.append(maplayer)
            noeud = ET.SubElement(parent, "layer-tree-layer", expanded="1", name=couche.nom, id=ident,
                                  providerKey=maplayer.findtext("provider") or "ogr",
                                  source=maplayer.findtext("datasource") or "",
                                  checked="Qt::Checked" if couche.visible else "Qt::Unchecked")
            ET.SubElement(noeud, "customproperties")
        ET.indent(racine, space="  ")
        corps = ET.tostring(racine, encoding="unicode")
        return ("<!DOCTYPE qgis-layer-definition>\n" + corps + "\n").encode("utf-8")

    # -- couche ---------------------------------------------------------------
    def ecrire_couche(self, couche: Couche, ident: str) -> ET.Element:
        ou = f"Couche « {couche.nom} »"
        attributs = {
            "type": "vector",
            "geometry": _GEOM_QGIS.get(couche.geometrie, "Unknown"),
            "styleCategories": "AllStyleCategories",
            "hasScaleBasedVisibilityFlag": "1" if (couche.echelle_min or couche.echelle_max) else "0",
            "minScale": _nombre(couche.echelle_min or 1e8),
            "maxScale": _nombre(couche.echelle_max or 0),
            "labelsEnabled": "1" if couche.etiquettes_actives and couche.etiquettes else "0",
            "readOnly": "0",
            "simplifyDrawingHints": "1", "simplifyDrawingTol": "1", "simplifyLocal": "1", "simplifyAlgorithm": "0",
            "simplifyMaxScale": "1",
            "symbologyReferenceScale": _nombre(couche.echelle_symboles) if couche.echelle_symboles else "-1",
        }
        ml = ET.Element("maplayer", attributs)
        ET.SubElement(ml, "id").text = ident
        fournisseur, chemin = self._source(couche, ou)
        ET.SubElement(ml, "datasource").text = chemin
        ET.SubElement(ml, "layername").text = couche.nom
        srs = self.cat.formats["qgis"].get("srs_defaut")
        if srs:
            ET.SubElement(ET.SubElement(ml, "srs"), "spatialrefsys").append(_texte("authid", srs))
        ET.SubElement(ml, "provider", encoding="UTF-8").text = fournisseur
        ET.SubElement(ml, "legend", type="default-vector")
        if couche.rendu:
            self._rotation, self._rotations_posees = rotation_vers_qgis(couche.rendu), 0
            try:
                rendu = self.ecrire_rendu(couche.rendu, couche.geometrie, ou + " > rendu")
                if couche.echelle_symboles:
                    rendu.set("referencescale", _nombre(couche.echelle_symboles))
                ml.append(rendu)
            finally:
                rotation, self._rotation = self._rotation, None
            if rotation and couche.rendu.type != "aucun" and not self._rotations_posees:
                self.rapport.perte(ou + " > rendu", "Rotation selon un champ non reprise : QGIS ne la pose ici que sur les "
                                                    "marqueurs des symboles ponctuels.")
        if couche.etiquettes:
            ml.append(self.ecrire_etiquettes(couche.etiquettes, couche.geometrie, ou + " > étiquettes"))
        ET.SubElement(ml, "blendMode").text = "0"
        ET.SubElement(ml, "featureBlendMode").text = "0"
        ET.SubElement(ml, "layerOpacity").text = _nombre(couche.opacite)
        if couche.alias:
            alias = ET.SubElement(ml, "aliases")
            for champ, nom in couche.alias.items():
                ET.SubElement(alias, "alias", field=champ, name=nom)
        if couche.champ_affichage:
            ET.SubElement(ml, "previewExpression").text = '"%s"' % couche.champ_affichage.replace('"', '""')
        return ml

    def _source(self, couche: Couche, ou: str) -> tuple[str, str]:
        return sources.ecrire_qgis(self.cat, self.rapport, couche, ou)

    # -- rendu ----------------------------------------------------------------
    def ecrire_rendu(self, rendu: Rendu, geometrie: str, ou: str) -> ET.Element:
        if rendu.type == "chaleur":
            return chaleur.ecrire_qgis(self.conv, rendu.chaleur)
        type_qgis = self.cat.rendu(rendu.type)["qgis"]
        r = ET.Element("renderer-v2", type=type_qgis, symbollevels="1" if rendu.niveaux else "0", forceraster="0",
                       enableorderby="0", referencescale="-1")
        if rendu.type == "aucun":
            return r  # « Aucun symbole » : rien n'est dessiné, les étiquettes restent
        symboles = ET.Element("symbols")
        if rendu.a_des_echelles():
            r.set("type", "RuleRenderer")
            return regles_xml.ecrire(self, r, rendu, symboles, geometrie, ou)
        if rendu.type == "unique":
            classe = rendu.classes[0] if rendu.classes else Classe(rendu.symbole_defaut)
            if classe.etiquette:
                self.rapport.info(ou, f"Libellé de légende « {classe.etiquette} » du symbole unique non repris : "
                                      "QGIS affiche le nom de la couche.")
            symboles.append(self.ecrire_symbole(classe.symbole or _symbole_vide(geometrie), "0", ou))
        else:
            r.set("attr", self._attribut(rendu, ou))
            if rendu.type == "categories":
                conteneur = ET.SubElement(r, "categories")
                for i, k in enumerate(rendu.classes):
                    cat_xml = ET.SubElement(conteneur, "category", symbol=str(i), label=k.etiquette,
                                            render="true" if k.visible else "false", uuid=_uuid(ou, str(i)))
                    valeurs = [self._valeur(v) for v in k.valeurs] or [""]
                    # Un texte vide seul s'écrit en liste : « value="" » est la catégorie « autres valeurs » de QGIS.
                    if len(valeurs) == 1 and k.valeurs != [[""]]:
                        self._poser_valeur(cat_xml, valeurs[0])
                    else:
                        for v in valeurs:
                            self._poser_valeur(ET.SubElement(cat_xml, "val"), v)
                    symboles.append(self.ecrire_symbole(k.symbole or _symbole_vide(geometrie), str(i), f"{ou} > classe « {k.etiquette} »"))
                nulle = next((k for k in rendu.classes if k.valeurs == [[None]]), None)
                if nulle is not None and rendu.symbole_defaut is not None and nulle.symbole == rendu.symbole_defaut:
                    pass  # la catégorie NULL de QGIS sert déjà pour les autres valeurs (voir lecture_qlr)
                elif nulle is not None and rendu.symbole_defaut is None and nulle.visible:
                    self.rapport.avertir(ou, f"Dans QGIS, la catégorie NULL « {nulle.etiquette} » dessine aussi toutes les "
                                             "valeurs non listées, qu'ArcGIS ne dessinait pas.",
                                         "Dans QGIS, passer à un ensemble de règles (« \"champ\" IS NULL ») pour ne dessiner que NULL.")
                elif rendu.symbole_defaut is not None:
                    if nulle is not None:
                        self.rapport.perte(ou, f"QGIS ne distingue pas les valeurs NULL des « autres valeurs » : la classe "
                                               f"« {nulle.etiquette} » (NULL) sera dessinée avec le symbole « autres valeurs ».",
                                           "Dans QGIS, passer à un ensemble de règles (« \"champ\" IS NULL » puis « ELSE ») "
                                           "pour garder deux symboles.")
                    i = len(rendu.classes)
                    ET.SubElement(conteneur, "category", symbol=str(i), value="", type="string", render="true",
                                  label=rendu.etiquette_defaut, uuid=_uuid(ou, "defaut"))
                    symboles.append(self.ecrire_symbole(rendu.symbole_defaut, str(i), ou + " > autres valeurs"))
            else:
                r.set("graduatedMethod", "GraduatedColor")
                conteneur = ET.SubElement(r, "ranges")
                for i, k in enumerate(rendu.classes):
                    ET.SubElement(conteneur, "range", symbol=str(i), label=k.etiquette, render="true" if k.visible else "false",
                                  lower=_nombre(k.min, 12), upper=_nombre(k.max, 12), uuid=_uuid(ou, str(i)))
                    symboles.append(self.ecrire_symbole(k.symbole or _symbole_vide(geometrie), str(i), f"{ou} > classe « {k.etiquette} »"))
                if rendu.symbole_defaut is not None:
                    self.rapport.perte(ou, "Symbole « autres valeurs » des classes : QGIS n'a pas d'équivalent pour les valeurs hors classes.")
                methode, _ = self.conv.liste_depuis_pivot("methodes_classification", "qgis", rendu.methode or "manuelle", ou)
                ET.SubElement(r, "classificationMethod", id=methode or "Custom")
        if rendu.type == "unique":
            r.append(symboles)
        else:
            r.insert(1, symboles)  # après <categories> ou <ranges>, comme QGIS
        return r

    def _attribut(self, rendu: Rendu, ou: str) -> str:
        if rendu.expression:
            return rendu.expression
        if len(rendu.champs) == 1:
            return rendu.champs[0]
        if not rendu.champs:
            self.rapport.perte(ou, "Aucun champ de classement trouvé.")
            return ""
        sep = self.cat.rendus.get("separateur_valeurs", ", ")
        morceaux = []
        for i, champ in enumerate(rendu.champs):
            if i:
                morceaux.append("'" + sep.replace("'", "''") + "'")
            morceaux.append('"' + champ.replace('"', '""') + '"')
        self.rapport.info(ou, f"Catégories sur {len(rendu.champs)} champs : QGIS classe sur l'expression concat({', '.join(morceaux)}).")
        return "concat(" + ", ".join(morceaux) + ")"

    def _valeur(self, valeurs: list) -> Optional[str]:
        if len(valeurs) == 1:
            return valeurs[0]
        sep = self.cat.rendus.get("separateur_valeurs", ", ")
        return sep.join("" if v is None else str(v) for v in valeurs)

    def _poser_valeur(self, element: ET.Element, valeur: Optional[str]) -> None:
        if valeur is None:
            element.set("value", "NULL")
            element.set("type", "NULL")
        else:
            element.set("value", str(valeur))
            element.set("type", "string")

    # -- symboles -------------------------------------------------------------
    def ecrire_symbole(self, symbole: Symbole, nom: str, ou: str) -> ET.Element:
        avant, self.conv.genre_symbole = self.conv.genre_symbole, symbole.genre
        self._profondeur += 1
        try:
            return self._ecrire_symbole(symbole, nom, ou)
        finally:
            self.conv.genre_symbole = avant
            self._profondeur -= 1

    def _ecrire_symbole(self, symbole: Symbole, nom: str, ou: str) -> ET.Element:
        genre = self.cat.genre(symbole.genre)["qgis"]
        s = ET.Element("symbol", type=genre, name=nom, alpha=_nombre(symbole.opacite), clip_to_extent="1",
                       # Contour d'une surface parcouru en sens horaire, comme ArcGIS, quel que soit celui des données :
                       # sinon les marqueurs posés le long du contour passent de l'autre côté.
                       force_rhr="1" if symbole.genre == "surface" else "0")
        couches = [self._substituer_police(c, ou) for c in symbole.couches]
        if any(c.placement and (self.cat.placement(c.placement.type) or {}).get("qgis_symbole_entier") for c in couches):
            s.set("clip_to_extent", "0")  # comme ArcGIS : position sur la géométrie entière (voir placements.json)
        i = 0
        numero = 0
        while i < len(couches):
            cs = couches[i]
            entree = self.cat.couche_pour_ecriture(cs.type, "qgis")
            if entree is None:
                self.rapport.perte(ou, f"Couche de symbole « {cs.type} » sans équivalent QGIS.",
                                   "Ajouter la correspondance dans catalogues/symboles.json.")
                i += 1
                continue
            if entree.get("famille") == "marqueur" and symbole.genre != "point":
                groupe = [cs]
                while i + 1 < len(couches) and couches[i + 1].placement == cs.placement and couches[i + 1].niveau == cs.niveau and \
                        (self.cat.couche_pour_ecriture(couches[i + 1].type, "qgis") or {}).get("famille") == "marqueur":
                    i += 1
                    groupe.append(couches[i])
                s.append(self._enveloppe(groupe, symbole.genre, f"@{nom}@{numero}", ou))
            else:
                if cs.placement is not None and symbole.genre == "point":
                    self.rapport.info(ou, "Placement de marqueur ignoré dans un symbole ponctuel.")
                if entree.get("famille") == "remplissage" and symbole.genre != "surface":
                    self.rapport.perte(ou, f"Couche de remplissage « {cs.type} » dans un symbole de {symbole.genre} : ignorée par QGIS.")
                    i += 1
                    continue
                element = self.ecrire_couche_symbole(cs, entree, f"@{nom}@{numero}", ou)
                if self._rotation and self._profondeur == 1 and symbole.genre == "point" and entree.get("famille") == "marqueur":
                    self._poser_rotation(element)
                s.append(element)
            numero += 1
            i += 1
        vide = self.cat.genre(symbole.genre).get("qgis_vide")
        if numero == 0 and vide:
            # Sans aucune couche, QGIS remplacerait le symbole par un symbole par défaut (visible) :
            # on écrit une couche invisible pour garder un symbole qui ne dessine rien.
            couche = _couche_symbole(vide["classe"], True)
            s.append(couche)
            _option_map(couche, dict(vide["props"]))
        return s

    def ecrire_couche_symbole(self, cs: CoucheSymbole, entree: dict, nom_sous: str, ou: str) -> ET.Element:
        props = dict(entree["qgis"].get("fixe", {}))
        ecrire_qgis(self.conv, entree.get("proprietes", []), cs.props, props, ou)
        couche = _couche_symbole(entree["qgis"]["classe"], cs.actif, cs.niveau)
        _option_map(couche, props)
        self._dynamiques(cs, entree, couche, ou)
        if entree.get("sous_symbole"):
            sous = cs.sous_symbole or _symbole_vide(entree["sous_symbole"]["genre"])
            periode = cs.props.get(entree["sous_symbole"].get("qgis_decalage_dans") or "")
            if isinstance(periode, (int, float)) and periode > 0:
                ramene = _decalage_dans_periode(sous, float(periode))
                if ramene is not sous:
                    self.rapport.info(ou, "Décalage du trait des hachures ramené dans l'écartement des lignes "
                                          "(même dessin ; QGIS n'affiche rien au-delà).")
                sous = ramene
            couche.append(self.ecrire_symbole(sous, nom_sous, ou + " > sous-symbole"))
        return couche

    def _dynamiques(self, cs: CoucheSymbole, entree: dict, couche: ET.Element, ou: str) -> None:
        """Propriétés calculées pour chaque entité → propriétés définies par les données de QGIS."""
        if not cs.dynamiques:
            return
        correspondances = dynamiques.correspondances(self.cat, cs.type)
        definitions = {p["nom"]: p for p in entree.get("proprietes", [])}
        for nom, dyn in cs.dynamiques.items():
            c = correspondances.get(nom)
            if c is None:
                self.rapport.perte(ou, f"Propriété « {nom} » calculée pour chaque entité ({dyn.expression}) : non convertie.")
                continue
            if nom == "taille":  # taille d'une image : hauteur dans ArcGIS, largeur dans QGIS
                dyn = dynamiques.multiplier(dyn, largeur_image(entree.get("proprietes", []), cs.props) or 1)
            dynamiques.vers_qgis(self.conv, couche, c["qgis"], dyn, definitions.get(nom, {}).get("type", ""))

    def _poser_rotation(self, couche: ET.Element) -> None:
        """Angle défini par les données (rotation selon un champ). QGIS remplace alors l'angle propre
        du marqueur : on l'ajoute à l'expression, comme le fait QGIS lui-même."""
        angle = next((o.get("value") for o in couche.findall("Option/Option") if o.get("name") == "angle"), "0")
        expression = self._rotation
        if float(angle or 0):
            expression = f"({expression}) + {angle}"
        carte = ET.SubElement(dynamiques.carte_proprietes_qgis(couche), "Option", name="angle", type="Map")
        ET.SubElement(carte, "Option", name="active", value="true", type="bool")
        ET.SubElement(carte, "Option", name="expression", value=expression, type="QString")
        ET.SubElement(carte, "Option", name="type", value="3", type="int")
        self._rotations_posees += 1

    def _enveloppe(self, marqueurs: list[CoucheSymbole], genre: str, nom_sous: str, ou: str) -> ET.Element:
        """Un marqueur dans une ligne ou une surface : QGIS l'enveloppe dans une couche de placement."""
        placement = marqueurs[0].placement
        entree = self.cat.placement(placement.type) if placement else None
        if entree is None:
            pivot = "centre_surface" if genre == "surface" else "sommets"
            self.rapport.avertir(ou, f"Marqueur sans placement dans un symbole de {genre} : placé {'au centre' if genre == 'surface' else 'sur les sommets'}.")
            entree = self.cat.placement(pivot)
            props_placement: dict = {}
        else:
            props_placement = placement.props
        props = dict(entree["qgis"].get("fixe", {}))
        ecrire_qgis(self.conv, entree.get("proprietes", []), props_placement, props, ou)
        couche = _couche_symbole(entree["qgis"]["classe"], any(m.actif for m in marqueurs), marqueurs[0].niveau)
        _option_map(couche, props)
        sous = Symbole(genre="point", couches=[
            CoucheSymbole(type=m.type, props=m.props, actif=m.actif, dynamiques=m.dynamiques) for m in marqueurs])
        couche.append(self.ecrire_symbole(sous, nom_sous, ou + " > marqueur"))
        return couche

    def _substituer_police(self, cs: CoucheSymbole, ou: str) -> CoucheSymbole:
        if cs.type != "marqueur_police":
            return cs
        police = cs.props.get("police")
        code = cs.props.get("caractere")
        for s in self.cat.polices.get("substitutions", []):
            if s["police"] == police and int(s["caractere"]) == int(code or -1):
                if "dessin" in s:
                    return self._dessiner_caractere(cs, s, ou)
                self.rapport.avertir(ou, f"Caractère n° {code} de la police « {police} » remplacé par la forme "
                                         f"« {s['forme']} » (police propre à ArcGIS, absente de QGIS).",
                                     "Table de remplacement : catalogues/polices.json.")
                taille_police = float(cs.props.get("taille") or 10)
                couleur = cs.props.get("couleur")
                props = {"forme": s["forme"], "taille": round(taille_police * float(s.get("facteur_taille", 1)), 4),
                         "angle": (cs.props.get("angle") or 0) + float(s.get("angle", 0))}
                if s.get("rendu", "plein") == "plein":
                    # contour de la même couleur, le plus fin possible : le glyphe n'a pas de contour
                    props.update({"couleur": couleur, "couleur_contour": couleur, "largeur_contour": 0})
                else:
                    # « creux » (forme vide) ou « trait » (croix…) : seul le contour dessine, à l'épaisseur du glyphe
                    props.update({"couleur": [0, 0, 0, 0], "couleur_contour": couleur,
                                  "largeur_contour": round(taille_police * float(s.get("epaisseur", 0.05)), 4)})
                for k in ("decalage_x", "decalage_y"):
                    if k in cs.props:
                        props[k] = cs.props[k]
                return CoucheSymbole(type="marqueur_simple", props=props, actif=cs.actif, placement=cs.placement, niveau=cs.niveau,
                                     dynamiques=self._dynamiques_substituees(cs, s, ou))
        if police in self.cat.polices.get("polices_esri", []):
            self.rapport.avertir(ou, f"Police « {police} » (caractère n° {code}) : police propre à ArcGIS, sans doute absente du poste QGIS.",
                                 "Installer la police, ou ajouter une substitution dans catalogues/polices.json.")
        return cs

    def _dessiner_caractere(self, cs: CoucheSymbole, s: dict, ou: str) -> CoucheSymbole:
        """Caractère remplacé par le dessin du catalogue."""
        self.rapport.avertir(ou, f"Caractère n° {s['caractere']} de la police « {s['police']} » remplacé par un dessin de même forme "
                                 "(police propre à ArcGIS, absente de QGIS).", "Table de remplacement : catalogues/polices.json.")
        dessin = dessins.graphique("surface", s["dessin"], cs.props.get("couleur") or [0, 0, 0, 255], None, 0)
        props = {k: v for k, v in cs.props.items() if k in ("angle", "decalage_x", "decalage_y")}
        props["taille"] = round(float(cs.props.get("taille") or 10) * float(s.get("facteur_taille", 1)), 4)
        return CoucheSymbole(type="marqueur_vectoriel", props={"dessin": [dessin] if dessin else [], **props}, actif=cs.actif,
                             placement=cs.placement, niveau=cs.niveau, dynamiques=self._dynamiques_substituees(cs, s, ou))

    def _dynamiques_substituees(self, cs: CoucheSymbole, substitution: dict, ou: str) -> dict:
        """Propriétés calculées d'un caractère → celles de la forme qui le remplace."""
        plein = substitution.get("rendu", "plein") == "plein"
        cibles = {"couleur": ("couleur", "couleur_contour") if plein else ("couleur_contour",), "taille": ("taille",)}
        if "dessin" in substitution:
            del cibles["couleur"]  # les couleurs d'un SVG sont fixes
        resultat = {}
        for nom, dyn in cs.dynamiques.items():
            if nom not in cibles:
                self.rapport.perte(ou, f"Propriété « {nom} » calculée pour chaque entité ({dyn.expression}) : non convertie.")
                continue
            if nom == "taille":
                dyn = dynamiques.multiplier(dyn, float(substitution.get("facteur_taille", 1)))
            for cible in cibles[nom]:
                resultat[cible] = dyn
        return resultat

    # -- étiquettes -------------------------------------------------------------
    def ecrire_etiquettes(self, classes: list[ClasseEtiquette], geometrie: str, ou: str) -> ET.Element:
        if len(classes) == 1 and not classes[0].filtre:
            lab = ET.Element("labeling", type="simple")
            lab.append(self._reglage(classes[0], geometrie, ou))
            return lab
        lab = ET.Element("labeling", type="rule-based")
        regles = ET.SubElement(lab, "rules", key=_uuid(ou, "racine"))
        for i, k in enumerate(classes):
            attrs = {"key": _uuid(ou, str(i)), "description": k.nom}
            if k.filtre:
                attrs["filter"] = k.filtre
            if not k.props.get("visible", True):
                attrs["active"] = "0"
            regle = ET.SubElement(regles, "rule", attrs)
            regle.append(self._reglage(k, geometrie, f"{ou} « {k.nom} »"))
        return lab

    def _reglage(self, k: ClasseEtiquette, geometrie: str, ou: str) -> ET.Element:
        reglage = copy.deepcopy(_gabarit_etiquettes())
        reglage.find("placement").set("layerType", _GEOM_ETIQUETTES.get(geometrie, "UnknownGeometry"))
        ecrire_qgis(self.conv, self.cat.etiquettes["proprietes"], k.props, ProprietesXml(reglage), ou, geometrie)
        return reglage


_GABARIT: Optional[ET.Element] = None


def _gabarit_etiquettes() -> ET.Element:
    global _GABARIT
    if _GABARIT is None:
        # Contrôle de sécurité (B314) : gabarit livré avec le paquet
        _GABARIT = ET.parse(DOSSIER_MODELES / "qgis_reglage_etiquettes.xml").getroot()  # nosec B314
    return _GABARIT


def _symbole_vide(genre: str) -> Symbole:
    return Symbole(genre=genre if genre in ("point", "ligne", "surface") else "surface", couches=[])


def _texte(balise: str, texte: str) -> ET.Element:
    e = ET.Element(balise)
    e.text = texte
    return e


def _nombre(x, decimales: int = 6) -> str:
    if x is None:
        return "0"
    r = round(float(x), decimales)
    if abs(r) == float("inf"):
        return "inf" if r > 0 else "-inf"
    if r == int(r) and abs(r) < 1e15:
        return str(int(r))
    return repr(r)


def _decalage_dans_periode(sous: Symbole, periode: float) -> Symbole:
    """Hachures : décaler le trait d'une période entière ne change pas le dessin, mais QGIS n'affiche
    plus rien quand le décalage du trait atteint la moitié de l'écartement des lignes (vérifié dans
    QGIS 3.44). On le ramène dans [−période/2, période/2[ (catalogue : « qgis_decalage_dans »)."""
    def a_ramener(d) -> bool:
        return isinstance(d, (int, float)) and not -periode / 2 < d < periode / 2
    if not any(a_ramener(c.props.get("decalage")) for c in sous.couches):
        return sous
    sous = copy.deepcopy(sous)
    for c in sous.couches:
        if a_ramener(c.props.get("decalage")):
            c.props["decalage"] = round((c.props["decalage"] + periode / 2) % periode - periode / 2, 4)
    return sous
