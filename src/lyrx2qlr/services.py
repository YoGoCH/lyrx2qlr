"""Services de cartes : WMS, WMTS et tuiles (« XYZ »), ArcGIS Pro ⇄ fournisseur « wms » de QGIS.

Aucun identifiant n'est recopié : ni utilisateur, ni mot de passe, ni clé ou jeton placés dans l'adresse."""
from __future__ import annotations

import re
# Contrôle de sécurité (B405) : éléments seulement ; la lecture passe par xml_sur.lire
import xml.etree.ElementTree as ET  # nosec B405
from typing import Any, Optional
from urllib.parse import quote, unquote

from . import raster
from .modele import Couche, Service
from .proprietes import Convertisseur


def adresse_propre(conv: Convertisseur, adresse: str, ou: str) -> str:
    """Adresse sans identifiant, clé ni jeton."""
    secrets = conv.cat.raster["parametres_secrets"]
    propre = re.sub(r"^([a-z][a-z0-9+.-]*://)[^/?#]*@", r"\1", adresse.strip(), flags=re.I)
    base, question, requete = propre.partition("?")
    if question:
        gardes = [p for p in requete.split("&") if unquote(p.split("=", 1)[0]).strip().lower() not in secrets]
        propre = base + "?" + "&".join(gardes)
    if propre != adresse.strip():
        conv.rapport.perte(ou, "Identifiant, clé ou jeton placé dans l'adresse du service : jamais recopié, à saisir de nouveau.")
    return propre


def lire_lyrx(conv: Convertisseur, c: dict, ou: str) -> Optional[Couche]:
    """None : type de couche non pris en charge."""
    if c.get("type") not in ("CIMWMSLayer", "CIMTiledServiceLayer"):
        return None
    sc = c.get("serviceConnection") if isinstance(c.get("serviceConnection"), dict) else {}
    t = sc.get("type")
    serveur = sc.get("serverConnection") if isinstance(sc.get("serverConnection"), dict) else {}
    adresse = str(serveur.get("url") or sc.get("url") or "")
    if t == "CIMWMSServiceConnection":
        s = Service("wms")
        s.couches, s.styles, masquees = _sous_couches(c.get("subLayers"))
    elif t == "CIMWMTSServiceConnection":
        s = Service("wmts", couches=[sc.get("layerName") or ""], styles=[sc.get("style") or ""], format=sc.get("imageFormat") or "image/png",
                    matrice=sc.get("tileMatrixSet") or None)
        masquees = 0
    elif t == "CIMStandardServiceConnection" and all(x in adresse for x in conv.cat.raster["tuiles"].values()):
        s, masquees = Service("tuiles"), 0
        for qgis, lyrx in conv.cat.raster["tuiles"].items():
            adresse = adresse.replace(lyrx, qgis)
    else:
        return None
    couche = raster.commun_depuis_lyrx(conv, c, ou)
    s.adresse = adresse_propre(conv, adresse, ou)
    if serveur.get("user") or serveur.get("password") or serveur.get("anonymous") is False:
        conv.rapport.avertir(ou, "Service protégé : l'utilisateur et le mot de passe ne sont jamais recopiés, à saisir de nouveau.")
    if any(sc.get(k) for k in ("capabilitiesParameters", "mapParameters", "dimensions")):
        conv.rapport.perte(ou, "Paramètres ajoutés aux demandes du service : non repris (ils peuvent contenir une clé d'accès).")
    if masquees and s.couches:
        conv.rapport.avertir(ou, f"{masquees} sous-couche(s) masquée(s) du service non reprise(s) : QGIS ne demande que les couches visibles.")
    elif s.type == "wms" and not s.couches:
        s.couches, s.styles, _ = _sous_couches(c.get("subLayers"), toutes=True)
        couche.visible = False
        if not s.couches:
            conv.rapport.perte(ou, "Aucune sous-couche trouvée dans le service : à choisir de nouveau.")
        else:
            conv.rapport.avertir(ou, "Toutes les sous-couches du service sont masquées : la couche entière est masquée.")
    couche.service = s
    return couche


def _sous_couches(brutes: Any, toutes: bool = False) -> tuple[list[str], list[str], int]:
    """(noms, styles, nombre de masquées) des couches du service, la première au-dessus."""
    noms: list[str] = []
    styles: list[str] = []
    masquees = 0

    def descendre(liste: Any, visible: bool, profondeur: int) -> None:
        nonlocal masquees
        for x in liste if isinstance(liste, list) and profondeur < 50 else []:
            if not isinstance(x, dict):
                continue
            vue = visible and (toutes or bool(x.get("visibility", False)))
            if x.get("subLayers"):
                descendre(x["subLayers"], vue, profondeur + 1)
            elif x.get("subLayerID") and vue:
                noms.append(str(x["subLayerID"]))
                styles.append(str(x.get("styleName") or ""))
            elif x.get("subLayerID"):
                masquees += 1
    descendre(brutes, True, 0)
    return noms, styles, masquees


def ecrire_lyrx(conv: Convertisseur, couche: Couche, uri: str, ou: str) -> dict:
    s = couche.service
    c = raster.commun_vers_lyrx(couche, "CIMWMSLayer" if s.type == "wms" else "CIMTiledServiceLayer", uri)
    if not s.adresse:
        conv.rapport.avertir(ou, "Adresse du service non gardée : à reconnecter.")
    fond = {"type": "CIMRGBColor", "values": [0, 0, 0, 100]}
    c.update(transparentColor=fond, backgroundColor=dict(fond))
    if s.type == "tuiles":
        adresse = s.adresse
        for qgis, lyrx in conv.cat.raster["tuiles"].items():
            adresse = adresse.replace(qgis, lyrx)
        c["serviceConnection"] = {"type": "CIMStandardServiceConnection", "serviceType": "1", "url": adresse}
        return c
    serveur = {"type": "CIMInternetServerConnection", "anonymous": True, "hideUserProperty": True, "url": s.adresse}
    if s.type == "wmts":
        c["serviceConnection"] = {"type": "CIMWMTSServiceConnection", "layerName": s.couches[0] if s.couches else "", "version": "1.0.0",
                                  "serverConnection": serveur}
        conv.rapport.avertir(ou, "WMTS : jeu de tuiles, style et format laissés au choix d'ArcGIS Pro (la couche ne s'ouvre pas s'ils sont écrits).")
        return c
    c["displayCacheType"] = "None"
    c["serviceConnection"] = {"type": "CIMWMSServiceConnection", "version": "1.3.0", "serverConnection": serveur}
    feuilles = []
    for nom, style in zip(s.couches, s.styles):
        f = {"type": "CIMWMSSubLayer", "name": nom, "showLegends": True, "subLayerID": nom, "visibility": True, "serviceLayerID": -1}
        if style:
            f["styleName"] = style
        feuilles.append(f)
    c["subLayers"] = [{"type": "CIMServiceCompositeSubLayer", "name": couche.nom, "expanded": True, "showLegends": True,
                       "visibility": True, "serviceLayerID": -1, "subLayers": feuilles}]
    return c


def lire_qgis(conv: Convertisseur, ml: ET.Element, visible: bool, ou: str) -> Couche:
    couche = raster.commun_depuis_qgis(conv, ml, visible, ou)
    paires = [(k, unquote(v)) for k, _, v in (m.partition("=") for m in (ml.findtext("datasource") or "").split("&"))]
    p = dict(paires)
    if any(p.get(k) for k in ("username", "password", "authcfg")):
        conv.rapport.avertir(ou, "Service protégé : l'utilisateur et le mot de passe ne sont jamais recopiés, à saisir de nouveau.")
    adresse = p.get("url", "")
    if p.get("type") == "xyz":
        s = Service("tuiles")
        restes = set(re.findall(r"\{[^}]*\}", adresse)) - set(conv.cat.raster["tuiles"])
        if restes:
            conv.rapport.perte(ou, f"Adresse de tuiles avec « {', '.join(sorted(restes))} » : ArcGIS Pro ne connaît pas cette notation, adresse à corriger.")
        if any(p.get(k) for k in ("zmin", "zmax")):
            conv.rapport.info(ou, "Niveaux de zoom minimal et maximal des tuiles : non écrits, ArcGIS Pro n'en a pas pour ces couches.")
    else:
        s = Service("wmts" if "tileMatrixSet" in p else "wms", format=p.get("format") or "image/png", matrice=p.get("tileMatrixSet") or None)
        s.couches = [v for k, v in paires if k == "layers"]
        styles = [v for k, v in paires if k == "styles"]
        s.styles = (styles + [""] * len(s.couches))[: len(s.couches)]
        s.couches.reverse()  # WMS : la première demandée est dessinée au-dessous
        s.styles.reverse()
        if s.type == "wms" and s.format != "image/png":
            conv.rapport.info(ou, f"Format d'image « {s.format} » du service : non écrit, ArcGIS Pro choisit le sien.")
            s.format = "image/png"
    s.adresse = adresse_propre(conv, adresse, ou)
    couche.service = s
    return couche


def ecrire_qgis(conv: Convertisseur, couche: Couche, ident: str, ou: str) -> ET.Element:
    s = couche.service
    if not s.adresse:
        conv.rapport.avertir(ou, "Adresse du service non gardée : à reconnecter.")
    paires = []
    if s.type == "tuiles":
        paires = [("type", "xyz"), ("url", s.adresse), ("zmax", "19"), ("zmin", "0")]
    else:
        projection = conv.cat.raster["projection_service"]
        conv.rapport.info(ou, f"Images demandées au service en {projection} : à changer dans QGIS si le serveur ne connaît pas cette projection.")
        paires = [("contextualWMSLegend", "0"), ("crs", projection), ("dpiMode", "7"), ("format", s.format)]
        paires += [("layers", n) for n in reversed(s.couches)] + [("styles", n) for n in reversed(s.styles)]
        if s.type == "wmts":
            if not s.matrice:
                conv.rapport.perte(ou, "WMTS sans jeu de tuiles dans le .lyrx : à choisir dans QGIS (ajouter de nouveau la couche depuis le service).")
            paires.append(("tileMatrixSet", s.matrice or ""))
        paires.append(("url", s.adresse))
    ml = raster.commun_vers_qgis(conv, couche, ident, "wms", "&".join(f"{k}={quote(v, safe=':/?{}=,')}" for k, v in paires))
    srs = ET.SubElement(ET.SubElement(ml, "srs"), "spatialrefsys")
    ET.SubElement(srs, "proj4").text = conv.cat.raster["projection_service_proj4"]  # avec « authid » seul, QGIS la dit invalide
    ET.SubElement(srs, "authid").text = conv.cat.raster["projection_service"]
    ET.SubElement(ET.SubElement(ml, "pipe"), "rasterrenderer", type="singlebandcolordata", band="1", opacity=raster._n(couche.opacite),
                  alphaBand="-1", nodataColor="")
    return ml
