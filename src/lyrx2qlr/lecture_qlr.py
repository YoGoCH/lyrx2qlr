"""Lecture d'un fichier .qlr (ou .qml) de QGIS vers le modèle neutre."""
from __future__ import annotations

import base64
import copy
import re
# Contrôle de sécurité (B405) : éléments seulement ; la lecture passe par xml_sur.lire
import xml.etree.ElementTree as ET  # nosec B405
from typing import Optional

from . import chaleur, dynamiques, equivalences_qgis, groupes, raster, regles, regles_xml, services, sources, svg as dessin_svg, syntaxe, xml_sur
from .bibliotheque_svg import TAILLE_MAX, Resolveur, est_distant, est_reseau, nom_court
from .catalogue import Catalogue, conditions_remplies
from .modele import (Classe, ClasseEtiquette, Couche, CoucheSymbole, Document, Placement, Rendu,
                     Source, Symbole, regler_niveaux, rotation_depuis_qgis, vide_en_aucun)
from .dessins import DessinRefuse, appliquer, contours_cim, ecart
from .proprietes import Convertisseur, ProprietesXml, est_trivial, largeur_image, lire_qgis
from .rapport import Rapport

_GEOM = {"Point": "point", "Line": "ligne", "Polygon": "surface", "0": "point", "1": "ligne", "2": "surface"}

# Symboles SVG
_MAX_POINTS_SVG = 200_000  # points de dessin ajoutés par les symboles SVG d'un même fichier
_PAS_TEMOIN = 24  # pas maximal (pt) du semis qui remplace un motif SVG manquant
_NOTES_PERDUES = ("texte du SVG", "image du SVG", "motif de remplissage du SVG", "découpe, masque ou filtre",
                  "contenu étranger")
_CONSEIL_SVG = "Mettre le fichier .svg à côté du .qml (ou le déposer avec lui dans la page) et refaire la conversion."
_CONSEIL_SVG_REFUSE = ("Dans QGIS, choisir pour ce symbole un fichier .svg simple enregistré sur le poste (ou un marqueur "
                       "simple), puis refaire la conversion.")

# Effets de dessin de QGIS (ombre, halo…) : aucun n'est converti
_EFFETS = {"dropShadow": "ombre portée", "innerShadow": "ombre intérieure", "outerGlow": "halo extérieur",
           "innerGlow": "halo intérieur", "blur": "flou", "color": "retouche des couleurs",
           "transform": "transformation", "drawSource": "opacité ou mode de fusion du symbole"}
# Réglages qui ne changent rien au dessin ; « null » : seuls ces réglages comptent
_EFFETS_NULS = {"drawSource": {"opacity": 1, "blend_mode": 0},
                "color": {"brightness": 0, "contrast": 0, "saturation": 1, "grayscale_mode": 0, "colorize": 0,
                          "opacity": 1, "blend_mode": 0},
                "transform": {"reflect_x": 0, "reflect_y": 0, "rotation": 0, "scale_x": 1, "scale_y": 1,
                              "shear_x": 0, "shear_y": 0, "translate_x": 0, "translate_y": 0}}
_SENS_DU_CONTOUR = ("Marqueurs orientés ou décalés le long du contour d'une surface : ArcGIS Pro suit le contour en sens horaire, "
                    "QGIS dans le sens des données (« Forcer la règle de la main droite » est décoché). Côté à vérifier.")
_CONSEIL_EFFET = "Si l'effet compte, le refaire à la main dans ArcGIS Pro."


class _SvgAbsent(Exception):
    """Le symbole SVG ne peut pas être dessiné ; le message dit pourquoi (suite de « Symbole SVG « X » »)."""

    @property
    def conseil(self) -> str:
        return _CONSEIL_SVG if str(self) == "introuvable" else _CONSEIL_SVG_REFUSE


def _visible(couleur: Optional[list]) -> bool:
    """Couleur qui se voit sur un fond blanc."""
    return bool(couleur) and couleur[3] > 0 and min(couleur[:3]) < 240


def _niveau(couche: ET.Element) -> int:
    """Niveau de dessin d'une couche de symbole QGIS (attribut « pass » : ordre de dessin)."""
    try:
        return max(0, int(couche.get("pass") or 0))
    except ValueError:
        return 0


def proprietes_couche_xml(couche: ET.Element) -> dict[str, str]:
    """Propriétés d'une couche de symbole QGIS, au format récent (<Option>) ou ancien (<prop k= v=>)."""
    props: dict[str, str] = {}
    carte = couche.find("Option")
    if carte is not None:
        for o in carte.findall("Option"):
            if o.get("name") is not None:
                props[o.get("name")] = o.get("value", "")
    for p in couche.findall("prop"):
        props.setdefault(p.get("k"), p.get("v", ""))
    return props


def effets_actifs(element: ET.Element) -> list[str]:
    """Noms des effets de dessin actifs et visibles d'une couche de symbole (ou d'un rendu) QGIS."""
    noms = []
    for pile in element.findall("effect"):
        if pile.get("enabled", "1") == "0":
            continue
        for effet in pile.findall("effect") if pile.get("type") == "effectStack" else [pile]:
            type_, props = effet.get("type", ""), proprietes_couche_xml(effet)
            if props.get("enabled", "1") != "0" and not _effet_nul(type_, props):
                nom = _EFFETS.get(type_, "autre effet")
                if nom not in noms:
                    noms.append(nom)
    return noms


def _effet_nul(type_: str, props: dict) -> bool:
    def vaut(cle: str, attendu: float) -> bool:
        try:
            return float(props.get(cle, attendu)) == attendu
        except ValueError:
            return False

    if type_ not in ("transform", "drawSource") and "opacity" in props and vaut("opacity", 0):
        return True  # effet ajouté mais transparent (une source transparente, elle, cache le symbole)
    if type_ == "blur":
        return "blur_level" in props and vaut("blur_level", 0)
    nuls = _EFFETS_NULS.get(type_)
    return nuls is not None and all(vaut(cle, v) for cle, v in nuls.items())


class LecteurQlr:
    def __init__(self, catalogue: Catalogue, rapport: Rapport, svg: Optional[Resolveur] = None):
        self.cat = catalogue
        self.svg = svg  # donne le contenu d'un symbole SVG que le fichier ne fait que nommer
        self.rapport = rapport
        self.conv = Convertisseur(catalogue, rapport)
        self._svg_trouves: dict[str, Optional[bytes]] = {}  # nom → contenu : un fichier n'est lu qu'une fois
        self._svg_dessins: dict[tuple, object] = {}  # (contenu, couleurs…) → dessin, ou raison du refus
        self._points_svg = 0
        self._budget_svg = dessin_svg.budget_neuf()

    # -- document -------------------------------------------------------------
    def lire(self, donnees: bytes | str) -> Document:
        if isinstance(donnees, str):
            donnees = donnees.encode("utf-8")
        racine = xml_sur.lire(donnees)
        doc = Document(format_source="qlr")
        if racine.tag == "qgis":  # fichier de style .qml
            doc.format_source = "qml"
            doc.version_source = racine.get("version", "")
            if racine.find(".//rasterrenderer") is not None and racine.find("renderer-v2") is None:
                couche = raster.lire_qgis(self.conv, racine, True, f"Couche « {racine.findtext('layername') or 'couche'} »")
            else:
                couche = self.lire_couche(racine, visible=True)
            couche.nom = couche.nom if couche.nom != "couche" else "style"
            doc.couches.append(couche)
            return doc
        if racine.tag == "maplayers":  # ancien .qlr (QGIS 2), sans l'arbre des couches
            self.rapport.info("fichier", "Ancien fichier .qlr (QGIS 2) : lu quand même.")
        elif racine.tag != "qlr":
            raise ValueError(f"Ce fichier n'est pas un fichier de couche QGIS (.qlr) : élément racine « {racine.tag} ».")
        visibles = {n.get("id"): n.get("checked", "Qt::Checked") != "Qt::Unchecked" for n in racine.iter("layer-tree-layer")}
        rangs = groupes.ordre_qgis(racine)
        maplayers = sorted(racine.iter("maplayer"), key=lambda ml: rangs.get(ml.findtext("id"), (len(rangs), []))[0])
        for ml in maplayers:
            ou = f"Couche « {ml.findtext('layername') or '?'} »"
            visible = visibles.get(ml.findtext("id"), True)
            if ml.get("type") == "vector":
                couche = self.lire_couche(ml, visible)
            elif ml.get("type") == "raster":
                module = services if ml.findtext("provider") == "wms" else raster
                couche = module.lire_qgis(self.conv, ml, visible, ou)
            else:
                self.rapport.perte(ou, f"Couche de type « {ml.get('type')} » non prise en charge (couches vectorielles, rasters, WMS et tuiles le sont).")
                continue
            couche.groupes = rangs.get(ml.findtext("id"), (0, []))[1]
            doc.couches.append(couche)
        groupes.numeroter(doc)
        if not doc.couches:
            self.rapport.perte("fichier", "Aucune couche convertible trouvée dans le fichier.")
        return doc

    # -- couche ---------------------------------------------------------------
    def lire_couche(self, ml: ET.Element, visible: bool) -> Couche:
        nom = ml.findtext("layername") or "couche"
        ou = f"Couche « {nom} »"
        couche = Couche(nom=nom, visible=visible)
        couche.geometrie = _GEOM.get(ml.get("geometry", ""), "inconnu")
        if ml.get("hasScaleBasedVisibilityFlag") == "1":
            mini = float(ml.get("minScale") or 0)
            maxi = float(ml.get("maxScale") or 0)
            couche.echelle_min = mini if 0 < mini < 1e8 else None
            couche.echelle_max = maxi if maxi > 0 else None
        r = ml.find("renderer-v2")
        for brut in ((r.get("referencescale") if r is not None else None), ml.get("symbologyReferenceScale")):
            try:
                if brut is not None and float(brut) > 0:
                    couche.echelle_symboles = float(brut)
                    break
            except ValueError:
                pass
        try:
            couche.opacite = float(ml.findtext("layerOpacity") or 1)
        except ValueError:
            couche.opacite = 1.0
        if ml.find("datasource") is not None:
            couche.source, couche.filtre = self.lire_source(ml.findtext("datasource") or "", ml.findtext("provider") or "", ou)
            code = re.fullmatch(r"EPSG:(\d+)", (ml.findtext("srs/spatialrefsys/authid") or "").strip())
            if code and couche.source.requete:  # la couche de requête ArcGIS a besoin du système de coordonnées
                couche.source.connexion.setdefault("srid", code.group(1))
        for a in ml.iter("alias"):
            if a.get("field") and a.get("name") and a.get("name") != a.get("field"):
                couche.alias[a.get("field")] = a.get("name")
        apercu = (ml.findtext("previewExpression") or "").strip()
        m = re.fullmatch(r'"((?:[^"]|"")+)"', apercu)
        if m:
            couche.champ_affichage = m.group(1).replace('""', '"')
        self.conv.echelle_reference = couche.echelle_de_reference()  # tailles en unités de carte (lot 2.1)
        r = ml.find("renderer-v2")
        if r is not None:
            couche.rendu = self.lire_rendu(r, ou + " > rendu")
        else:
            self.rapport.perte(ou, "Pas de rendu (symbologie) dans la couche.")
        genres = [s.genre for s in ([couche.rendu.symbole_defaut] + [k.symbole for k in couche.rendu.classes]) if s is not None] if couche.rendu else []
        if couche.geometrie == "inconnu" and couche.rendu is not None and couche.rendu.type == "chaleur":
            couche.geometrie = "point"
        if couche.geometrie == "inconnu" and genres:
            couche.geometrie = genres[0]
        elif genres and couche.geometrie not in genres:
            self.rapport.avertir(ou, f"La couche est déclarée « {couche.geometrie} » mais ses symboles sont de type « {genres[0]} » : "
                                 "le .lyrx produit suivra les symboles.")
        couche.etiquettes_actives = ml.get("labelsEnabled") == "1"
        lab = ml.find("labeling")
        if lab is not None:
            couche.etiquettes = self.lire_etiquettes(lab, couche.geometrie, ou + " > étiquettes")
        # Étiquettes « activées » sans aucune classe (règles vides) : rien à afficher.
        couche.etiquettes_actives = couche.etiquettes_actives and bool(couche.etiquettes)
        # QGIS écrit un réglage de diagramme même désactivé : seule une catégorie active compte.
        categories = ml.findall(".//DiagramCategory")
        if any(c.get("enabled", "1") != "0" for c in categories):
            self.rapport.perte(ou, "Diagrammes non convertis.")
        return couche

    def lire_source(self, datasource: str, fournisseur: str, ou: str) -> tuple[Source, Optional[str]]:
        return sources.lire_qgis(self.cat, self.rapport, datasource, fournisseur, ou)

    # -- rendu ----------------------------------------------------------------
    def lire_rendu(self, r: ET.Element, ou: str) -> Optional[Rendu]:
        rendu = vide_en_aucun(self._lire_rendu(r, ou))
        if rendu is not None:
            rendu.niveaux = r.get("symbollevels") == "1" and rendu.type != "aucun"
            regler_niveaux(rendu)
            if rendu.type != "aucun":
                self._lire_rotation(r, rendu, ou)
        return rendu

    def _lire_rotation(self, r: ET.Element, rendu: Rendu, ou: str) -> None:
        """Angle défini par les données sur les marqueurs des symboles ponctuels → rotation selon un
        champ (ArcGIS n'en a qu'une pour toute la couche)."""
        angles = [_angle_defini(couche) for s in r.findall("symbols/symbol") if s.get("type") == "marker"
                  for couche in s.findall("layer")]
        trouves = [a for a in angles if a]
        ancienne = r.find("rotation")
        if not trouves and ancienne is not None and (ancienne.get("field") or "").strip():
            trouves = angles = [ancienne.get("field").strip()]  # QGIS 2 : rotation posée sur le rendu
        if not trouves:
            return
        retenue = max(trouves, key=trouves.count)  # à égalité, la première
        if any(a != retenue for a in angles):
            self.rapport.perte(ou, f"Rotation selon un champ différente selon les marqueurs : ArcGIS n'en applique qu'une "
                                   f"à toute la couche, « {retenue} » est reprise pour tous.")
        rendu.rotation_expression, rendu.rotation_type = rotation_depuis_qgis(retenue)

    def _lire_rendu(self, r: ET.Element, ou: str) -> Optional[Rendu]:
        for effet in effets_actifs(r):
            self.rapport.perte(ou, f"Effet QGIS non converti sur toute la couche : {effet}.", _CONSEIL_EFFET)
        t = r.get("type")
        pivot = self.cat.rendu_par("qgis", t)
        symboles = {s.get("name"): s for s in r.findall("symbols/symbol")}
        if t == "RuleRenderer":
            rendu = self._regles_simples(r, symboles, ou)
            if rendu is None:
                rendu = self._regles_expression(r, symboles, ou)
            if rendu is not None:
                return rendu
        interieur = r.find("renderer-v2")
        if t == "pointDisplacement" and interieur is not None:
            self.rapport.perte(ou, "Déplacement de points : le symbole est repris, mais les points superposés ne sont plus écartés "
                                   "(ArcGIS Pro n'a pas d'équivalent).")
            return self._lire_rendu(interieur, ou)
        if pivot is None:
            nom = self.cat.rendus["non_pris_en_charge"]["qgis"].get(t, t)
            premier = next(iter(r.iter("symbol")), None)
            self.rapport.perte(ou, f"Méthode de rendu QGIS « {nom} » non prise en charge" + (" : seul le premier symbole est repris." if premier is not None else "."))
            if premier is not None:
                return Rendu(type="unique", classes=[Classe(self.lire_symbole(premier, ou))])
            return None
        if pivot == "aucun":
            return Rendu(type="aucun")
        if pivot == "chaleur":
            return Rendu(type=pivot, chaleur=chaleur.lire_qgis(self.conv, r, ou))
        rendu = Rendu(type=pivot)
        if pivot == "unique":
            s = symboles.get("0")
            if s is None:
                s = next(iter(symboles.values()), None)
            if s is not None and self._symbole_invisible(s):
                return Rendu(type="aucun")  # même dessin que « Aucun symbole »
            rendu.classes.append(Classe(self.lire_symbole(s, ou + " > symbole") if s is not None else None))
            return rendu
        self._champs(rendu, r.get("attr") or "", ou)
        if pivot == "categories":
            for c in r.findall("categories/category"):
                sym = symboles.get(c.get("symbol"))
                symbole = self.lire_symbole(sym, f"{ou} > classe « {c.get('label', '')} »") if sym is not None else None
                vals = c.findall("val")
                brutes = [(v.get("value"), v.get("type")) for v in vals] if vals else [(c.get("value"), c.get("type"))]
                if not vals and (c.get("value") or "") == "" and c.get("type") != "NULL":
                    rendu.symbole_defaut = symbole
                    rendu.etiquette_defaut = c.get("label") or ""
                    continue
                valeurs = [self._valeur(v, t_, len(rendu.champs)) for v, t_ in brutes]
                if any("�" in (v or "") for v, _ in brutes):
                    # Lot 2 : shapefile sans .cpg lu par QGIS avec le mauvais encodage ; ArcGIS lit le bon
                    # caractère, et la classe ne correspond alors à aucune entité.
                    self.rapport.avertir(f"{ou} > classe « {c.get('label', '')} »",
                                         "La valeur contient un caractère illisible (�) : le fichier de données a sans doute "
                                         "été lu par QGIS avec un mauvais encodage (shapefile sans fichier .cpg). ArcGIS "
                                         "lira le bon caractère et cette classe ne correspondra à aucune entité.",
                                         "Corriger la valeur, ou ajouter un fichier .cpg au shapefile et refaire la classe dans QGIS.")
                rendu.classes.append(Classe(symbole=symbole, etiquette=c.get("label") or "", valeurs=valeurs,
                                            visible=c.get("render", "true") != "false"))
            nulle = next((k for k in rendu.classes if k.valeurs == [[None]] and k.visible), None)
            if rendu.symbole_defaut is None and nulle is not None and len(rendu.champs) == 1:
                # QGIS dessine avec la catégorie NULL aussi toutes les valeurs non listées (lot 2.1, vérifié
                # dans QGIS 3.44) ; ArcGIS ne le fait qu'avec son symbole « autres valeurs ».
                rendu.symbole_defaut = copy.deepcopy(nulle.symbole)
                rendu.etiquette_defaut = nulle.etiquette
                self.rapport.info(ou, f"La catégorie NULL « {nulle.etiquette} » sert aussi, dans QGIS, à toutes les valeurs "
                                      "non listées : ArcGIS reçoit le même symbole en « autres valeurs ».")
        else:
            for x in r.findall("ranges/range"):
                sym = symboles.get(x.get("symbol"))
                try:
                    float(x.get("lower")), float(x.get("upper"))
                except (TypeError, ValueError):
                    self.rapport.perte(ou, f"Classe « {x.get('label', '')} » aux bornes non numériques "
                                           f"({x.get('lower')} – {x.get('upper')}) : ignorée.")
                    continue
                rendu.classes.append(Classe(
                    symbole=self.lire_symbole(sym, f"{ou} > classe « {x.get('label', '')} »") if sym is not None else None,
                    etiquette=x.get("label") or "", min=float(x.get("lower")), max=float(x.get("upper")),
                    visible=x.get("render", "true") != "false"))
            cm = r.find("classificationMethod")
            rendu.methode = self.conv.liste_vers_pivot("methodes_classification", "qgis", cm.get("id") if cm is not None else None, ou, "manuelle")
            if r.find("sizescale") is not None and r.find("sizescale").get("scalemethod"):
                pass
        return rendu

    def _regles_simples(self, r: ET.Element, symboles: dict, ou: str) -> Optional[Rendu]:
        """Ensemble de règles « une valeur par règle » sur un même champ → valeurs uniques.

        Accepté : un seul niveau de règles, chacune avec un symbole et un filtre « champ = valeur »,
        « champ IN (valeurs) », « champ IS NULL » ou « ELSE ». Une valeur ne revient dans deux règles que si
        leurs échelles ne se touchent pas. Sinon : None (voir _regles_expression)."""
        racine = r.find("rules")
        regles = racine.findall("rule") if racine is not None else []
        if not regles:
            return None
        lues = regles_xml.lire_simples(self.cat, regles)
        if lues is None:
            return None
        rendu = Rendu(type=lues.type)
        self._champs(rendu, lues.sujet, ou) if lues.sujet else None
        for k in lues.classes:
            symboles_lus = []
            for regle in k.regles:
                sym = symboles.get(regle.get("symbol"))
                s = self.lire_symbole(sym, f"{ou} > classe « {k.etiquette} »") if sym is not None else None
                if s is not None:
                    s.echelle_max, s.echelle_min = regles_xml.echelles(regle)
                    symboles_lus.append(s)
            symboles_lus.sort(key=lambda s: s.echelle_max or 0)
            symbole = symboles_lus[0] if symboles_lus else None
            if k.defaut and k.regles[0].get("checkstate", "1") == "0":
                self.rapport.info(ou, "Règle « ELSE » décochée : les autres valeurs ne sont pas dessinées, son symbole n'est pas gardé.")
            elif k.defaut:
                rendu.symbole_defaut, rendu.etiquette_defaut = symbole, k.etiquette
            else:
                rendu.classes.append(Classe(symbole=symbole, etiquette=k.etiquette, valeurs=k.valeurs, min=k.min, max=k.max,
                                            visible=k.regles[0].get("checkstate", "1") != "0", variantes=symboles_lus[1:]))
        if rendu.type == "classes":
            rendu.methode = "manuelle"
        if rendu.type == "categories":
            self.rapport.info(ou, f"Ensemble de règles QGIS (une valeur par règle sur « {(rendu.champs or [rendu.expression])[0]} ») converti en valeurs uniques.")
        return rendu

    def _regles_expression(self, r: ET.Element, symboles: dict, ou: str) -> Optional[Rendu]:
        """Ensemble de règles quelconque → valeurs uniques sur une expression CASE WHEN (When() en Arcade).

        Chaque combinaison de règles qu'une entité peut remplir devient une classe (voir regles.py) : ses symboles
        s'empilent comme dans QGIS, et changent selon l'échelle. None si un filtre n'est pas compris (le rendu
        reste « non pris en charge »)."""
        racine = r.find("rules")
        if racine is None or not racine.findall("rule"):
            return None
        lus: list[Optional[Symbole]] = []

        def lire(noeuds: list, parent: Optional[regles.Regle], actif: bool) -> list:
            sortie = []
            for x in noeuds:
                filtre = (x.get("filter") or "").strip()
                sinon = filtre.upper() == "ELSE" or x.get("else") == "1"
                bas, haut = regles_xml.echelles(x)
                libelle = " ".join((x.get("label") or "").split())
                regle = regles.Regle(filtre=syntaxe.lire_qgis(filtre) if filtre and not sinon else None, sinon=sinon,
                                     libelle=libelle or ("" if sinon else " ".join(filtre.split())), parent=parent,
                                     active=x.get("checkstate", "1") != "0", bas=bas or 0.0, haut=haut or float("inf"))
                sym = symboles.get(x.get("symbol")) if x.get("symbol") is not None else None
                if sym is not None:
                    dessine = actif and regle.active
                    s = self.lire_symbole(sym, f"{ou} > règle « {regle.nom()} »") if dessine else None
                    if s is not None or not dessine:
                        regle.symbole = len(lus)
                        lus.append(s)
                regle.enfants = lire(x.findall("rule"), regle, actif and regle.active)
                sortie.append(regle)
            return sortie

        def symboles_de(k: regles.Combinaison) -> list[Symbole]:
            sortie = []
            for bas, haut, dessinees in k.plages:
                pile = [lus[x.symbole] for x in dessinees if lus[x.symbole] is not None]
                if not pile:
                    continue
                if len({s.opacite for s in pile}) > 1:
                    self.rapport.avertir(ou, f"Règles superposées « {k.libelle()} » : leurs symboles ont des opacités différentes, "
                                             "celle du dernier est reprise pour tous.")
                sortie.append(Symbole(genre=pile[-1].genre, couches=[copy.deepcopy(c) for s in pile for c in s.couches],
                                      opacite=pile[-1].opacite, echelle_max=bas or None,
                                      echelle_min=haut if haut < float("inf") else None))
            return sortie

        try:
            combinaisons, autres, exact = regles.combiner(lire(racine.findall("rule"), None, True))
            if not combinaisons and not autres.plages:
                return None
            defaut, etiquette_defaut = symboles_de(autres), autres.libelle()
            a_echelles = any(s.echelle_min or s.echelle_max for s in defaut)
            if not combinaisons and not a_echelles:
                return Rendu(type="unique", classes=[Classe(defaut[0], etiquette_defaut)]) if defaut else None
            pris: set[str] = set()
            paires, liste = [], []
            entrees = [(k.condition, k.libelle(), symboles_de(k), k) for k in combinaisons]
            # Le symbole « autres valeurs » d'ArcGIS n'a qu'une plage d'échelles, un symbole unique n'en a aucune.
            if len(defaut) > 1 or not combinaisons:
                entrees.append((("bool", True), etiquette_defaut, defaut, None))
                defaut, etiquette_defaut = [], ""
            for cond, nom, syms, k in entrees:
                cle, n = nom or "Règle", 2
                while cle in pris:
                    cle, n = f"{nom or 'Règle'} ({n})", n + 1
                pris.add(cle)
                paires.append((cond, ("txt", cle)))
                genre = next((s.genre for s in lus if s is not None), "point")
                liste.append((k.ordre if k else len(lus) + 10 ** 6, Classe(
                    symbole=syms[0] if syms else Symbole(genre), etiquette=cle, valeurs=[[cle]],
                    visible=bool(syms), variantes=syms[1:])))
            expression = syntaxe.ecrire_qgis(("cas", paires, None))
            self.conv.expr.arcade_depuis_qgis(expression)  # ArcGIS doit pouvoir la lire
        except syntaxe.ErreurSyntaxe as e:
            self.rapport.avertir(ou, f"Ensemble de règles QGIS : un filtre n'a pas pu être traduit en Arcade ({e}).",
                                 "Étendre syntaxe.py ou « fonctions_arcade » dans catalogues/expressions.json.")
            return None
        if exact:
            self.rapport.info(ou, "Ensemble de règles QGIS converti en valeurs uniques sur une expression (When en Arcade) : "
                                  "une classe par combinaison de règles possible, symboles empilés comme dans QGIS.")
        else:
            self.rapport.avertir(ou, "Ensemble de règles QGIS converti en valeurs uniques sur une expression (When en Arcade) : "
                                     "une entité qui répond à plusieurs règles ne reçoit que le symbole de la première, "
                                     "alors que QGIS dessine toutes les règles qui conviennent.")
        return Rendu(type="categories", expression=expression, classes=[k for _, k in sorted(liste, key=lambda x: x[0])],
                     symbole_defaut=defaut[0] if defaut else None, etiquette_defaut=etiquette_defaut)

    def _champs(self, rendu: Rendu, attr: str, ou: str) -> None:
        sep = self.cat.rendus.get("separateur_valeurs", ", ")
        m = re.fullmatch(r"concat\((.*)\)", attr.strip(), re.S)
        if m:
            morceaux = [x.strip() for x in re.split(r",(?=(?:[^']*'[^']*')*[^']*$)", m.group(1))]
            champs = [x for x in morceaux if x.startswith('"')]
            seps = [x for x in morceaux if x.startswith("'")]
            if champs and len(champs) == len(seps) + 1 and all(s == "'" + sep.replace("'", "''") + "'" for s in seps):
                rendu.champs = [c[1:-1].replace('""', '"') for c in champs]
                return
        m = re.fullmatch(r'"((?:[^"]|"")+)"', attr.strip())
        if m:
            rendu.champs = [m.group(1).replace('""', '"')]
        elif re.fullmatch(r"[^\s()\"'|+*/-]+", attr.strip()):
            rendu.champs = [attr.strip()]
        elif attr.strip():
            rendu.expression = attr
            self.rapport.info(ou, f"Classement sur une expression QGIS : {attr!r}.")

    def _valeur(self, valeur: Optional[str], type_: Optional[str], nb_champs: int) -> list:
        if type_ == "NULL":
            return [None]
        if nb_champs > 1 and valeur is not None:
            # concat() de QGIS écrit une valeur vide pour un champ NULL : on la relit comme « pas de valeur ».
            # Un séparateur dans une valeur est rendu au dernier champ (souvent un libellé après un code).
            morceaux = valeur.split(self.cat.rendus.get("separateur_valeurs", ", "), nb_champs - 1)
            return [v if v != "" else None for v in morceaux]
        return [valeur]

    # -- symboles -------------------------------------------------------------
    def lire_symbole(self, s: Optional[ET.Element], ou: str) -> Optional[Symbole]:
        if s is None:
            return None
        genre = self.cat.genre_par_qgis(s.get("type", ""))
        if genre is None:
            self.rapport.perte(ou, f"Type de symbole QGIS « {s.get('type')} » non pris en charge.")
            return None
        symbole = Symbole(genre=genre, opacite=float(s.get("alpha") or 1))
        avant, self.conv.genre_symbole = self.conv.genre_symbole, genre
        try:
            return self._lire_couches(s, symbole, ou)
        finally:
            self.conv.genre_symbole = avant

    def _symbole_invisible(self, s: ET.Element) -> bool:
        """Symbole sans couche, ou avec seulement la couche invisible qu'écrit ecriture_qlr."""
        couches = s.findall("layer")
        if not couches:
            return True
        genre = self.cat.genre_par_qgis(s.get("type", ""))
        vide = self.cat.genre(genre).get("qgis_vide") if genre else None
        return bool(vide) and len(couches) == 1 and couches[0].get("class") == vide["classe"] and \
            proprietes_couche_xml(couches[0]) == vide["props"]

    def _lire_couches(self, s: ET.Element, symbole: Symbole, ou: str) -> Symbole:
        genre = symbole.genre
        enveloppes = self.cat.classes_enveloppes_qgis()
        couches_xml = s.findall("layer")
        vide = self.cat.genre(genre).get("qgis_vide")
        if vide and len(couches_xml) == 1 and couches_xml[0].get("class") == vide["classe"]:
            props = proprietes_couche_xml(couches_xml[0])
            if props == vide["props"]:  # exactement la couche écrite par ecriture_qlr, rien d'autre
                return symbole  # la couche invisible écrite pour un symbole sans couche (voir ecriture_qlr)
        a_lire = list(enumerate(couches_xml))
        while a_lire:
            i, couche = a_lire.pop(0)
            ou_c = f"{ou} > couche {i + 1}"
            classe = couche.get("class", "")
            props = self._noms_actuels(classe, proprietes_couche_xml(couche))
            actif = couche.get("enabled", "1") != "0"
            for effet in effets_actifs(couche) if actif else []:
                self.rapport.perte(ou_c, f"Effet QGIS non converti sur cette couche de symbole : {effet}.", _CONSEIL_EFFET)
            if classe in equivalences_qgis.CLASSES:
                memes = equivalences_qgis.equivalents(
                    couche, lambda c: self._noms_actuels(c.get("class", ""), proprietes_couche_xml(c)), self.conv, ou_c)
                if memes is not None:
                    a_lire[:0] = [(i, c) for c in memes]
                    continue
            bruts = dynamiques.proprietes_qgis(couche)
            bruts.pop("angle", None)  # converti en rotation selon un champ (voir _lire_rotation)
            consommees: set[str] = set()
            placement_entree = self.cat.placement_par_qgis(classe, props) if classe in enveloppes else None
            if placement_entree is not None:
                pprops, utilisees = lire_qgis(self.conv, placement_entree.get("proprietes", []), props.get, ou_c)
                self._non_utilisees(classe, props, utilisees, ou_c)
                placement = Placement(type=placement_entree["pivot"], props=pprops)
                if placement_entree.get("qgis_symbole_entier") and s.get("clip_to_extent", "1") != "0":
                    self.rapport.info(ou_c, "QGIS place ce marqueur sur la partie visible de la géométrie (« Découper les entités "
                                            "à l'emprise du canevas ») ; ArcGIS Pro, sur la géométrie entière : en zoomant, "
                                            "la position peut différer.")
                sous = self.lire_symbole(couche.find("symbol"), ou_c + " > marqueur")
                for cs in (sous.couches if sous else []):
                    cs.placement = placement
                    cs.actif = cs.actif and actif
                    cs.niveau = _niveau(couche)
                    symbole.couches.append(cs)
                if genre == "surface" and actif and s.get("force_rhr", "0") != "1" and self._depend_du_sens(pprops, sous):
                    self.rapport.avertir(ou_c, _SENS_DU_CONTOUR)
                self._dynamiques_restantes(bruts, consommees, ou_c)
                continue
            if classe in ("SvgMarker", "SVGFill"):
                if classe == "SvgMarker" and "size" not in bruts and self._nombre_svg(props.get("size"), 6) <= 0:
                    self.rapport.info(ou_c, "Marqueur SVG de taille nulle : QGIS ne le dessine pas, la couche n'est pas reprise.")
                    continue
                if classe == "SvgMarker":
                    cs, facteur = self._marqueur_svg(couche, props, ou_c)
                    nouvelles = [cs]
                else:
                    nouvelles, facteur = self._remplissage_svg(couche, props, ou_c), 1
                if nouvelles:
                    self._dynamiques(nouvelles[0], bruts, props, consommees, ou_c)
                    self._multiplier_taille(nouvelles[0], facteur, ou_c)
                for cs in nouvelles:
                    cs.actif = cs.actif and actif
                    cs.niveau = _niveau(couche)
                    symbole.couches.append(cs)
                self._dynamiques_restantes(bruts, consommees, ou_c)
                continue
            virtuelles = [(classe, props, couche.find("symbol"))]
            for d in self.cat.decompositions:
                if d["classe"] == classe and conditions_remplies(d.get("si"), props.get):
                    renomme = {d["renommer"].get(k, k): v for k, v in props.items() if k in d["renommer"]}
                    renomme.update(d.get("fixe", {}))
                    virtuelles.append((d["classe_cible"], renomme, None))
            for classe_v, props_v, sous_v in virtuelles:
                cs = self.lire_couche_symbole(classe_v, props_v, sous_v, ou_c)
                if cs is not None:
                    cs.actif = actif
                    cs.niveau = _niveau(couche)
                    self._dynamiques(cs, bruts, props_v, consommees, ou_c)
                    symbole.couches.append(cs)
            self._dynamiques_restantes(bruts, consommees, ou_c)
        return symbole

    def _depend_du_sens(self, placement: dict, marqueur: Optional[Symbole]) -> bool:
        """Vrai si des marqueurs posés le long d'un contour changent quand il est parcouru dans l'autre sens : ils sont
        décalés d'un côté, ou tournés avec lui sans être pareils à l'endroit et à l'envers."""
        couches = [cs for cs in (marqueur.couches if marqueur else []) if cs.actif]
        if "orienter" not in placement or not couches:
            return False
        return bool(placement.get("decalage")) or bool(placement["orienter"]) and any(
            cs.props.get("decalage_x") or cs.props.get("decalage_y") or not self._pareil_a_l_envers(cs) for cs in couches)

    def _pareil_a_l_envers(self, cs: CoucheSymbole) -> bool:
        """Vrai pour un cercle, un carré, une croix… : un demi-tour n'y change rien."""
        if cs.type == "marqueur_vectoriel":
            formes = [g["contours"] for g in cs.props.get("dessin") or []]
        else:
            forme = next((f for f in self.cat.formes["formes"] if f["qgis"] == cs.props.get("forme")), {})
            if cs.type != "marqueur_simple" or not forme.get("cim_geometrie"):
                return False
            formes = [contours_cim(forme["cim_geometrie"])]
        return all(ecart(c, [[appliquer((-1, 0, 0, -1, 0, 0), p) for p in contour] for contour in c]) < 0.05 for c in formes)

    # -- symboles SVG ---------------------------------------------------------
    def _marqueur_svg(self, couche: ET.Element, props: dict, ou: str) -> tuple[CoucheSymbole, float]:
        """SvgMarker → marqueur dessiné, ou cercle témoin si le SVG manque ; et le facteur entre la taille
        de QGIS (largeur du SVG) et la taille neutre (côté du carré du dessin)."""
        entree = self.cat.couche_pour_ecriture("marqueur_vectoriel", "qgis")
        communes = [p for p in entree["proprietes"] if p["type"] != "dessin"]
        valeurs, utilisees = lire_qgis(self.conv, communes, props.get, ou)
        taille = valeurs.get("taille") or 0
        fond, trait, largeur = self._peintures_svg(props, "outline_width_unit", ou)
        utilisees |= set(entree["qgis"].get("fixe", {}))
        utilisees |= {"name", "color", "outline_color", "outline_width", "outline_width_unit", "fill", "outline",
                      "outline-width", "parameters"}
        self._non_utilisees("SvgMarker", props, utilisees, ou)
        self._options_svg_non_reprises(couche, props, ou)
        try:
            dessin, facteur, _ = self._dessiner_svg(props.get("name", ""), fond, trait, largeur / taille if taille else 0, ou)
        except _SvgAbsent as e:
            self.rapport.perte(ou, f"Symbole SVG « {self._nom_svg(props.get('name', ''))} » {e} : "
                                   "remplacé par un cercle de même taille et de même couleur.", e.conseil)
            temoin = {"forme": "circle", "taille": taille, "couleur": fond}
            if largeur > 0:
                temoin.update(couleur_contour=trait, largeur_contour=largeur)
            if not _visible(fond) and not (largeur > 0 and _visible(trait)):  # un témoin doit se voir
                temoin.update(couleur_contour=[80, 80, 80, 255], largeur_contour=0.5)
            if "largeur_contour" in temoin:
                temoin.update(extremite="rond", jointure="rond")
            temoin.update({k: v for k, v in valeurs.items() if k != "taille"})
            return CoucheSymbole(type="marqueur_simple", props=temoin), 1
        valeurs.update(dessin=dessin, taille=round(taille * facteur, 6))
        return CoucheSymbole(type="marqueur_vectoriel", props=valeurs), facteur

    def _remplissage_svg(self, couche: ET.Element, props: dict, ou: str) -> list[CoucheSymbole]:
        """SVGFill → marqueur dessiné en grille (ArcGIS Pro n'a pas de remplissage SVG), puis, au-dessus,
        les couches du contour."""
        largeur_carreau = self._longueur_svg(props.get("width"), 20, props.get("pattern_width_unit"), ou)
        fond, trait, largeur = self._peintures_svg(props, "svg_outline_width_unit", ou)
        angle = (-self._nombre_svg(props.get("angle"), 0)) % 360
        utilisees = {"svgFile", "data", "width", "pattern_width_unit", "color", "outline_color", "outline_width",
                     "outline_width_unit", "svg_outline_width_unit", "angle", "parameters"}
        self._non_utilisees("SVGFill", props, utilisees, ou)
        self._options_svg_non_reprises(couche, props, ou)
        couches: list[CoucheSymbole] = []
        if largeur_carreau <= 0:
            self.rapport.perte(ou, "Remplissage SVG de largeur nulle : motif non converti.")
        else:
            nom = props.get("svgFile") or ""
            if not nom and props.get("data"):  # ancien format : le SVG en hexadécimal
                try:
                    nom = "base64:" + base64.b64encode(bytes.fromhex(props["data"])).decode("ascii")
                except ValueError:
                    pass
            pas_x = pas_y = max(largeur_carreau, 0.5)
            try:
                dessin, facteur, proportion = self._dessiner_svg(nom, fond, trait, largeur / largeur_carreau, ou)
                pas_y = round(max(largeur_carreau * proportion, 0.5), 6)  # un pas quasi nul bloquerait le dessin
                cs = CoucheSymbole(type="marqueur_vectoriel",
                                   props={"dessin": dessin, "taille": round(largeur_carreau * facteur, 6), "angle": angle})
                self.rapport.info(ou, "Remplissage SVG écrit en grille de marqueurs dessinés (ArcGIS Pro n'a pas de "
                                      "remplissage SVG) : même dessin, la position du motif peut différer.")
            except _SvgAbsent as e:
                self.rapport.perte(ou, f"Symbole SVG « {self._nom_svg(nom)} » {e} : remplacé par un semis de points de "
                                       "même couleur.", e.conseil)
                diametre = round(min(max(largeur_carreau / 8, 1.5), 4), 6)
                pas_x = pas_y = min(pas_x, _PAS_TEMOIN)  # au pas du motif, un grand carreau ne laisserait rien voir
                cs = CoucheSymbole(type="marqueur_simple", props={
                    "forme": "circle", "taille": diametre, "angle": 0,
                    "couleur": fond if _visible(fond) else [80, 80, 80, 255]})
            cs.placement = Placement(type="grille_surface", props={
                "pas_x": pas_x, "pas_y": pas_y, "angle": angle, "decoupage": "decouper"})
            couches.append(cs)
        contour = self.lire_symbole(couche.find("symbol"), ou + " > sous-symbole")
        for cs in (contour.couches if contour else []):
            if contour.opacite < 1:  # opacité du symbole de contour : reportée sur ses couleurs
                for cle, valeur in cs.props.items():
                    if "couleur" in cle and isinstance(valeur, list) and len(valeur) == 4:
                        cs.props[cle] = [*valeur[:3], round(valeur[3] * contour.opacite)]
            couches.append(cs)
        return couches

    @staticmethod
    def _nombre_svg(texte: Optional[str], defaut: float) -> float:
        try:
            x = float(texte)
        except (TypeError, ValueError):
            return defaut
        return x if abs(x) <= 1e9 else defaut  # écarte aussi « nan » et « inf »

    def _longueur_svg(self, texte: Optional[str], defaut: float, unite: Optional[str], ou: str) -> float:
        """Longueur en points (« defaut » est la valeur de QGIS, en millimètres) ; zéro reste zéro, sans message."""
        x = self._nombre_svg(texte, defaut)
        return round(self.conv.vers_points(x, unite, ou), 6) if x > 0 else 0

    def _peintures_svg(self, props: dict, cle_unite: str, ou: str) -> tuple[list, list, float]:
        """Couleur, couleur de contour et épaisseur du contour (pt) qui remplacent les « param(…) » du SVG."""
        fond = self.conv.couleur_qgis_vers_pivot(props.get("color") or props.get("fill")) or [0, 0, 0, 255]
        trait = self.conv.couleur_qgis_vers_pivot(props.get("outline_color") or props.get("outline")) or [35, 35, 35, 255]
        largeur = self._longueur_svg(props.get("outline_width", props.get("outline-width")), 0.2,
                                     props.get(cle_unite) or props.get("outline_width_unit"), ou)
        return fond, trait, largeur

    def _options_svg_non_reprises(self, couche: ET.Element, props: dict, ou: str) -> None:
        parametres = couche.find("Option/Option[@name='parameters']")
        if parametres is not None and len(parametres):
            self.rapport.avertir(ou, "Paramètres nommés du SVG non repris : le SVG garde ses valeurs par défaut.")
        if props.get("fixedAspectRatio") not in (None, "", "0"):
            self.rapport.avertir(ou, "Proportions forcées du symbole SVG non reprises : le dessin garde les siennes.")
        if any(props.get(f"{sens}_anchor_point", "1") != "1" for sens in ("horizontal", "vertical")):
            self.rapport.avertir(ou, "Point d'ancrage du symbole SVG non repris : le dessin est centré sur le point.")

    @staticmethod
    def _nom_svg(nom: str) -> str:
        """Nom montré dans le rapport : jamais le chemin."""
        if not nom.strip():
            return "sans nom"
        if nom.strip().startswith("base64:"):
            return "intégré au fichier"
        return "".join(c for c in nom_court(nom) if c.isprintable())[:80] or "sans nom"

    def _chercher_svg(self, nom: str) -> Optional[bytes]:
        if nom not in self._svg_trouves:
            try:
                self._svg_trouves[nom] = self.svg(nom) if self.svg else None
            except Exception:  # résolveur fourni par l'appelant : une panne ne doit pas arrêter la conversion
                self._svg_trouves[nom] = None
        return self._svg_trouves[nom]

    def _dessiner_svg(self, nom: str, fond: list, trait: list, largeur: float, ou: str) -> tuple[list, float, float]:
        """Nom d'un SVG (ou son contenu « base64: ») → (dessin, facteur, proportion). largeur : épaisseur du
        contour / largeur du SVG. Lève _SvgAbsent."""
        nom = nom.strip()
        contenu = None
        if nom.startswith("base64:"):
            try:
                contenu = base64.b64decode(nom[len("base64:"):])
            except ValueError as e:
                raise _SvgAbsent("illisible ou refusé (SVG illisible)") from e
        elif est_reseau(nom):  # le chemin n'est jamais ouvert : seul le nom du fichier est cherché
            contenu = self._chercher_svg(nom_court(nom))
        elif est_distant(nom):
            raise _SvgAbsent("désigné par une adresse web (jamais ouverte)")
        elif nom:
            contenu = self._chercher_svg(nom)
        if contenu is None:
            raise _SvgAbsent("introuvable")
        if len(contenu) > TAILLE_MAX:
            raise _SvgAbsent("illisible ou refusé (plus de 1 Mo)")
        cle = (contenu, tuple(fond), tuple(trait), round(largeur, 6))
        if cle not in self._svg_dessins:
            try:
                self._svg_dessins[cle] = dessin_svg.depuis_svg(xml_sur.lire(contenu),
                                                               {"fond": fond, "trait": trait, "largeur": largeur}, self._budget_svg)
            except DessinRefuse as e:
                self._svg_dessins[cle] = f"illisible ou refusé ({e})"
            except xml_sur.XmlRefuse:
                self._svg_dessins[cle] = "illisible ou refusé (XML refusé)"
            # ET.ParseError est une SyntaxError ; un encodage inconnu, une LookupError
            except (ValueError, ArithmeticError, SyntaxError, LookupError, RecursionError, TypeError, AttributeError):
                self._svg_dessins[cle] = "illisible ou refusé (SVG illisible)"
        resultat = self._svg_dessins[cle]
        if isinstance(resultat, str):
            raise _SvgAbsent(resultat)
        dessin, facteur, proportion, notes = resultat
        court = self._nom_svg(nom)
        for note in notes:
            signaler = self.rapport.perte if note.startswith(_NOTES_PERDUES) else self.rapport.avertir
            signaler(ou, f"Symbole SVG « {court} » : {note}.")
        if not dessin:
            raise _SvgAbsent("sans aucun dessin repris")
        points = sum(len(contour) for g in dessin for contour in g["contours"])
        if self._points_svg + points > _MAX_POINTS_SVG:
            raise _SvgAbsent("trop détaillé pour ce fichier (plus de 200 000 points de dessin en tout)")
        self._points_svg += points
        return dessin, facteur, proportion

    def _multiplier_taille(self, cs: CoucheSymbole, facteur: float, ou: str) -> None:
        """Taille calculée pour chaque entité : comptée en côté du carré du dessin, comme la taille fixe."""
        if "taille" not in cs.dynamiques:
            return
        try:
            cs.dynamiques["taille"] = dynamiques.multiplier(cs.dynamiques["taille"], facteur)
        except dynamiques.NonConvertible as e:
            del cs.dynamiques["taille"]
            self.rapport.perte(ou, f"Taille définie par les données d'un symbole SVG non convertie ({e}) : "
                                   "la valeur fixe est gardée.")

    def _dynamiques(self, cs: CoucheSymbole, bruts: dict, props: dict, consommees: set, ou: str) -> None:
        """Propriétés définies par les données de la couche QGIS que la couche neutre sait porter."""
        correspondances = dynamiques.correspondances(self.cat, cs.type)
        if not correspondances or not bruts:
            return
        entree = self.cat.couche_pour_ecriture(cs.type, "qgis") or {}
        definitions = {p["nom"]: p for p in entree.get("proprietes", [])}
        for nom, c in correspondances.items():
            brut = bruts.get(c["qgis"])
            if brut is None:
                continue
            consommees.add(c["qgis"])
            m = re.fullmatch(r"project_color\s*\(\s*'([^']*#([0-9A-Fa-f]{6}))'\s*\)", brut["expression"].strip())
            if m and not brut.get("transformateur") and cs.props.get(nom) == [*bytes.fromhex(m.group(2)), 255]:
                self.rapport.avertir(ou, f"Couleur du projet QGIS « {m.group(1)} » : le lien avec le projet n'est pas repris, la couleur "
                                         "enregistrée dans le fichier (la même) est fixe.")
                continue
            p = definitions.get(nom, {})
            unite = props.get(p["qgis_unite"]) if p.get("qgis_unite") else None
            try:
                dyn = dynamiques.depuis_qgis(self.conv, brut, p.get("type", ""), unite, ou)
                if nom == "taille":  # taille d'une image : largeur dans QGIS, hauteur dans ArcGIS
                    dyn = dynamiques.multiplier(dyn, 1 / (largeur_image(entree.get("proprietes", []), cs.props) or 1))
                cs.dynamiques[nom] = dyn
            except dynamiques.NonConvertible as e:
                self.rapport.perte(ou, f"Propriété « {c['qgis']} » définie par les données dans QGIS ({brut['expression']}) : "
                                       f"non convertie ({e}), la valeur fixe est gardée.",
                                   "À refaire dans ArcGIS Pro par une expression Arcade sur la propriété du symbole.")
        if cs.type == "marqueur_simple" and "largeur_contour" in cs.dynamiques:  # cercle témoin d'un SVG absent
            cs.props.setdefault("extremite", "rond")
            cs.props.setdefault("jointure", "rond")

    def _dynamiques_restantes(self, bruts: dict, consommees: set, ou: str) -> None:
        for nom, brut in bruts.items():
            if nom not in consommees:
                self.rapport.perte(ou, f"Propriété « {nom} » définie par les données dans QGIS ({brut['expression']}) : "
                                       "non convertie, la valeur fixe est gardée.",
                                   "À refaire dans ArcGIS Pro par une expression Arcade sur la propriété du symbole.")

    def _noms_actuels(self, classe: str, props: dict) -> dict:
        """Renomme les anciennes options QGIS (« outline_color » d'un trait…) selon
        symboles.json « anciens_noms_qgis ». QGIS ne lit l'ancien nom que si l'actuel manque."""
        anciens = self.cat.d["symboles"].get("anciens_noms_qgis", {}).get(classe)
        if not anciens:
            return props
        props = dict(props)
        for actuel, noms in anciens.items():
            for nom in noms:
                if nom in props:
                    valeur = props.pop(nom)
                    props.setdefault(actuel, valeur)
        return props

    def lire_couche_symbole(self, classe: str, props: dict, sous: Optional[ET.Element], ou: str) -> Optional[CoucheSymbole]:
        entree = self.cat.couche_par_qgis(classe, props)
        if entree is None:
            self.rapport.perte(ou, f"Couche de symbole QGIS « {classe} » non convertie.",
                               "Ajouter la correspondance dans catalogues/symboles.json.")
            return None
        if entree.get("pivot") is None:
            return None
        message = entree.get("avertissement_qgis") or (entree.get("avertissement") if entree.get("sens") == "lecture_qgis" else None)
        if message:
            self.rapport.avertir(ou, message.format(**props) if "{" in message else message)
        valeurs, utilisees = lire_qgis(self.conv, entree.get("proprietes", []), props.get, ou)
        utilisees |= set(entree["qgis"].get("fixe", {}))
        self._non_utilisees(classe, props, utilisees, ou)
        cs = CoucheSymbole(type=entree["pivot"], props=valeurs)
        if entree.get("sous_symbole"):
            cs.sous_symbole = self.lire_symbole(sous, ou + " > sous-symbole")
        return cs

    def _non_utilisees(self, classe: str, props: dict, utilisees: set[str], ou: str) -> None:
        for cle, valeur in props.items():
            if cle in utilisees or self.cat.ignore("qgis", cle, valeur, classe) or est_trivial(valeur):
                continue
            if self.cat.visible("qgis", cle, classe):
                self.rapport.avertir(ou, f"Propriété QGIS « {cle} » de {classe} ({valeur[:40]}) non convertie : le dessin "
                                         "dans ArcGIS Pro sera différent.", "Voir docs/limites.md.")
                continue
            self.rapport.info(ou, f"Propriété QGIS « {cle} » de {classe} sans correspondance ({valeur[:40]}).",
                              "Si elle compte pour le rendu, l'ajouter dans le catalogue, ou l'ignorer dans catalogues/ignorer.json.")

    # -- étiquettes -----------------------------------------------------------------
    def lire_etiquettes(self, lab: ET.Element, geometrie: str, ou: str) -> list[ClasseEtiquette]:
        t = lab.get("type")
        if t == "simple":
            reglage = lab.find("settings")
            return [self._classe_etiquette(reglage, "Classe 1", None, True, geometrie, ou)] if reglage is not None else []
        if t == "rule-based":
            classes: list[ClasseEtiquette] = []
            racine = lab.find("rules")
            if racine is not None:
                self._regles(racine, None, True, classes, geometrie, ou)
            return classes
        self.rapport.perte(ou, f"Type d'étiquetage QGIS « {t} » non pris en charge.")
        return []

    def _regles(self, parent: ET.Element, filtre_parent: Optional[str], actif_parent: bool,
                classes: list, geometrie: str, ou: str) -> None:
        for regle in parent.findall("rule"):
            filtre = (regle.get("filter") or "").strip() or None
            if regle.get("filter") == "ELSE":
                self.rapport.avertir(ou, "Règle d'étiquettes « sinon » (ELSE) convertie sans filtre.")
                filtre = None
            if filtre_parent and filtre:
                filtre = f"({filtre_parent}) AND ({filtre})"
            else:
                filtre = filtre or filtre_parent
            actif = actif_parent and regle.get("active", "1") != "0"
            if regle.get("scalemindenom") or regle.get("scalemaxdenom"):
                self.rapport.avertir(ou, "Échelles fixées sur une règle d'étiquettes : seules les échelles du réglage sont reprises.")
            reglage = regle.find("settings")
            if reglage is not None:
                classes.append(self._classe_etiquette(reglage, regle.get("description") or f"Classe {len(classes) + 1}",
                                                      filtre, actif, geometrie, ou))
            self._regles(regle, filtre, actif, classes, geometrie, ou)

    def _classe_etiquette(self, reglage: ET.Element, nom: str, filtre: Optional[str], actif: bool,
                          geometrie: str, ou: str) -> ClasseEtiquette:
        props, _ = lire_qgis(self.conv, self.cat.etiquettes["proprietes"], ProprietesXml(reglage).get, f"{ou} « {nom} »", geometrie)
        if not actif:
            props["visible"] = False
        if reglage.find("background") is not None and reglage.find("background").get("shapeDraw") == "1":
            self.rapport.perte(f"{ou} « {nom} »", "Fond (cadre) des étiquettes non converti.")
        return ClasseEtiquette(nom=nom, filtre=filtre, props=props)


def _angle_defini(couche: ET.Element) -> Optional[str]:
    """Expression de l'angle défini par les données d'une couche de symbole QGIS (sens horaire),
    sans l'angle propre du marqueur que QGIS y ajoute ; None s'il n'y en a pas."""
    expression = None
    for carte in couche.iter("Option"):
        if carte.get("name") == "angle" and carte.get("type") == "Map":
            o = {x.get("name"): x.get("value") for x in carte.findall("Option")}
            if o.get("active") == "true":
                expression = o.get("expression") if o.get("type") == "3" else \
                    ('"' + (o.get("field") or "").replace('"', '""') + '"' if o.get("type") == "2" and o.get("field") else None)
            break
    if expression is None:
        p = {x.get("k"): x.get("v") for x in couche.findall("prop")}
        if p.get("angle_dd_active") == "1":
            expression = p.get("angle_dd_expression") if p.get("angle_dd_useexpr") == "1" else \
                ('"' + p["angle_dd_field"].replace('"', '""') + '"' if p.get("angle_dd_field") else None)
    if not expression or not expression.strip():
        return None
    propre = next((o.get("value") for o in couche.findall("Option/Option") if o.get("name") == "angle"), None) or \
        next((x.get("v") for x in couche.findall("prop") if x.get("k") == "angle"), None)
    m = re.fullmatch(r"\s*\((.*)\)\s*\+\s*(-?[\d.]+)\s*", expression)
    if m and propre and abs(float(m.group(2)) - float(propre)) < 1e-9:
        return m.group(1).strip()
    return expression.strip()
