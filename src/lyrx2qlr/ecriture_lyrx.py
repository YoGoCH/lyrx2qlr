"""Écriture d'un fichier .lyrx (ArcGIS Pro, JSON « CIM ») depuis le modèle neutre."""
from __future__ import annotations

import json
from typing import Optional

from . import chaleur, chemins, dessins, dynamiques, groupes, json_indente, raster, services, sources
from .catalogue import Catalogue
from .ecriture_qlr import identifiant
from .modele import Classe, ClasseEtiquette, Couche, CoucheSymbole, Document, Rendu, Symbole
from .proprietes import Convertisseur, ecrire_lyrx
from .rapport import Rapport

_GEOM_MAPLEX = {"point": "Point", "ligne": "Line", "surface": "Polygon"}


def _attenuer_couleurs(objet, opacite: float) -> None:
    """Multiplie l'opacité (dernière valeur, de 0 à 100) de toutes les couleurs CIM trouvées dans objet."""
    if isinstance(objet, dict):
        valeurs = objet.get("values")
        if str(objet.get("type", "")).endswith("Color") and isinstance(valeurs, list) and valeurs:
            objet["values"] = valeurs[:-1] + [round(float(valeurs[-1]) * opacite, 2)]
            return
        for v in objet.values():
            _attenuer_couleurs(v, opacite)
    elif isinstance(objet, list):
        for v in objet:
            _attenuer_couleurs(v, opacite)


def _nom_niveau(niveau: int, classe: int) -> str:
    """Nom d'une couche de symbole ArcGIS pour le dessin par niveaux (ArcGIS écrit « Level_0 »…).

    Un nom par niveau ET par classe : dans un même niveau, QGIS dessine classe par classe (la dernière
    au-dessus), alors qu'ArcGIS dessine ensemble, dans l'ordre des entités, toutes les couches qui
    portent le même nom (mesuré en v1.13.1 : tronçons de rives au 1:500 000, couleurs mêlées)."""
    return f"Level_{niveau}_classe_{classe}"


class EcrivainLyrx:
    def __init__(self, catalogue: Catalogue, rapport: Rapport):
        self.cat = catalogue
        self.rapport = rapport
        self.conv = Convertisseur(catalogue, rapport)
        self._niveaux: Optional[set[tuple[int, int]]] = None  # (niveau, classe) rencontrés (dessin par niveaux)
        self._classe = 0  # rang du symbole de classe en cours d'écriture
        self._profondeur = 0  # 0 : symbole d'une classe ; 1 et plus : sous-symbole
        self._remplacements: Optional[list] = None  # « primitiveOverrides » du symbole en cours d'écriture

    def ecrire(self, doc: Document) -> bytes:
        ecr = self.cat.formats["lyrx"]["ecriture"]
        definitions = []
        uris: list = []

        def ouvrir(liste: list, g) -> list:
            uri = f"CIMPATH=map/{identifiant(g.nom, 'groupe' + str(g.rang)).lower()}.json"
            liste.append(uri)
            definition = {"type": "CIMGroupLayer", "name": g.nom, "uRI": uri, "expanded": g.deplie, "layerType": "Operational",
                          "showLegends": True, "visibility": g.visible, "displayCacheType": "None", "maxDisplayCacheAge": 5,
                          "showPopups": True, "serviceLayerID": -1, "refreshRate": -1, "refreshRateUnit": "esriTimeUnitsSeconds",
                          "blendingMode": "Alpha", "allowDrapingOnIntegratedMesh": True, "layers": []}
            definitions.append(definition)
            return definition["layers"]

        for i, (couche, liste) in enumerate(groupes.parcourir(doc, uris, ouvrir)):
            uri = f"CIMPATH=map/{identifiant(couche.nom, str(i)).lower()}.json"
            liste.append(uri)
            if couche.raster is not None or couche.service is not None:
                module = raster if couche.raster is not None else services
                definitions.append(module.ecrire_lyrx(self.conv, couche, uri, f"Couche « {couche.nom} »"))
            else:
                definitions.append(self.ecrire_couche(couche, uri))
        document = {"type": "CIMLayerDocument", "version": ecr["version"], "build": ecr["build"],
                    "layers": uris, "layerDefinitions": definitions}
        return json_indente.ecrire(document).encode("utf-8")

    # -- couche ---------------------------------------------------------------
    def ecrire_couche(self, couche: Couche, uri: str) -> dict:
        ou = f"Couche « {couche.nom} »"
        c = self.cat.modele("lyrx_couche_entites.json")
        c["name"] = couche.nom
        c["uRI"] = uri
        c["visibility"] = couche.visible
        if couche.opacite < 1:
            c["transparency"] = round((1 - couche.opacite) * 100, 2)
        if couche.echelle_min:
            c["minScale"] = couche.echelle_min
        if couche.echelle_max:
            c["maxScale"] = couche.echelle_max
        # Sans échelle de référence dans QGIS, les symboles gardent leur taille à toutes les échelles :
        # ArcGIS doit alors ignorer l'échelle de référence de la carte, sinon ils rétrécissent en dézoomant.
        c["scaleSymbols"] = bool(couche.echelle_symboles)
        if couche.echelle_symboles:
            n = f"{couche.echelle_symboles:,.0f}".replace(",", " ")
            self.rapport.avertir(ou, f"Dans QGIS, les symboles sont calés sur l'échelle 1:{n} (ils grandissent en zoomant). "
                                     "Le .lyrx ne peut pas porter cette échelle : dans ArcGIS Pro, la donner à la carte "
                                     f"(« Propriétés de la carte » > « Général » > « Échelle de référence » : 1:{n}).")
        table = c["featureTable"]
        table["dataConnection"] = self._source(couche, ou)
        if couche.champ_affichage:
            table["displayField"] = couche.champ_affichage
        else:
            del table["displayField"]
        if couche.filtre:
            table["definitionExpression"], _ = self.conv.expr.depuis_qgis(couche.filtre, "SQL", ou + " > filtre")
        table["fieldDescriptions"] = [
            {"type": "CIMFieldDescription", "alias": alias, "fieldName": champ, "visible": True, "searchMode": "Exact"}
            for champ, alias in couche.alias.items()]
        if couche.rendu:
            self._niveaux = set() if couche.rendu.niveaux else None
            self._classe = 0
            try:
                c["renderer"] = self.ecrire_rendu(couche.rendu, couche.geometrie, ou + " > rendu")
            finally:
                niveaux, self._niveaux = self._niveaux, None
            if couche.rendu.rotation_expression and couche.rendu.type != "aucun":
                c["renderer"]["visualVariables"] = [self._rotation(couche.rendu, ou + " > rendu > rotation")]
            if niveaux:
                # ArcGIS : liste des niveaux, celui dessiné au-dessus en premier.
                c["symbolLayerDrawing"] = {
                    "type": "CIMSymbolLayerDrawing",
                    "symbolLayers": [{"type": "CIMSymbolLayerIdentifier", "symbolLayerName": _nom_niveau(n, k)}
                                     for n, k in sorted(niveaux, reverse=True)],
                    "useSymbolLayerDrawing": True}
        else:
            del c["renderer"]
        c["labelVisibility"] = bool(couche.etiquettes_actives and couche.etiquettes)
        c["labelClasses"] = [self.ecrire_etiquette(k, couche.geometrie, f"{ou} > étiquettes « {k.nom} »") for k in couche.etiquettes]
        return c

    def _rotation(self, rendu: Rendu, ou: str) -> dict:
        """Rotation selon un champ : variable visuelle de rotation (axe Z) d'ArcGIS."""
        texte, _ = self.conv.expr.depuis_qgis(rendu.rotation_expression, "Arcade", ou)
        types = {v: k for k, v in self.cat.rendus.get("variables_visuelles_lyrx", {}).get("types_rotation", {}).items()}
        rien = {"type": "CIMVisualVariableInfo", "randomMax": 360, "visualVariableInfoType": "None"}
        return {"type": "CIMRotationVisualVariable", "visualVariableInfoX": dict(rien), "visualVariableInfoY": dict(rien),
                "visualVariableInfoZ": {"type": "CIMVisualVariableInfo", "randomMax": 360, "visualVariableInfoType": "Expression",
                                        "valueExpressionInfo": {"type": "CIMExpressionInfo", "title": "Custom",
                                                                "expression": texte, "returnType": "Default"}},
                "rotationTypeZ": types.get(rendu.rotation_type, "Geographic")}

    def _source(self, couche: Couche, ou: str) -> dict:
        return sources.ecrire_lyrx(self.cat, self.rapport, couche, ou)

    # -- rendu ----------------------------------------------------------------
    def ecrire_rendu(self, rendu: Rendu, geometrie: str, ou: str) -> dict:
        type_cim = self.cat.rendu(rendu.type)["lyrx"]
        if rendu.type == "aucun":
            genre = geometrie if geometrie in ("point", "ligne", "surface") else "point"
            if genre != geometrie:
                self.rapport.avertir(ou, "« Aucun symbole » sur une couche de géométrie inconnue : symbole vide de points écrit.",
                                     "Si la couche n'est pas ponctuelle, ArcGIS Pro peut refuser le symbole : en choisir un vide.")
            self.rapport.info(ou, "Rendu QGIS « Aucun symbole » : ArcGIS Pro reçoit un symbole unique vide "
                                  "(rien n'est dessiné, les étiquettes restent).")
            return {"type": type_cim, "patch": "Default", "symbol": self.reference(Symbole(genre=genre), genre, ou), "label": ""}
        if rendu.type == "unique":
            classe = rendu.classes[0] if rendu.classes else Classe(rendu.symbole_defaut)
            return {"type": type_cim, "patch": "Default", "symbol": self.reference(classe.symbole, geometrie, ou), "label": classe.etiquette}
        if rendu.type == "chaleur":
            return {"type": type_cim, **chaleur.ecrire_lyrx(self.conv, rendu.chaleur)}
        r: dict = {"type": type_cim}
        if rendu.type == "categories":
            classes = []
            for k in rendu.classes:
                valeurs = [{"type": "CIMUniqueValue", "fieldValues": [self._valeur(v, ou) for v in tuple_]} for tuple_ in (k.valeurs or [[""]])]
                classes.append({"type": "CIMUniqueValueClass", "label": k.etiquette, "patch": "Default",
                                "symbol": self.reference(k.symbole, geometrie, f"{ou} > classe « {k.etiquette} »"),
                                "values": valeurs, "visible": k.visible,
                                **self._autres_symboles(k, geometrie, f"{ou} > classe « {k.etiquette} »")})
            r.update({"defaultLabel": rendu.etiquette_defaut,
                      "defaultSymbol": self.reference(rendu.symbole_defaut, geometrie, ou + " > autres valeurs"),
                      "defaultSymbolPatch": "Default", "fields": list(rendu.champs),
                      "groups": [{"type": "CIMUniqueValueGroup", "classes": classes, "heading": ", ".join(rendu.champs)}],
                      "useDefaultSymbol": rendu.symbole_defaut is not None, "polygonSymbolColorTarget": "Fill"})
            if rendu.expression:
                texte, _ = self.conv.expr.depuis_qgis(rendu.expression, "Arcade", ou)
                r["valueExpressionInfo"] = {"type": "CIMExpressionInfo", "title": "Expression", "expression": texte, "returnType": "Default"}
            return r
        # classes de valeurs
        breaks = []
        precedent: Optional[float] = None
        if any(abs(x) == float("inf") for k in rendu.classes for x in (k.min, k.max) if x is not None):
            self.rapport.info(ou, "Classe ouverte (borne « inf » de QGIS) : borne écrite au plus grand nombre "
                                  "qu'accepte ArcGIS Pro.")
        for k in rendu.classes:
            if precedent is not None and k.min is not None and abs(k.min - precedent) > 1e-9:
                self.rapport.avertir(ou, f"Classe « {k.etiquette} » : ArcGIS ne connaît que des classes contiguës ; la borne basse {k.min:g} devient {precedent:g}.")
            symbole = k.symbole
            if not k.visible and symbole is not None:
                # ArcGIS Pro ne sait pas masquer une classe de valeurs : un symbole vide garde le même dessin.
                self.rapport.avertir(ou, f"Classe « {k.etiquette} » masquée dans QGIS : ArcGIS Pro ne sait pas masquer "
                                         "une classe de valeurs, elle reçoit un symbole vide (même dessin).")
                symbole = Symbole(symbole.genre, [])
            breaks.append({"type": "CIMClassBreak", "label": k.etiquette, "patch": "Default",
                           "symbol": self.reference(symbole, geometrie, f"{ou} > classe « {k.etiquette} »"),
                           "upperBound": _borne(k.max),
                           **(self._autres_symboles(k, geometrie, f"{ou} > classe « {k.etiquette} »") if k.visible else {})})
            precedent = k.max
        methode, _ = self.conv.liste_depuis_pivot("methodes_classification", "lyrx", rendu.methode or "manuelle", ou)
        type_classes = self.cat.rendus.get("classe_type_lyrx", "GraduatedColor")
        # ArcGIS n'accepte un poids d'obstacle aux étiquettes que pour les symboles proportionnels (relecture du lot 2)
        r.update({"barrierWeight": "High" if type_classes == "GraduatedSymbol" else "None", "breaks": breaks, "classBreakType": type_classes,
                  "classificationMethod": methode or "Manual", "field": rendu.champs[0] if rendu.champs else "",
                  "minimumBreak": _borne(rendu.classes[0].min) if rendu.classes else 0,
                  "numberFormat": {"type": "CIMNumericFormat", "alignmentOption": "esriAlignRight", "alignmentWidth": 0,
                                   "roundingOption": "esriRoundNumberOfDecimals", "roundingValue": 6, "zeroPad": True},
                  "showInAscendingOrder": True, "heading": rendu.champs[0] if rendu.champs else "", "sampleSize": 10000,
                  "defaultSymbolPatch": "Default", "polygonSymbolColorTarget": "Fill", "normalizationType": "Nothing",
                  "useExclusionSymbol": False})
        if rendu.expression:
            texte, _ = self.conv.expr.depuis_qgis(rendu.expression, "Arcade", ou)
            r["valueExpressionInfo"] = {"type": "CIMExpressionInfo", "title": "Expression", "expression": texte, "returnType": "Default"}
        return r

    def _valeur(self, v: Optional[str], ou: str) -> str:
        if v is None:
            brut, _ = self.conv.liste_depuis_pivot("valeurs_speciales", "lyrx", None, ou)
            return brut or "<Null>"
        return str(v)

    # -- symboles -------------------------------------------------------------
    def reference(self, symbole: Optional[Symbole], geometrie: str, ou: str) -> Optional[dict]:
        if symbole is None:
            return None
        avant, self._remplacements = self._remplacements, []
        try:
            ref = {"type": "CIMSymbolReference", "symbol": self.symbole(symbole, ou)}
            if self._remplacements:
                ref["primitiveOverrides"] = self._remplacements
        finally:
            self._remplacements = avant
        if symbole.echelle_min:
            ref["minScale"] = symbole.echelle_min
        if symbole.echelle_max:
            ref["maxScale"] = symbole.echelle_max
        return ref

    def _autres_symboles(self, classe: Classe, geometrie: str, ou: str) -> dict:
        """Symboles de la classe à d'autres échelles (« alternateSymbols » d'ArcGIS Pro)."""
        if not classe.variantes:
            return {}
        return {"alternateSymbols": [self.reference(s, geometrie, ou) for s in classe.variantes]}

    def symbole(self, symbole: Symbole, ou: str) -> dict:
        type_cim = self.cat.genre(symbole.genre)["lyrx"]
        couches = []
        if self._profondeur == 0:
            self._classe += 1
        classe = self._classe
        for i, cs in enumerate(symbole.couches):
            self._profondeur += 1
            try:
                cim = self.couche_symbole(cs, symbole.genre, f"{ou} > couche {i + 1}")
            finally:
                self._profondeur -= 1
            if cim is not None:
                if self._niveaux is not None and self._profondeur == 0:
                    niveau = cs.niveau or 0
                    cim["name"] = _nom_niveau(niveau, classe)
                    self._niveaux.add((niveau, classe))
                couches.append(cim)
        couches.reverse()  # CIM : la première couche est dessinée au-dessus
        s: dict = {"type": type_cim, "symbolLayers": couches}
        if symbole.genre == "point":
            s.update({"haloSize": 1, "scaleX": 1, "angleAlignment": "Display"})
        if symbole.opacite < 1:
            # ArcGIS n'a pas d'opacité propre à un symbole : on la reporte sur chaque couleur (même dessin
            # pour des couches qui ne se chevauchent pas ; leurs superpositions laissent un peu plus voir le dessous).
            _attenuer_couleurs(couches, symbole.opacite)
            self.rapport.info(ou, f"Opacité du symbole ({symbole.opacite:g}) reportée sur la transparence de chacune de ses couleurs.")
        return s

    def couche_symbole(self, cs: CoucheSymbole, genre: str, ou: str) -> Optional[dict]:
        entree = self.cat.couche_pour_ecriture(cs.type, "lyrx")
        if entree is None:
            self.rapport.perte(ou, f"Couche de symbole « {cs.type} » sans équivalent ArcGIS Pro.",
                               "Ajouter la correspondance dans catalogues/symboles.json.")
            return None
        objet = chemins.copie(entree["lyrx"].get("modele") or {"type": entree["lyrx"]["type"]})
        ecrire_lyrx(self.conv, entree.get("proprietes", []), cs.props, objet, ou)
        objet["enable"] = cs.actif
        if entree.get("sous_symbole"):
            sous = cs.sous_symbole or Symbole(genre=entree["sous_symbole"]["genre"])
            chemins.ecrire(objet, entree["sous_symbole"]["lyrx"], self.symbole(sous, ou + " > sous-symbole"))
        if cs.placement is not None and genre != "point":
            p = self.cat.placement(cs.placement.type)
            if p is None:
                self.rapport.perte(ou, f"Placement « {cs.placement.type} » sans équivalent ArcGIS Pro.")
            else:
                mp = chemins.copie(p["lyrx"].get("modele") or {"type": p["lyrx"]["type"]})
                ecrire_lyrx(self.conv, p.get("proprietes", []), cs.placement.props, mp, ou + " > placement")
                objet["markerPlacement"] = mp
        self._dynamiques(cs, entree, objet, ou)
        return chemins.nettoyer_facultatifs(objet)

    def _dynamiques(self, cs: CoucheSymbole, entree: dict, objet: dict, ou: str) -> None:
        """Propriétés calculées pour chaque entité → propriétés du symbole reliées à une expression Arcade."""
        if not cs.dynamiques:
            return
        correspondances = dynamiques.correspondances(self.cat, cs.type)
        definitions = {p["nom"]: p for p in entree.get("proprietes", [])}
        for nom, dyn in cs.dynamiques.items():
            c = correspondances.get(nom)
            cible = (chemins.lire(objet, c["lyrx_objet"]) if c.get("lyrx_objet") else objet) if c else None
            if c is None or not isinstance(cible, dict) or self._remplacements is None:
                self.rapport.perte(ou, f"Propriété « {nom} » calculée pour chaque entité ({dyn.expression}) : non convertie.")
                continue
            dessin = cs.props.get("dessin") or []
            if nom == "taille" and any(g.get("fixe") for g in dessin) and not dessins.traits_fixes(dessin):
                self.rapport.avertir(ou, "Taille du symbole SVG définie par les données : dans ArcGIS Pro, l'épaisseur du contour "
                                         "grandit avec le symbole (dans QGIS, une partie des traits garde la sienne).")
            try:
                texte = dynamiques.vers_arcade(self.conv, dyn, definitions.get(nom, {}).get("type", ""), cs.props.get(nom), ou)
            except dynamiques.NonConvertible as e:
                self.rapport.perte(ou, f"Propriété « {c['qgis']} » définie par les données dans QGIS ({dyn.expression}) : "
                                       f"non convertie ({e}), la valeur fixe est gardée.",
                                   "À refaire dans ArcGIS Pro par une expression Arcade sur la propriété du symbole.")
                continue
            self.rapport.info(ou, f"Propriété « {c['qgis']} » définie par les données dans QGIS ({dyn.expression}) : "
                                  "convertie en expression Arcade sur la propriété du symbole.")
            primitive = cible.get("primitiveName") or f"lyrx2qlr_{len(self._remplacements) + 1}"
            cible["primitiveName"] = primitive
            cible.pop("_facultatif", None)
            self._remplacements.append({"type": "CIMPrimitiveOverride", "primitiveName": primitive, "propertyName": c["lyrx"],
                                        "valueExpressionInfo": {"type": "CIMExpressionInfo", "title": "lyrx2qlr",
                                                                "expression": texte, "returnType": "Default"}})

    # -- étiquettes -----------------------------------------------------------------
    def ecrire_etiquette(self, k: ClasseEtiquette, geometrie: str, ou: str) -> dict:
        lc = chemins.copie(self.cat.etiquettes["lyrx_modele"])
        lc["name"] = k.nom or "Classe 1"
        if geometrie in _GEOM_MAPLEX:
            lc["maplexLabelPlacementProperties"]["featureType"] = _GEOM_MAPLEX[geometrie]
            lc["standardLabelPlacementProperties"]["featureType"] = _GEOM_MAPLEX[geometrie]
        cadre = self.cat.etiquettes.get("lyrx_modele_cadre")
        if cadre and k.props.get(cadre["si"]) is not None:
            chemins.ecrire(lc, cadre["chemin"], chemins.copie(cadre["modele"]))
        ecrire_lyrx(self.conv, self.cat.etiquettes["proprietes"], k.props, lc, ou, geometrie)
        if k.filtre:
            lc["whereClause"], _ = self.conv.expr.depuis_qgis(k.filtre, "SQL", ou + " > filtre")
        return chemins.nettoyer_facultatifs(lc)


BORNE_INFINIE = 1.7976931348623157e308  # plus grand nombre d'un .lyrx (JSON n'a pas d'infini)


def _borne(x):
    """Borne de classe : l'infini de QGIS devient le plus grand nombre possible."""
    if x is not None and abs(x) == float("inf"):
        return BORNE_INFINIE if x > 0 else -BORNE_INFINIE
    return x
