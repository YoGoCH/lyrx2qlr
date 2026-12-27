"""Couches raster : « colorizer » d'ArcGIS Pro ⇄ <rasterrenderer> de QGIS (catalogues/raster.json).

Quatre sortes communes : valeurs uniques, classes, étirement d'une bande sur une rampe, composition RVB."""
from __future__ import annotations

import math
import re
# Contrôle de sécurité (B405) : éléments seulement ; la lecture passe par xml_sur.lire
import xml.etree.ElementTree as ET  # nosec B405
from typing import Any, Optional

from . import adresses, rampes
from .modele import ClasseRaster, Couche, RenduRaster, Source
from .proprietes import Convertisseur

_SANS_LIMITE = 1e30  # borne écrite dans ArcGIS pour une classe sans limite
_VUE = ("Étirement calculé d'après l'image : les statistiques ne sont pas dans le fichier. "
        "Le logiciel les calcule sur la partie visible ; les couleurs peuvent changer avec le zoom.")


def _n(x: float) -> str:
    return "inf" if x == math.inf else f"{x:.10g}"


def _nombre(x: Any) -> Optional[float]:
    """Nombre fini, ou None."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _hexa(c: list[int]) -> str:
    return "#%02x%02x%02x" % tuple(c[:3])


# == parties communes aux rasters et aux services ===============================
def commun_depuis_lyrx(conv: Convertisseur, c: dict, ou: str) -> Couche:
    nom = re.sub(r"\s*[\x00-\x1f]+\s*", " ", c.get("name") or "").strip() or "couche"  # titre venu d'un serveur : retours à la ligne
    couche = Couche(nom=nom, geometrie="raster", visible=c.get("visibility", True))
    couche.opacite = round(1 - float(c.get("transparency") or 0) / 100, 4)
    couche.echelle_min = float(c["minScale"]) if c.get("minScale") else None
    couche.echelle_max = float(c["maxScale"]) if c.get("maxScale") else None
    fusion = c.get("blendingMode") or "Alpha"
    if any(f["lyrx"] == fusion for f in conv.cat.raster["fusion"]):
        couche.fusion = fusion
    else:
        conv.rapport.perte(ou, f"Mode de fusion « {fusion} » non converti.")
    return couche


def commun_vers_lyrx(couche: Couche, type_: str, uri: str) -> dict:
    c = {"type": type_, "name": couche.nom, "uRI": uri, "useSourceMetadata": True, "expanded": True, "layerType": "Operational",
         "showLegends": True, "visibility": couche.visible, "displayCacheType": "Permanent", "maxDisplayCacheAge": 5,
         "showPopups": True, "serviceLayerID": -1, "refreshRate": -1, "refreshRateUnit": "esriTimeUnitsSeconds",
         "blendingMode": couche.fusion, "allowDrapingOnIntegratedMesh": True}
    if couche.opacite < 1:
        c["transparency"] = round((1 - couche.opacite) * 100, 2)
    if couche.echelle_min:
        c["minScale"] = couche.echelle_min
    if couche.echelle_max:
        c["maxScale"] = couche.echelle_max
    return c


def commun_depuis_qgis(conv: Convertisseur, ml: ET.Element, visible: bool, ou: str) -> Couche:
    couche = Couche(nom=ml.findtext("layername") or "couche", geometrie="raster", visible=visible)
    if ml.get("hasScaleBasedVisibilityFlag") == "1":
        mini, maxi = _nombre(ml.get("minScale")) or 0, _nombre(ml.get("maxScale")) or 0
        couche.echelle_min = mini if mini > 0 and mini != 1e8 else None  # 1e8 : valeur de QGIS sans limite
        couche.echelle_max = maxi if maxi > 0 else None
    r = ml.find(".//rasterrenderer")
    opacite = _nombre(r.get("opacity")) if r is not None else None
    couche.opacite = round(1.0 if opacite is None else min(1.0, max(0.0, opacite)), 4)
    mode = (ml.findtext("blendMode") or "0").strip()
    ligne = next((f for f in conv.cat.raster["fusion"] if str(f["qgis"]) == mode), None)
    if ligne:
        couche.fusion = ligne["lyrx"]
    else:
        conv.rapport.perte(ou, f"Mode de fusion « {mode} » non converti.")
    return couche


def commun_vers_qgis(conv: Convertisseur, couche: Couche, ident: str, fournisseur: str, source: str) -> ET.Element:
    ml = ET.Element("maplayer", {
        "type": "raster", "styleCategories": "AllStyleCategories",
        "hasScaleBasedVisibilityFlag": "1" if (couche.echelle_min or couche.echelle_max) else "0",
        "minScale": _n(couche.echelle_min or 1e8), "maxScale": _n(couche.echelle_max or 0)})
    for balise, texte in (("id", ident), ("datasource", source), ("layername", couche.nom)):
        ET.SubElement(ml, balise).text = texte
    ET.SubElement(ml, "provider").text = fournisseur
    ET.SubElement(ml, "blendMode").text = str(next((f["qgis"] for f in conv.cat.raster["fusion"] if f["lyrx"] == couche.fusion), 0))
    return ml


# == source =====================================================================
def _source_lyrx(conv: Convertisseur, dc: Any, ou: str) -> Source:
    dc = dc if isinstance(dc, dict) else {}
    jeu = str(dc.get("dataset") or "") or None
    if str(jeu or "").lstrip().startswith("<"):  # description XML d'un calcul, à la place d'un nom de fichier
        conv.rapport.perte(ou + " > source", "Raster calculé par une fonction d'ArcGIS Pro (pente, découpe…) : source à reconnecter dans QGIS.",
                           "Enregistrer le résultat dans un fichier (« Exporter le raster ») et y raccorder la couche.")
        return Source(a_reconnecter=True)
    m = re.search(r"(?:^|;)\s*DATABASE=([^;]*)", dc.get("workspaceConnectionString") or "", re.I)
    dossier = m.group(1).strip() if m else ""
    if any(adresses.nettoyer_adresse(conv.cat, x) != x.strip() for x in (jeu or "", dossier)):
        conv.rapport.perte(ou + " > source", "Identifiant, clé ou jeton placé dans l'adresse de la source : jamais recopié, source à reconnecter.")
        return Source(jeu=_nom_de_fichier(conv, jeu), a_reconnecter=True)
    ligne = next((s for s in conv.cat.raster["sources"] if s["lyrx"] == dc.get("workspaceFactory")), None)
    if dc.get("type") != "CIMStandardDataConnection" or ligne is None or not jeu:
        conv.rapport.perte(ou + " > source", "Source du raster absente du fichier ou non prise en charge : à reconnecter dans QGIS.")
        return Source(jeu=jeu, a_reconnecter=True)
    dossier = dossier.replace("\\", "/").rstrip("/") or "."
    if ligne["pivot"] == "raster_fichier":
        dossier, _, jeu = f"{dossier}/{jeu}".replace("\\", "/").rpartition("/")
    if re.match(r"/vsi|[a-z][a-z0-9+.-]+:", dossier, re.I) or re.search(r"[|:?]", jeu):
        conv.rapport.perte(ou + " > source", "Source du raster absente du fichier ou non prise en charge : à reconnecter dans QGIS.")
        return Source(jeu=jeu, a_reconnecter=True)
    return Source(type=ligne["pivot"], dossier=dossier, jeu=jeu)


def _nom_de_fichier(conv: Convertisseur, jeu: Optional[str]) -> Optional[str]:
    return re.split(r"[?;]", adresses.nettoyer_adresse(conv.cat, jeu or ""))[0].replace("\\", "/").rpartition("/")[2] or None


def _source_qgis(conv: Convertisseur, chemin: str, fournisseur: str, ou: str) -> Source:
    propre, _ = adresses.nettoyer_source(conv.cat, chemin, fournisseur or "gdal")
    if propre != chemin.strip():
        conv.rapport.perte(ou + " > source", "Identifiant, clé ou jeton placé dans l'adresse de la source : jamais recopié, source à reconnecter.")
        return Source(a_reconnecter=True)
    chemin, _, options = chemin.partition("|")
    chemin = chemin.replace("\\", "/")
    if options:
        conv.rapport.avertir(ou + " > source", "Options d'ouverture du raster dans QGIS non reprises.")
    if fournisseur in ("gdal", ""):
        m = re.fullmatch(r'OpenFileGDB:(?:"([^"]+?)/?"|(.+?\.gdb)/?):([^:"]+)', chemin, re.I)
        if m:
            return Source(type="raster_filegdb", dossier=m.group(1) or m.group(2), jeu=m.group(3))
        m = re.fullmatch(r"(?:(.*)/)?([^/:?]+)", chemin)
        if m and not re.match(r"/vsi|[a-z][a-z0-9+.-]+:", chemin, re.I):
            return Source(type="raster_fichier", dossier=m.group(1) or ".", jeu=m.group(2))
    conv.rapport.perte(ou + " > source", f"Source de raster QGIS « {fournisseur} » non prise en charge : à reconnecter dans ArcGIS Pro.")
    return Source(a_reconnecter=True)


# == lecture ArcGIS =============================================================
def lire_lyrx(conv: Convertisseur, c: dict, ou: str) -> Couche:
    couche = commun_depuis_lyrx(conv, c, ou)
    couche.source = _source_lyrx(conv, c.get("dataConnection"), ou)
    for cle, libelle in (("renderingRule", "Fonction raster du service"), ("activeSlice", "Tranche d'un raster multidimensionnel")):
        if c.get(cle):
            conv.rapport.perte(ou, f"{libelle} : non converti.")
    z = c.get("colorizer") if isinstance(c.get("colorizer"), dict) else {}
    ou += " > rendu"
    sorte = conv.cat.raster["rendus"].get(z.get("type"))
    if sorte is None:
        conv.rapport.perte(ou, f"Rendu de raster « {z.get('type') or 'absent'} » non pris en charge : image en niveaux de gris.")
        r = _gris_a_l_ecran()
    else:
        r = {"valeurs": _valeurs_lyrx, "classes": _classes_lyrx, "etirement": _etirement_lyrx, "rvb": _rvb_lyrx}[sorte](conv, z, ou)
    r.luminosite, r.contraste = _lumiere_vers_qgis(float(z.get("brightness") or 0), float(z.get("contrast") or 0))
    mode = next((m for m in conv.cat.raster["reechantillonnage"] if m["lyrx"] == (z.get("resamplingType") or "NearestNeighbor")), None)
    if mode is None or mode.get("approche"):
        conv.rapport.avertir(ou, f"Rééchantillonnage « {z.get('resamplingType')} » remplacé par le plus proche.")
    r.reechantillonnage = mode["pivot"] if mode else "voisin"
    couleur = conv.couleur_lyrx_vers_pivot(z.get("noDataColor"), ou)
    r.sans_donnee = couleur if couleur and couleur[3] else None
    if r.sans_donnee and (couche.opacite < 1 or r.sans_donnee[3] < 255):
        conv.rapport.avertir(ou, "Couleur des pixels sans donnée : QGIS la dessine opaque, sans la transparence de la couche.")
        r.sans_donnee[3] = 255
    couche.raster = r
    return couche


def _lumiere_vers_qgis(b: float, c: float) -> tuple[int, int]:
    """Luminosité et contraste d'ArcGIS (-100 à 100) en réglages de QGIS (formules mesurées sur des dessins).

    ArcGIS : ((v + 2,55 b) - 127,5) × pente + 127,5 ; QGIS : (v - 127,5) × ((100 + c) / 100)² + 127,5 + b."""
    pente = min(4.0, 100 / max(1.0, 100 - c) if c > 0 else max(0.0, (100 + c) / 100))
    return round(max(-255, min(255, 2.55 * b * pente))), round(100 * (math.sqrt(pente) - 1))


def _lumiere_vers_lyrx(b: int, c: int) -> tuple[int, int]:
    pente = ((100 + c) / 100) ** 2
    b0, c0 = (b / 2.55 / pente if pente else 0), (100 * (1 - 1 / pente) if pente > 1 else 100 * (pente - 1))
    voisins = [(x, y) for x in range(math.floor(b0) - 1, math.ceil(b0) + 2) for y in range(math.floor(c0) - 1, math.ceil(c0) + 2)
               if abs(x) <= 100 and abs(y) <= 100]

    def ecart(essai: tuple[int, int]) -> tuple:  # d'abord retomber sur les mêmes réglages de QGIS, puis le plus proche
        b1, c1 = _lumiere_vers_qgis(*essai)
        return abs(b1 - b) + abs(c1 - c), abs(essai[0] - b0) + abs(essai[1] - c0)
    return min(voisins, key=ecart, default=(round(max(-100, min(100, b0))), round(max(-100, min(100, c0)))))


def _gris_a_l_ecran() -> RenduRaster:
    return RenduRaster("etirement", rampe=[list(x) for x in rampes.GRIS], etirement="vue")


def _valeurs_lyrx(conv: Convertisseur, z: dict, ou: str) -> RenduRaster:
    r = RenduRaster("valeurs")
    if z.get("type") == "CIMRasterColorMapColorizer":
        r.bandes = [max(1, int(z.get("bandID") or 0) + 1)]
        valeurs, noms = z.get("values") or [], z.get("labels") or []
        for i, brute in enumerate(z.get("colors") or []):
            couleur = conv.couleur_lyrx_vers_pivot(brute, ou)
            valeur = _nombre(valeurs[i]) if i < len(valeurs) else float((z.get("min") or 0) + i)
            if couleur and valeur is not None:
                r.classes.append(ClasseRaster(couleur, str(noms[i] or "") if i < len(noms) else "", valeur))
        return r
    champ = z.get("fieldName") or "Value"
    lues = []  # (texte de la valeur, étiquette, couleur)
    groupes = z.get("groups") or []
    if len(groupes) > 1:
        conv.rapport.avertir(ou, "Titres des groupes de la légende du raster non repris.")
    for g in groupes:
        for k in g.get("classes") or []:
            couleur = conv.couleur_lyrx_vers_pivot(k.get("color"), ou)
            if couleur is None:
                continue
            if k.get("visible") is False:
                couleur = couleur[:3] + [0]  # classe éteinte : transparente
            lues += [(v, k.get("label") or "", couleur) for v in k.get("values") or []]
    nombres = [_nombre(str(v).replace(",", ".")) for v, _, _ in lues]
    if champ.lower() != "value" or None in nombres:
        # QGIS ne classe que sur la valeur du pixel ; la table qui relie ce champ aux pixels n'est pas dans le fichier.
        conv.rapport.perte(ou, f"Classes du raster sur le champ « {champ} » de sa table : QGIS ne classe que sur la valeur des pixels. "
                               "Couleurs et libellés gardés avec des valeurs provisoires (-1, -2…).",
                           "Dans QGIS, remplacer chaque valeur provisoire par la valeur de pixel de la classe.")
        r.classes = [ClasseRaster(c, e or str(v), -float(i)) for i, (v, e, c) in enumerate(lues, 1)]
    else:
        r.classes = [ClasseRaster(c, e, n) for (_, e, c), n in zip(lues, nombres)]
    if z.get("useDefaultColor"):
        conv.rapport.perte(ou, "Couleur des « autres valeurs » du raster non convertie : ces pixels sont transparents dans QGIS.")
    return r


def _classes_lyrx(conv: Convertisseur, z: dict, ou: str) -> RenduRaster:
    r = RenduRaster("classes", min=_nombre(z.get("minimumBreak") or 0))
    if r.min is not None and r.min <= -_SANS_LIMITE:
        r.min = None
    if (z.get("normalizationType") or "Nothing") != "Nothing":
        conv.rapport.perte(ou, "Normalisation des classes du raster non convertie.")
    if z.get("exclusionValues") or z.get("exclusionRanges"):
        conv.rapport.perte(ou, "Valeurs exclues des classes du raster non converties.")
    champ = z.get("field") or "Value"
    if champ.lower() not in ("value", "<value>", "<none>"):
        conv.rapport.perte(ou, f"Classes du raster sur le champ « {champ} » de sa table : QGIS classe la valeur des pixels.")
    for b in sorted(z.get("classBreaks") or [], key=lambda b: b.get("upperBound") or 0):
        haut = float(b.get("upperBound") or 0)  # absente : zéro
        couleur = conv.couleur_lyrx_vers_pivot(b.get("color"), ou)
        if couleur:
            r.classes.append(ClasseRaster(couleur, b.get("label") or "", None if haut >= _SANS_LIMITE else haut))
    if r.classes and r.min is not None and r.classes[0].valeur is not None and r.min >= r.classes[0].valeur:
        r.min = None  # début qui n'est pas sous la première borne : sans effet
    return r


def _coupure(s: dict, bas: float, haut: float) -> Optional[list[float]]:
    """Bornes d'une coupure en pour cent, d'après l'histogramme écrit dans le fichier."""
    h, mini, maxi = s.get("histogram") or [], _nombre(s.get("limitMin")), _nombre(s.get("limitMax"))
    if not bas and not haut:
        return [float(s.get("min") or 0), float(s.get("max") or 0)]
    if len(h) < 2 or mini is None and maxi is None:
        return None
    mini, maxi, total = mini or 0.0, maxi or 0.0, sum(h)
    if total <= 0 or maxi <= mini:
        return None
    pas = (maxi - mini) / len(h)

    def seuil(suite, part: float) -> int:
        cumul = 0
        for i, n in enumerate(suite):
            cumul += n
            if cumul > total * part / 100:
                return i
        return 0
    resultat = [mini + seuil(h, bas) * pas, maxi - seuil(reversed(h), haut) * pas]
    return resultat if resultat[1] > resultat[0] else None


def _regler_etirement(conv: Convertisseur, r: RenduRaster, z: dict, statistiques: list, fixees: Optional[list], parametres: tuple, ou: str) -> None:
    """Bornes de l'étirement. « fixees » : bornes saisies, une paire par bande ; parametres : (coupure basse, haute, écarts types)."""
    type_ = z.get("stretchType") or "Count"
    if type_ == "None":
        return
    if fixees and all(-_SANS_LIMITE < a < b < _SANS_LIMITE for a, b in fixees):
        r.etirement, r.bornes = "fixe", fixees
        return
    ligne = next((e for e in conv.cat.raster["etirements"] if e["lyrx"] == type_), None)
    if ligne is None:
        nom = conv.cat.raster["etirements_non_lineaires"].get(type_, type_)
        conv.rapport.perte(ou, f"Étirement « {nom} » non converti : étirement régulier entre le minimum et le maximum.")
    r.limites = ligne["pivot"] if ligne else "minmax"
    bas, haut, ecarts = parametres
    r.parametres = {"coupure": [bas, haut], "ecart_type": [ecarts]}.get(r.limites, [])
    bornes = []
    for s in statistiques if (z.get("statsType") or z.get("stretchStatsType")) != "AreaOfView" else [None]:
        s = s if isinstance(s, dict) else {}
        mini, maxi = _nombre(s.get("min") or 0), _nombre(s.get("max") or 0)
        b: Optional[list] = [mini, maxi]
        if not s or maxi <= mini:
            b = None
        elif r.limites == "coupure":
            b = _coupure(s, bas, haut)
        elif r.limites == "ecart_type":
            m, e = _nombre(s.get("mean") or 0), _nombre(s.get("stddev"))
            b = [max(mini, m - ecarts * e), min(maxi, m + ecarts * e)] if e else None
        bornes.append(b if b and b[1] > b[0] else None)
    if bornes and None not in bornes:
        r.etirement, r.bornes, r.limites, r.parametres = "fixe", bornes, "minmax", []
    else:
        r.etirement = "vue"
        conv.rapport.avertir(ou, _VUE)


def _transparent_lyrx(z: dict, cles: tuple, conv: Convertisseur, ou: str) -> Optional[list[float]]:
    if not z.get("displayBackgroundValue"):
        return None
    couleur = conv.couleur_lyrx_vers_pivot(z.get("backgroundColor"), ou)
    if couleur and couleur[3]:
        conv.rapport.perte(ou, "Couleur de fond du raster non convertie : la valeur de fond est transparente.")
    return [float(z.get(k) or 0) for k in cles]


def _etirement_lyrx(conv: Convertisseur, z: dict, ou: str) -> RenduRaster:
    r = RenduRaster("etirement", bandes=[max(0, int(z.get("bandIndex") or 0)) + 1], rampe=rampes.lire_lyrx(conv, z.get("colorRamp"), ou))
    if z.get("invert"):
        r.rampe = rampes.simplifier(rampes.inverser(r.rampe))  # simplifiée dans le sens où elle sera relue
    fixees = [[float(z.get("customStretchMin") or 0), float(z.get("customStretchMax") or 0)]] if z.get("useCustomStretchMinMax") else None
    statistiques = z.get("stretchStats")
    if not (statistiques or {}).get("max"):  # à défaut, les bornes notées dans la légende
        notes = [_nombre(k.get("value") or 0) for k in z.get("stretchClasses") or [] if isinstance(k, dict)]
        if len(notes) >= 2 and None not in notes and z.get("statsType") != "AreaOfView":
            fixees = fixees or [[min(notes), max(notes)]]
    _regler_etirement(conv, r, z, [statistiques], fixees,
                      tuple(float(z.get(k) or 0) for k in ("minPercent", "maxPercent", "standardDeviationParam")), ou)
    r.transparent = _transparent_lyrx(z, ("backgroundValue",), conv, ou)
    g = float(z.get("gammaValue") or 1) if z.get("useGammaStretch") else 1.0
    if r.etirement == "aucun" and (abs(g - 1) > 1e-6 or not _est_gris(r.rampe)):  # valeurs telles quelles, de 0 à 255
        r.etirement, r.bornes = "fixe", [[0.0, 255.0]]
    if abs(g - 1) > 1e-6:  # ArcGIS l'applique à la valeur, QGIS à la couleur : la rampe est déformée d'avance
        points = sorted({i / 32 for i in range(33)} | {p ** g for p, _ in r.rampe})
        r.rampe = rampes.simplifier([[round(p, 6), rampes.couleur_a(r.rampe, p ** (1 / g))] for p in points])
    return r


def _rvb_lyrx(conv: Convertisseur, z: dict, ou: str) -> RenduRaster:
    noms = ("Red", "Green", "Blue")
    rangs = [int(z.get(f"{n.lower()}BandIndex") or 0) for n in noms]
    bandes = [i + 1 if i >= 0 and z.get(f"use{n}Band", False) else None for i, n in zip(rangs, noms)]
    r = RenduRaster("rvb", bandes=bandes)
    if z.get("useAlphaBand") and (z.get("alphaBandIndex") or 0) >= 0:
        r.bande_alpha = int(z.get("alphaBandIndex") or 0) + 1
    fixees = [[float(z.get(f"customStretchMin{n}") or 0), float(z.get(f"customStretchMax{n}") or 0)] for n in noms]
    _regler_etirement(conv, r, z, [z.get(f"stretchStats{n}") for n in noms], fixees if z.get("useCustomStretchMinMax") else None,
                      tuple(float(z.get(k) or 0) for k in ("minPercent", "maxPercent", "standardDeviationsParam")), ou)
    if z.get("useGammaStretch"):
        if r.etirement == "aucun":  # mesuré : avec un gamma, ArcGIS étire quand même du minimum au maximum
            _regler_etirement(conv, r, {**z, "stretchType": "MinimumMaximum"}, [z.get(f"stretchStats{n}") for n in noms], None, (0, 0, 0), ou)
        g = [float(z.get(f"gamma{n[0]}") or 1) for n in noms]
        r.gamma = round(sum(g) / 3, 4)
        if max(g) - min(g) > 0.01:
            conv.rapport.avertir(ou, "Gamma différent pour chaque bande : QGIS n'en a qu'un, la moyenne est utilisée.")
    if z.get("invert"):
        conv.rapport.perte(ou, "Inversion des couleurs du raster non convertie.")
    if (z.get("saturation") if z.get("saturation") is not None else 100) != 100:
        conv.rapport.perte(ou, "Saturation des couleurs du raster non convertie.")
    if z.get("pansharpeningFilter"):
        conv.rapport.perte(ou, "Affinage panchromatique du raster non converti.")
    r.transparent = _transparent_lyrx(z, tuple(f"backgroundValue{n}" for n in noms), conv, ou)
    return r


def _est_gris(rampe: list) -> bool:
    return rampe == rampes.GRIS or rampe == rampes.inverser(rampes.GRIS)


# == écriture ArcGIS ============================================================
def ecrire_lyrx(conv: Convertisseur, couche: Couche, uri: str, ou: str) -> dict:
    r, s = couche.raster, couche.source
    c = commun_vers_lyrx(couche, "CIMRasterLayer", uri)
    ligne = next((x for x in conv.cat.raster["sources"] if x["pivot"] == s.type), None)
    if s.a_reconnecter or ligne is None or not s.jeu:
        conv.rapport.avertir(ou + " > source", f"Source de données à reconnecter dans ArcGIS Pro (« Définir la source de données »). Jeu : « {s.jeu or couche.nom} ».")
        fabrique, dossier, jeu = "Raster", ".", s.jeu or couche.nom
    else:
        fabrique, dossier, jeu = ligne["lyrx"], (s.dossier or ".").replace("/", "\\"), s.jeu
    c["dataConnection"] = {"type": "CIMStandardDataConnection", "workspaceConnectionString": f"DATABASE={dossier}",
                           "workspaceFactory": fabrique, "dataset": jeu, "datasetType": "esriDTRasterDataset"}
    mode = next(m["lyrx"] for m in conv.cat.raster["reechantillonnage"] if m["pivot"] == r.reechantillonnage)
    z: dict = {"type": next(k for k, v in conv.cat.raster["rendus"].items() if v == r.type), "resamplingType": mode,
               "noDataColor": conv.couleur_pivot_vers_lyrx(r.sans_donnee or [255, 255, 255, 0])}
    for cle, valeur in zip(("brightness", "contrast"), _lumiere_vers_lyrx(r.luminosite, r.contraste)):
        if valeur:
            z[cle] = valeur
    ou += " > rendu"
    if r.type == "valeurs":
        classes = [{"type": "CIMRasterUniqueValueClass", "values": [_n(k.valeur)], "label": k.etiquette,
                    "color": conv.couleur_pivot_vers_lyrx(k.couleur), "visible": True} for k in r.classes]
        z.update(fieldName="Value", groups=[{"type": "CIMRasterUniqueValueGroup", "classes": classes, "heading": "Value"}])
    elif r.type == "classes":
        z.update(normalizationType="Nothing", classificationMethod="Manual", field="Value", showInAscendingOrder=True,
                 minimumBreak=r.min if r.min is not None else -_SANS_LIMITE,
                 classBreaks=[{"type": "CIMRasterClassBreak", "upperBound": _SANS_LIMITE if k.valeur is None else k.valeur,
                               "label": k.etiquette, "color": conv.couleur_pivot_vers_lyrx(k.couleur)} for k in r.classes])
        if len(r.classes) > 1:
            z["colorRamp"] = rampes.ecrire_lyrx(conv, [[i / (len(r.classes) - 1), k.couleur] for i, k in enumerate(r.classes)])
    else:
        _ecrire_etirement_lyrx(conv, r, z)
    if r.type != "rvb" and r.bandes[0] != 1 and r.type != "etirement":
        conv.rapport.perte(ou, f"Bande {r.bandes[0]} du raster non reprise : ArcGIS Pro classe la première bande.",
                           "Ajouter dans ArcGIS Pro la bande voulue comme couche à part.")
    c["colorizer"] = z
    return c


def _ecrire_etirement_lyrx(conv: Convertisseur, r: RenduRaster, z: dict) -> None:
    ligne = next(e for e in conv.cat.raster["etirements"] if e["pivot"] == r.limites)
    z["stretchType"] = {"aucun": "None", "fixe": "MinimumMaximum"}.get(r.etirement, ligne["lyrx"])
    z["backgroundColor"] = conv.couleur_pivot_vers_lyrx([255, 255, 255, 0])
    bas, haut = r.parametres if r.limites == "coupure" else (0, 0)
    z.update(minPercent=bas, maxPercent=haut)
    statistiques = "Dataset" if r.etirement == "fixe" else "AreaOfView"
    ecarts = r.parametres[0] if r.limites == "ecart_type" else 2
    if r.transparent is not None:
        z["displayBackgroundValue"] = True
    if r.etirement == "fixe":
        z["useCustomStretchMinMax"] = True
    if r.type == "etirement":
        z.update(bandIndex=r.bandes[0] - 1, colorRamp=rampes.ecrire_lyrx(conv, r.rampe), statsType=statistiques, standardDeviationParam=ecarts, gammaValue=1)
        if r.transparent is not None:
            z["backgroundValue"] = r.transparent[0]
        if r.etirement == "fixe":
            a, b = r.bornes[0]
            z.update(customStretchMin=a, customStretchMax=b, stretchStats=_statistiques(a, b),
                     stretchClasses=[{"type": "CIMRasterStretchClass", "label": f"{x:.6g}", "value": x} for x in (a, (a + b) / 2, b)])
        return
    z.update(stretchStatsType=statistiques, standardDeviationsParam=ecarts, useDefaultMapping=False,
             alphaBandIndex=r.bande_alpha - 1 if r.bande_alpha else -1, useAlphaBand=bool(r.bande_alpha))
    if r.gamma != 1:
        z["useGammaStretch"] = True
    for i, n in enumerate(("Red", "Green", "Blue")):
        z[f"use{n}Band"] = r.bandes[i] is not None
        z[f"{n.lower()}BandIndex"] = (r.bandes[i] or 1) - 1
        z[f"gamma{n[0]}"] = r.gamma
        if r.transparent is not None:
            z[f"backgroundValue{n}"] = r.transparent[i]
        if r.etirement == "fixe":
            a, b = r.bornes[i]
            z.update({f"customStretchMin{n}": a, f"customStretchMax{n}": b, f"stretchStats{n}": _statistiques(a, b)})


def _statistiques(a: float, b: float) -> dict:
    return {"type": "StatsHistogram", "min": a, "max": b, "mean": (a + b) / 2, "stddev": (b - a) / 4}


# == lecture QGIS ===============================================================
def lire_qgis(conv: Convertisseur, ml: ET.Element, visible: bool, ou: str) -> Couche:
    couche = commun_depuis_qgis(conv, ml, visible, ou)
    if ml.find("datasource") is not None:
        couche.source = _source_qgis(conv, ml.findtext("datasource") or "", ml.findtext("provider") or "", ou)
    else:  # fichier de style (.qml) : sans source
        couche.source = Source(a_reconnecter=True)
    ou += " > rendu"
    e = ml.find(".//rasterrenderer")
    t = e.get("type") if e is not None else None
    if t in ("paletted", "singlebandpseudocolor", "singlebandgray", "multibandcolor"):
        r = {"paletted": _palette_qgis, "singlebandpseudocolor": _pseudo_qgis, "singlebandgray": _gris_qgis, "multibandcolor": _rvb_qgis}[t](conv, e, ou)
        r.sans_donnee = conv.couleur_qgis_vers_pivot(e.get("nodataColor"))
        if r.sans_donnee and not r.sans_donnee[3]:
            r.sans_donnee = None
        _transparence_qgis(conv, r, e, ml, ou)
    else:
        conv.rapport.perte(ou, f"Rendu de raster « {t or 'absent'} » non pris en charge : image en niveaux de gris.")
        r = _gris_a_l_ecran()
    _reglages_qgis(conv, r, ml, ou)
    couche.raster = r
    return couche


def _bande(texte: Optional[str]) -> Optional[int]:
    n = _nombre(texte)
    return int(n) if n and n >= 1 else None


def _palette_qgis(conv: Convertisseur, e: ET.Element, ou: str) -> RenduRaster:
    r = RenduRaster("valeurs", bandes=[_bande(e.get("band")) or 1])
    for p in e.iter("paletteEntry"):
        valeur, couleur = _nombre(p.get("value")), conv.couleur_qgis_vers_pivot(p.get("color"))
        if valeur is not None and couleur:
            r.classes.append(ClasseRaster(_opacite(couleur, p), p.get("label") or "", valeur))
    return r


def _opacite(couleur: list, element: ET.Element) -> list:
    a = _nombre(element.get("alpha"))
    return couleur if a is None else couleur[:3] + [int(max(0, min(255, a)))]


def _pseudo_qgis(conv: Convertisseur, e: ET.Element, ou: str) -> RenduRaster:
    bandes = [_bande(e.get("band")) or 1]
    ombre = e.find(".//colorrampshader")
    sorte = (ombre.get("colorRampType") if ombre is not None else None) or "INTERPOLATED"
    items = []
    for i in ombre.findall("item") if ombre is not None else []:
        couleur = conv.couleur_qgis_vers_pivot(i.get("color"))
        try:
            valeur = float(i.get("value"))
        except (TypeError, ValueError):
            continue
        if couleur and not math.isnan(valeur):
            items.append((valeur, _opacite(couleur, i), i.get("label") or ""))
    if sorte == "EXACT":
        return RenduRaster("valeurs", bandes=bandes, classes=[ClasseRaster(c, n, v) for v, c, n in items if math.isfinite(v)])
    items.sort(key=lambda x: x[0])
    if sorte == "DISCRETE":
        # Les deux logiciels peignent ce qui est sous la première classe. Au-dessus de la dernière, ArcGIS garde sa
        # couleur, QGIS ne dessine rien, sauf si sa borne est « inf » (le maximum est alors dans classificationMax).
        r = RenduRaster("classes", bandes=bandes, classes=[ClasseRaster(c, n, v if v < _SANS_LIMITE else None) for v, c, n in items])
        r.min = _nombre(e.get("classificationMin"))
        if r.classes and r.classes[-1].valeur is None:
            haut = _nombre(e.get("classificationMax"))
            if haut is not None and (len(items) < 2 or haut >= items[-2][0]):
                r.classes[-1].valeur = haut
        elif r.classes:
            conv.rapport.avertir(ou, "Au-dessus de la dernière classe, QGIS ne dessine rien ; ArcGIS Pro garde la couleur de cette classe.")
        if r.min is not None and r.classes and r.classes[0].valeur is not None and r.min >= r.classes[0].valeur:
            r.min = None
        return r
    finis = [i for i in items if math.isfinite(i[0])]
    vue = e.findtext("minMaxOrigin/extent") == "UpdatedCanvas"
    r = RenduRaster("etirement", bandes=bandes)
    if len(finis) >= 2 and finis[-1][0] > finis[0][0]:
        a, b = finis[0][0], finis[-1][0]
        r.rampe = rampes.simplifier([[round((v - a) / (b - a), 6), c] for v, c, _ in finis])
        r.etirement, r.bornes = "fixe", [[a, b]]
        if ombre.get("clip") == "1":
            conv.rapport.perte(ou, "« Tronquer les valeurs hors intervalle » non converti : ArcGIS Pro les peint avec les couleurs des bouts de la rampe.")
    else:
        r.rampe = rampes.lire_qgis(conv, ombre.find("colorramp") if ombre is not None else None, ou)
        vue = True
    if vue:
        _origine_qgis(conv, r, e, ou)
    return r


def _origine_qgis(conv: Convertisseur, r: RenduRaster, e: ET.Element, ou: str) -> None:
    """Bornes calculées sur la partie visible."""
    o = e.find("minMaxOrigin")
    limite = o.findtext("limits") if o is not None else None
    r.etirement, r.bornes = "vue", []
    r.limites = next((x["pivot"] for x in conv.cat.raster["etirements"] if x["qgis"] == limite), "minmax")
    if r.limites == "coupure":
        bas, haut = _nombre(o.findtext("cumulativeCutLower")), _nombre(o.findtext("cumulativeCutUpper"))
        r.parametres = [round((0.02 if bas is None else bas) * 100, 4), round((1 - (0.98 if haut is None else haut)) * 100, 4)]
    elif r.limites == "ecart_type":
        ecarts = _nombre(o.findtext("stdDevFactor"))
        r.parametres = [2.0 if ecarts is None else ecarts]
    conv.rapport.avertir(ou, _VUE)


def _contraste_qgis(e: Optional[ET.Element]) -> Optional[list[float]]:
    """Bornes d'un <…contrastEnhancement> ; None si aucun étirement, [] si elles manquent."""
    if e is None or (e.findtext("algorithm") or "NoEnhancement") == "NoEnhancement":
        return None
    a, b = _nombre(e.findtext("minValue")), _nombre(e.findtext("maxValue"))
    return [a, b] if a is not None and b is not None and b > a else []


def _etirer_qgis(conv: Convertisseur, r: RenduRaster, e: ET.Element, contrastes: list, ou: str) -> None:
    algos = {c.findtext("algorithm") for c in contrastes if c is not None} - {None, "NoEnhancement", "StretchToMinimumMaximum"}
    if algos:
        conv.rapport.perte(ou, "Étirement de QGIS avec valeurs coupées hors des bornes : ArcGIS Pro les garde, avec la couleur du bout.")
    bornes = [_contraste_qgis(c) for c in contrastes]
    if all(b is None for b in bornes):
        return
    if any(b == [] for b in bornes) or e.findtext("minMaxOrigin/extent") == "UpdatedCanvas":
        _origine_qgis(conv, r, e, ou)
    else:
        r.etirement, r.bornes = "fixe", [b or [0.0, 255.0] for b in bornes]


def _gris_qgis(conv: Convertisseur, e: ET.Element, ou: str) -> RenduRaster:
    r = RenduRaster("etirement", bandes=[_bande(e.get("grayBand")) or 1], rampe=[list(x) for x in rampes.GRIS])
    if e.get("gradient") == "WhiteToBlack":
        r.rampe = rampes.inverser(r.rampe)
    _etirer_qgis(conv, r, e, [e.find("contrastEnhancement")], ou)
    return r


def _rvb_qgis(conv: Convertisseur, e: ET.Element, ou: str) -> RenduRaster:
    noms = ("red", "green", "blue")
    r = RenduRaster("rvb", bandes=[_bande(e.get(n + "Band")) for n in noms], bande_alpha=_bande(e.get("alphaBand")))
    _etirer_qgis(conv, r, e, [e.find(n + "ContrastEnhancement") for n in noms], ou)
    return r


def _transparence_qgis(conv: Convertisseur, r: RenduRaster, e: ET.Element, ml: ET.Element, ou: str) -> None:
    if r.type != "rvb" and _bande(e.get("alphaBand")):
        conv.rapport.perte(ou, "Bande de transparence du raster non convertie.")
    unis, triples = e.findall(".//singleValuePixelList/pixelListEntry"), e.findall(".//threeValuePixelList/pixelListEntry")
    nuls = [(n.get("min"), n.get("max")) for n in ml.findall(".//noDataRange")]
    voulus: list = [[_nombre(p.get(k)) for k in ("red", "green", "blue")] if _nombre(p.get("percentTransparent")) == 100 else None for p in triples]
    voulus += [[_nombre(p.get("min"))] if _nombre(p.get("percentTransparent")) == 100 and p.get("min") == p.get("max") else None for p in unis]
    voulus += [[_nombre(a)] if a == b else None for a, b in nuls]
    if not voulus:
        return
    attendu = 3 if r.type == "rvb" else 1
    if len(voulus) == 1 and voulus[0] and len(voulus[0]) == attendu and None not in voulus[0] and r.type in ("rvb", "etirement"):
        r.transparent = voulus[0]
    else:
        conv.rapport.perte(ou, "Valeurs de pixel transparentes ou déclarées sans donnée dans QGIS : non converties.")


def _reglages_qgis(conv: Convertisseur, r: RenduRaster, ml: ET.Element, ou: str) -> None:
    b = ml.find(".//brightnesscontrast")
    if b is not None:
        r.luminosite = round(max(-255, min(255, _nombre(b.get("brightness")) or 0)))
        r.contraste = round(max(-100, min(100, _nombre(b.get("contrast")) or 0)))
        g = _nombre(b.get("gamma")) or 1.0
        if abs(g - 1) > 1e-6:
            if r.type == "rvb":
                r.gamma = g
                if r.etirement == "aucun":  # ArcGIS n'applique le gamma qu'à un étirement
                    r.etirement, r.bornes = "fixe", [[0.0, 255.0]] * 3
            else:
                conv.rapport.perte(ou, "Gamma du raster non converti.")
    s = ml.find(".//huesaturation")
    if s is not None and ((_nombre(s.get("saturation")) or 0) or (_nombre(s.get("grayscaleMode")) or 0)
                          or (_nombre(s.get("colorizeOn")) or 0) or s.get("invertColors") == "1"):
        conv.rapport.perte(ou, "Teinte, saturation, niveaux de gris ou inversion des couleurs du raster : non convertis.")
    e = ml.find(".//rasterresampler")
    mode = e.get("zoomedInResampler") if e is not None else None
    r.reechantillonnage = next((m["pivot"] for m in conv.cat.raster["reechantillonnage"] if m["qgis"] == mode), "voisin")


# == écriture QGIS ==============================================================
def ecrire_qgis(conv: Convertisseur, couche: Couche, ident: str, ou: str) -> ET.Element:
    r, s = couche.raster, couche.source
    ligne = next((x for x in conv.cat.raster["sources"] if x["pivot"] == s.type), None)
    if s.a_reconnecter or ligne is None or not s.jeu:
        conv.rapport.avertir(ou + " > source", "Source de données à reconnecter dans QGIS (clic droit sur la couche, « Changer la source de données… »). "
                                               f"Jeu : « {s.jeu or '?'} ».")
        chemin = s.jeu or couche.nom
    else:
        chemin = ligne["qgis"].format(dossier=s.dossier or ".", jeu=s.jeu)
        conv.rapport.avertir(ou + " > source", "Système de coordonnées du raster absent du .lyrx : le donner dans QGIS si l'image n'est pas à sa place "
                                               "(clic droit sur la couche, « SCR de la couche »).")
    ml = commun_vers_qgis(conv, couche, ident, "gdal", chemin)
    tuyau = ET.SubElement(ml, "pipe")
    e = {"valeurs": _palette, "classes": _pseudo, "etirement": _etirement, "rvb": _rvb}[r.type](conv, r)
    e.set("opacity", _n(couche.opacite))
    e.set("alphaBand", str(r.bande_alpha or -1))
    e.set("nodataColor", conv.couleur_pivot_vers_qgis(r.sans_donnee) if r.sans_donnee else "")
    if r.transparent is not None:
        t = ET.SubElement(e, "rasterTransparency")
        if r.type == "rvb":
            v = dict(zip(("red", "green", "blue"), map(_n, r.transparent)))
            ET.SubElement(ET.SubElement(t, "threeValuePixelList"), "pixelListEntry", percentTransparent="100", **v)
        else:
            v = _n(r.transparent[0])
            ET.SubElement(ET.SubElement(t, "singleValuePixelList"), "pixelListEntry", {"min": v, "max": v, "percentTransparent": "100"})
    tuyau.append(e)
    ET.SubElement(tuyau, "brightnesscontrast", brightness=str(r.luminosite), contrast=str(r.contraste), gamma=_n(r.gamma))
    ET.SubElement(tuyau, "huesaturation", saturation="0", grayscaleMode="0", colorizeOn="0")
    mode = next(m["qgis"] for m in conv.cat.raster["reechantillonnage"] if m["pivot"] == r.reechantillonnage)
    lisse = ET.SubElement(tuyau, "rasterresampler", maxOversampling="2")
    if mode:
        lisse.set("zoomedInResampler", mode)
        lisse.set("zoomedOutResampler", mode)
    return ml


def _palette(conv: Convertisseur, r: RenduRaster) -> ET.Element:
    e = ET.Element("rasterrenderer", type="paletted", band=str(r.bandes[0]))
    p = ET.SubElement(e, "colorPalette")
    for k in r.classes:
        ET.SubElement(p, "paletteEntry", value=_n(k.valeur), color=_hexa(k.couleur), alpha=str(k.couleur[3]), label=k.etiquette)
    return e


def _pseudo(conv: Convertisseur, r: RenduRaster) -> ET.Element:
    """Classes, ou étirement sur une rampe de couleurs."""
    discret = r.type == "classes"
    if discret:
        items = [(math.inf if k.valeur is None else k.valeur, k.couleur, k.etiquette) for k in r.classes]
        dernier = items[-1][0] if items else 0.0
        rampe = [[i / max(1, len(items) - 1), c] for i, (_, c, _) in enumerate(items)]
    else:
        a, b = r.bornes[0] if r.bornes else (0.0, 255.0)
        rampe = r.rampe
        items = [(a + p * (b - a), c, f"{a + p * (b - a):.6g}") for p, c in rampe]
    finis = [v for v, _, _ in items if math.isfinite(v)] or [0.0]
    bas, haut = (r.min if discret and r.min is not None else finis[0]), finis[-1]
    if discret and items:  # ArcGIS peint aussi, avec la dernière couleur, ce qui dépasse la dernière borne
        haut = dernier
        items[-1] = (math.inf, *items[-1][1:])
    e = ET.Element("rasterrenderer", type="singlebandpseudocolor", band=str(r.bandes[0]), classificationMin=_n(bas), classificationMax=_n(haut))
    _origine(conv, e, r)
    o = ET.SubElement(ET.SubElement(e, "rastershader"), "colorrampshader", colorRampType="DISCRETE" if discret else "INTERPOLATED",
                      classificationMode="1", clip="0", minimumValue=_n(bas), maximumValue=_n(haut), labelPrecision="4")
    if len(rampe) > 1:
        o.append(rampes.ecrire_qgis(conv, rampe))
    for v, c, nom in items:
        ET.SubElement(o, "item", value=_n(v), color=_hexa(c), alpha=str(c[3]), label=nom)
    return e


def _origine(conv: Convertisseur, e: ET.Element, r: RenduRaster) -> None:
    o = ET.SubElement(e, "minMaxOrigin")
    vue = r.etirement == "vue"
    bas, haut = r.parametres if r.limites == "coupure" and r.parametres else (2, 2)
    ligne = next(x for x in conv.cat.raster["etirements"] if x["pivot"] == r.limites)
    for balise, texte in (("limits", ligne["qgis"] if vue else "None"), ("extent", "UpdatedCanvas" if vue else "WholeRaster"),
                          ("statAccuracy", "Estimated"), ("cumulativeCutLower", _n(bas / 100)), ("cumulativeCutUpper", _n(1 - haut / 100)),
                          ("stdDevFactor", _n(r.parametres[0] if r.limites == "ecart_type" and r.parametres else 2))):
        ET.SubElement(o, balise).text = texte


def _contraste(parent: ET.Element, balise: str, r: RenduRaster, i: int) -> None:
    c = ET.SubElement(parent, balise)
    a, b = r.bornes[i] if r.bornes else (0.0, 255.0)
    ET.SubElement(c, "minValue").text = _n(a)
    ET.SubElement(c, "maxValue").text = _n(b)
    ET.SubElement(c, "algorithm").text = "NoEnhancement" if r.etirement == "aucun" else "StretchToMinimumMaximum"


def _etirement(conv: Convertisseur, r: RenduRaster) -> ET.Element:
    if not _est_gris(r.rampe):
        return _pseudo(conv, r)
    e = ET.Element("rasterrenderer", type="singlebandgray", grayBand=str(r.bandes[0]),
                   gradient="BlackToWhite" if r.rampe == rampes.GRIS else "WhiteToBlack")
    _origine(conv, e, r)
    _contraste(e, "contrastEnhancement", r, 0)
    return e


def _rvb(conv: Convertisseur, r: RenduRaster) -> ET.Element:
    e = ET.Element("rasterrenderer", type="multibandcolor")
    _origine(conv, e, r)
    for i, n in enumerate(("red", "green", "blue")):
        e.set(n + "Band", str(r.bandes[i] or -1))
        _contraste(e, n + "ContrastEnhancement", r, i)
    return e
