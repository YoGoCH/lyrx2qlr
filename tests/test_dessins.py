"""ArcGIS → QGIS : marqueurs vectoriels lus en entier (formes, dessins, caractères et marqueurs imbriqués),
angles et décalages. Tous les cas sont inventés."""
from __future__ import annotations

import base64
import json
import math
import struct
import xml.etree.ElementTree as ET
import zlib

import pytest

from lyrx2qlr import api, dessins, images, marqueurs_lyrx
from lyrx2qlr.rapport import Rapport

ROUGE, BLEU = [200, 30, 30], [20, 60, 220]
CARRE = {"rings": [[[-2, -2], [-2, 2], [2, 2], [2, -2], [-2, -2]]]}
PETIT = {"rings": [[[-1, -1], [-1, 1], [1, 1], [1, -1], [-1, -1]]]}
CERCLE = {"curveRings": [[[0, 2], {"a": [[0, 2], [0, 0], 0, 1]}]]}


def _couleur(rvb):
    return {"type": "CIMRGBColor", "values": [*rvb, 100]}


def _aplat(rvb=ROUGE):
    return {"type": "CIMSolidFill", "enable": True, "color": _couleur(rvb)}


def _trait(largeur=1.0, rvb=BLEU):
    return {"type": "CIMSolidStroke", "enable": True, "width": largeur, "color": _couleur(rvb)}


def _graphique(geometrie, *couches, **cles):
    return {"type": "CIMMarkerGraphic", "geometry": geometrie, "symbol": {"type": "CIMPolygonSymbol", "symbolLayers": list(couches), **cles}}


def _marqueur(*graphiques, **cles):
    return {"type": "CIMVectorMarker", "enable": True, "size": 20, "anchorPointUnits": "Relative", "respectFrame": True,
            "frame": {"xmin": -2, "ymin": -2, "xmax": 2, "ymax": 2}, "markerGraphics": list(graphiques), **cles}


def _porteur(x, y, *couches):
    return {"type": "CIMMarkerGraphic", "geometry": {"x": x, "y": y}, "symbol": {"type": "CIMPointSymbol", "symbolLayers": list(couches)}}


def _caractere(**cles):
    return {"type": "CIMCharacterMarker", "enable": True, "characterIndex": 65, "fontFamilyName": "Arial", "fontStyleName": "Regular",
            "size": 2, "symbol": {"type": "CIMPolygonSymbol", "symbolLayers": [_aplat()]}, **cles}


def _fichier(*couches, genre="CIMPointSymbol", **reference):
    return json.dumps({"type": "CIMLayerDocument", "version": "3.3.0", "layerDefinitions": [{
        "type": "CIMFeatureLayer", "name": "p", "renderer": {"type": "CIMSimpleRenderer", "symbol": {
            "type": "CIMSymbolReference", "symbol": {"type": genre, "symbolLayers": list(couches)}, **reference}}}]}).encode()


def _lire(*couches, catalogue, **cles):
    rapport = Rapport()
    doc = api.lire(_fichier(*couches, **cles), "p.lyrx", catalogue, rapport)
    rendu = doc.couches[0].rendu
    return (rendu.classes[0].symbole.couches if rendu.classes else []), rapport


def _messages(rapport, niveau="perte"):
    """Messages sur le marqueur (ceux de la source de données sont laissés de côté)."""
    return [e.message for e in rapport.entrees if e.niveau == niveau and "symbole" in e.ou]


# --- tout est lu --------------------------------------------------------------------------------------
def test_tous_les_graphiques_sont_lus(catalogue):
    """Défaut le plus grave de la v1.13 : seul le premier graphique était lu, sans rien dire."""
    couches, rapport = _lire(_marqueur(_graphique(CARRE, _aplat()), _graphique(PETIT, _aplat(BLEU))), catalogue=catalogue)
    assert [cs.type for cs in couches] == ["marqueur_vectoriel"]
    assert [g["fond"] for g in couches[0].props["dessin"]] == [ROUGE + [255], BLEU + [255]]  # le premier dessous
    assert couches[0].props["taille"] == 20 and _messages(rapport) == []


def test_tous_les_anneaux_sont_lus(catalogue):
    couches, _ = _lire(_marqueur(_graphique({"rings": CARRE["rings"] + PETIT["rings"]}, _aplat())), catalogue=catalogue)
    assert len(couches[0].props["dessin"][0]["contours"]) == 2


@pytest.mark.parametrize("geometrie, forme", [
    (CARRE, "square"), (CERCLE, "circle"), ({"paths": [[[-2, 0], [2, 0]], [[0, -2], [0, 2]]]}, "cross"),
    # Carré avec un sommet au milieu d'un côté, cercle en 36 segments : même dessin, donc forme simple
    ({"rings": [[[-2, -2], [-2, 0], [-2, 2], [2, 2], [2, -2], [-2, -2]]]}, "square"),
    ({"rings": [[[2 * math.cos(math.radians(a)), 2 * math.sin(math.radians(a))] for a in range(0, 361, 10)]]}, "circle"),
])
def test_forme_exacte_reste_un_marqueur_simple(catalogue, geometrie, forme):
    couches, rapport = _lire(_marqueur(_graphique(geometrie, _trait())), catalogue=catalogue)
    assert [(cs.type, cs.props["forme"]) for cs in couches] == [("marqueur_simple", forme)]
    assert _messages(rapport) == []


@pytest.mark.parametrize("geometrie", [
    {"rings": [[[-2, -2], [-2, 2], [0, 0], [2, 2], [2, -2], [-2, -2]]]},  # cinq sommets, mais pas un pentagone
    PETIT,  # un carré deux fois plus petit que le cadre
    {"curveRings": [[[0, 2], {"b": [[0, -2], [3, 1], [1, -1]]}, {"b": [[0, 2], [-1, -1], [-3, 1]]}]]},
])
def test_forme_approchante_devient_un_dessin(catalogue, geometrie):
    couches, _ = _lire(_marqueur(_graphique(geometrie, _aplat())), catalogue=catalogue)
    assert [cs.type for cs in couches] == ["marqueur_vectoriel"]


def test_cadre_plus_large_que_haut(catalogue):
    """« size » est la hauteur du cadre : un cercle qui remplit un cadre deux fois plus large fait 40 pt, pas 20."""
    grand = {"curveRings": [[[0, 4], {"a": [[0, 4], [0, 0], 0, 1]}]]}
    cadre = {"xmin": -4, "ymin": -2, "xmax": 4, "ymax": 2}
    couches, _ = _lire(_marqueur(_graphique(grand, _aplat()), frame=cadre), catalogue=catalogue)
    assert (couches[0].type, couches[0].props["taille"]) == ("marqueur_simple", 40)
    couches, _ = _lire(_marqueur(_graphique(CARRE, _aplat()), frame=cadre), catalogue=catalogue)
    assert (couches[0].type, couches[0].props["taille"]) == ("marqueur_vectoriel", 40)


def test_contenu_sans_cadre_respecte(catalogue):
    """Sans « respectFrame », ArcGIS donne au contenu, et non au cadre, la hauteur « size »."""
    couches, _ = _lire(_marqueur(_graphique(PETIT, _aplat()), respectFrame=False), catalogue=catalogue)
    assert (couches[0].type, couches[0].props["forme"], couches[0].props["taille"]) == ("marqueur_simple", "square", 20)


# --- ancrage --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("cles, attendu", [
    ({"anchorPoint": {"x": 0, "y": -0.5}}, (0, 10)),  # moitié de la hauteur : 10 pt vers le haut
    ({"anchorPoint": {"x": 0, "y": -5}, "anchorPointUnits": "Absolute"}, (0, 5)),
    ({"anchorPoint": {"x": 0, "y": -0.5}, "rotation": 90}, (-10, 0)),  # l'ancrage tourne avec le marqueur…
    ({"anchorPoint": {"x": 0, "y": -0.5}, "rotation": 90, "offsetX": 3, "offsetY": 4}, (-7, 4)),  # … pas le décalage
])
def test_ancrage(catalogue, cles, attendu):
    couches, _ = _lire(_marqueur(_graphique(CARRE, _aplat()), **cles), catalogue=catalogue)
    props = couches[0].props
    assert (props.get("decalage_x", 0), props.get("decalage_y", 0)) == pytest.approx(attendu)


# --- éléments portés par un point -------------------------------------------------------------------------
def test_caractere_dans_un_marqueur_garde_sa_place_dans_la_pile(catalogue):
    """Un caractère entre deux formes coupe le dessin en deux couches. Échelle : 20 pt pour 4 unités de cadre."""
    m = _marqueur(_graphique(CARRE, _aplat()), _porteur(1, 0, _caractere(rotation=10, offsetY=1)), _graphique(PETIT, _aplat(BLEU)), rotation=90)
    couches, rapport = _lire(m, catalogue=catalogue)
    assert [cs.type for cs in couches] == ["marqueur_vectoriel", "marqueur_police", "marqueur_vectoriel"]
    lettre = couches[1].props
    assert (lettre["caractere"], lettre["taille"], lettre["angle"]) == (65, 10, 100)
    assert (lettre["decalage_x"], lettre["decalage_y"]) == pytest.approx((-5, 5))  # (5, 5) tourné d'un quart de tour
    assert _messages(rapport) == []


def test_marqueur_dans_un_marqueur(catalogue):
    interne = _marqueur(_graphique({"rings": [[[0, 0], [0, 2], [1, 0], [0, 0]]]}, _aplat(BLEU)), size=2)
    couches, rapport = _lire(_marqueur(_porteur(0, 1, interne)), catalogue=catalogue)
    assert [(cs.type, cs.props["taille"], cs.props["decalage_y"]) for cs in couches] == [("marqueur_vectoriel", 10, 5)]
    for _ in range(6):
        interne = _marqueur(_porteur(0, 0, interne))
    couches, rapport = _lire(interne, catalogue=catalogue)
    assert any("trop profondément" in m for m in _messages(rapport))


def test_texte_dans_un_marqueur(catalogue):
    def texte(chaine, vertical="Center"):
        return {"type": "CIMMarkerGraphic", "geometry": {"x": 0, "y": 0}, "textString": chaine, "symbol": {
            "type": "CIMTextSymbol", "fontFamilyName": "Arial", "fontStyleName": "Bold", "height": 3,
            "horizontalAlignment": "Center", "verticalAlignment": vertical, "symbol": {"type": "CIMPolygonSymbol", "symbolLayers": [_aplat()]}}}
    couches, rapport = _lire(_marqueur(texte("P")), catalogue=catalogue)
    props = couches[0].props
    assert (props["caractere"], props["taille"], props["style_police"], props["couleur"]) == (ord("P"), 15, "gras", ROUGE + [255])
    assert _messages(rapport) == [] == _messages(rapport, "avertissement")
    assert any("non centré" in m for m in _messages(_lire(_marqueur(texte("P", "Baseline")), catalogue=catalogue)[1], "avertissement"))
    _, rapport = _lire(_marqueur(texte("Borne du canton, numéro 12")), catalogue=catalogue)
    assert any("« Borne du canton, num »" in m for m in _messages(rapport))


# --- pertes annoncées --------------------------------------------------------------------------------------
@pytest.mark.parametrize("marqueur, mot", [
    (_marqueur(_graphique(CARRE, {**_trait(), "effects": [{"type": "CIMGeometricEffectDashes"}]})), "CIMGeometricEffectDashes"),
    (_marqueur(_graphique(CARRE, _aplat(), effects=[{"type": "CIMGeometricEffectWave"}])), "CIMGeometricEffectWave"),
    (_marqueur(_graphique(CARRE, _aplat()), effects=[{"type": "CIMGeometricEffectWave"}]), "CIMGeometricEffectWave"),
    (_marqueur(_graphique(CARRE, {"type": "CIMHatchFill", "enable": True})), "CIMHatchFill"),
    (_marqueur(_porteur(0, 0, {"type": "CIMPictureMarker", "enable": True})), "CIMPictureMarker"),
    (_marqueur(_graphique({}, _aplat())), "sans géométrie"),
    (_marqueur(_graphique(CARRE, _aplat()), clippingPath={"type": "CIMClippingPath", "clippingType": "Intersect", "path": PETIT}), "Découpe"),
    (_marqueur(_graphique(CARRE, _aplat()), frame={}), "cercle de même taille"),
    (_marqueur(_graphique({"rings": [[[0]]]}, _aplat())), "cercle de même taille"),
])
def test_ce_qui_n_est_pas_repris_est_une_perte(catalogue, marqueur, mot):
    _, rapport = _lire(marqueur, catalogue=catalogue)
    assert len(_messages(rapport)) == 1 and mot in _messages(rapport)[0]


def test_decoupe_au_bord_du_cadre_sans_message(catalogue):
    decoupe = {"type": "CIMClippingPath", "clippingType": "Intersect", "path": CARRE}
    _, rapport = _lire(_marqueur(_graphique(PETIT, _aplat()), clippingPath=decoupe), catalogue=catalogue)
    assert _messages(rapport) + _messages(rapport, "avertissement") + _messages(rapport, "info") == []


@pytest.mark.parametrize("valeurs", [
    {"size": "x"}, {"rotation": []}, {"anchorPoint": {"x": "a"}}, {"markerGraphics": 3}, {"markerGraphics": [None]},
    {"markerGraphics": [{"geometry": {"rings": 5}, "symbol": {"symbolLayers": [_aplat()]}}]}, {"size": 1e308, "frame": {"ymax": 1e-300, "xmax": 1}},
    {"clippingPath": {"path": {"rings": [[[0]]]}}}, {"offsetX": None},
])
def test_marqueur_malforme_ne_leve_pas(catalogue, valeurs):
    assert api.convertir(_fichier({**_marqueur(_graphique(PETIT, _aplat())), **valeurs}), "p.lyrx", catalogue).reussi


def test_plafond_de_points_par_fichier(catalogue, monkeypatch):
    monkeypatch.setattr(marqueurs_lyrx, "MAX_POINTS_FICHIER", 12)
    a, b, c = (_marqueur(_graphique(PETIT, _aplat([i, 0, 0]))) for i in range(3))
    couches, rapport = _lire(a, b, c, a, catalogue=catalogue)  # le dernier est déjà converti : il ne compte pas deux fois
    assert sorted(cs.type for cs in couches) == ["marqueur_simple", "marqueur_vectoriel", "marqueur_vectoriel", "marqueur_vectoriel"]
    assert any("trop de points" in x for x in _messages(rapport))


def test_forme_repetee_par_ses_aplats(catalogue):
    """Un aplat opaque cache les précédents ; des centaines d'aplats transparents feraient un fichier énorme."""
    anneau = {"rings": [[[math.cos(i), math.sin(i)] for i in range(500)]]}
    couches, rapport = _lire(_marqueur(_graphique(anneau, *[_aplat([i, 0, 0]) for i in range(200)])), catalogue=catalogue)
    assert len(couches[0].props["dessin"]) == 1 and _messages(rapport) == []
    voiles = [{**_aplat(), "color": {"type": "CIMRGBColor", "values": [i, 0, 0, 10]}} for i in range(200)]
    couches, rapport = _lire(_marqueur(_graphique(anneau, *voiles)), catalogue=catalogue)
    assert [cs.type for cs in couches] == ["marqueur_simple"] and any("trop complexe" in x for x in _messages(rapport))


def test_marqueur_deja_converti_repris(catalogue, monkeypatch):
    lectures = []
    lire = dessins.analyser_cim
    monkeypatch.setattr(dessins, "analyser_cim", lambda *a: lectures.append(1) or lire(*a))
    m = _marqueur(_graphique(PETIT, _aplat()))
    couches, _ = _lire(m, {**m, "enable": False}, m, catalogue=catalogue)
    assert len(lectures) == 1 and [cs.actif for cs in couches] == [True, False, True]
    assert couches[0].props == couches[1].props and couches[0].props is not couches[1].props


def test_marqueur_vide_annonce_et_messages_comptes(catalogue):
    couches, rapport = _lire(_marqueur(), catalogue=catalogue)
    assert couches == [] and any("sans aucun dessin" in m for m in _messages(rapport, "info"))
    m = _marqueur(_graphique(PETIT, _aplat()), effects=[{"type": "CIMGeometricEffectWave"}])
    _, rapport = _lire(*[m] * 5, catalogue=catalogue)
    assert [e.nombre for e in rapport.entrees if "Effet géométrique" in e.message] == [5]


# --- bouts, coins et épaisseur des traits -----------------------------------------------------------------------
@pytest.mark.parametrize("bout, coin, svg_attendu", [
    ("Butt", "Miter", ("butt", "miter")), ("Square", "Bevel", ("square", "bevel")), ("Round", "Round", ("round", "round"))])
def test_bouts_et_coins_dans_les_deux_sens(catalogue, bout, coin, svg_attendu):
    trait = {**_trait(0.4), "capStyle": bout, "joinStyle": coin, "miterLimit": 6}
    ligne = {"type": "CIMMarkerGraphic", "geometry": {"paths": [[[-1, -1], [0, 1], [1, -1]]]},
             "symbol": {"type": "CIMLineSymbol", "symbolLayers": [trait]}}
    qlr = api.convertir(_fichier(_marqueur(ligne)), "p.lyrx", catalogue).donnees
    dessin = base64.b64decode(_options(qlr, "SvgMarker")["name"].removeprefix("base64:")).decode()
    assert f'stroke-linecap="{svg_attendu[0]}"' in dessin and f'stroke-linejoin="{svg_attendu[1]}"' in dessin
    assert ('stroke-miterlimit="6"' in dessin) == (coin == "Miter")
    relu = _retour(qlr, catalogue)["markerGraphics"][0]["symbol"]["symbolLayers"][0]
    assert (relu["capStyle"], relu["joinStyle"]) == (bout, coin) and (coin != "Miter" or relu["miterLimit"] == 6)


def test_coins_d_un_marqueur_simple(catalogue):
    trait = {**_trait(1), "capStyle": "Butt", "joinStyle": "Miter"}
    qlr = api.convertir(_fichier(_marqueur(_graphique(CARRE, trait, _aplat()))), "p.lyrx", catalogue).donnees
    options = _options(qlr, "SimpleMarker")
    assert (options["joinstyle"], options["cap_style"]) == ("miter", "flat")
    relu = _retour(qlr, catalogue)["markerGraphics"][0]["symbol"]["symbolLayers"][0]
    assert (relu["capStyle"], relu["joinStyle"]) == ("Butt", "Miter")


@pytest.mark.parametrize("proportionnel", [True, False])
def test_epaisseur_qui_suit_ou_non_la_taille(catalogue, proportionnel):
    m = _marqueur(_graphique(PETIT, _trait(0.5), _aplat()), scaleSymbolsProportionally=proportionnel)
    qlr = api.convertir(_fichier(m), "p.lyrx", catalogue).donnees
    options = _options(qlr, "SvgMarker")
    dessin = base64.b64decode(options["name"].removeprefix("base64:")).decode()
    assert ("param(outline-width)" in dessin) is not proportionnel
    if not proportionnel:
        assert float(options["outline_width"]) == pytest.approx(0.5 * 25.4 / 72, abs=1e-4)
    relu = _retour(qlr, catalogue)
    assert relu["scaleSymbolsProportionally"] is proportionnel
    if not proportionnel:
        assert relu["markerGraphics"][0]["symbol"]["symbolLayers"][0]["width"] == pytest.approx(0.5, abs=1e-3)


def test_pointe_d_un_coin_vif_gardee_dans_le_cadre():
    """La pointe dépasse de bien plus d'une demi-épaisseur : le dessin est réduit pour qu'elle ne soit pas coupée."""
    pointe = [[[-10, -40], [0, 45], [10, -40]]]
    rond = dessins.graphique("ligne", pointe, None, [0, 0, 0, 255], 4)
    vif = dessins.graphique("ligne", pointe, None, [0, 0, 0, 255], 4, {"jointure": "angle", "onglet": 20})
    coupe = dessins.graphique("ligne", pointe, None, [0, 0, 0, 255], 4, {"jointure": "angle", "onglet": 4})
    assert dessins.bornes(rond)[3] == dessins.bornes(coupe)[3] == 47
    assert dessins.bornes(vif)[3] == pytest.approx(45 + 2 / math.sin(math.atan(10 / 85)), abs=1e-6)
    assert dessins.normaliser([rond])[1] == 1 and dessins.normaliser([vif])[1] > 1.2


def test_taille_nulle_ne_dessine_rien(catalogue):
    couches, rapport = _lire(_marqueur(_graphique(PETIT, _aplat()), size=0), catalogue=catalogue)
    assert [cs.props["taille"] for cs in couches] == [0] and _messages(rapport) == []


@pytest.mark.parametrize("marqueur, mot", [
    (_marqueur({**_porteur(0, 0, _caractere()), "symbol": {"type": "CIMPointSymbol", "angle": 90, "symbolLayers": [_caractere()]}}), "Angle propre"),
    (_marqueur({**_porteur(0, 0, _caractere()), "symbol": {"type": "CIMPointSymbol", "scaleX": 0.3, "symbolLayers": [_caractere()]}}), "symbole d'un élément"),
    (_marqueur(_porteur(0, 0, _caractere(scaleX=0.3))), "d'un caractère"), (_caractere(scaleX=2), "d'un caractère"),
    (_marqueur({"type": "CIMMarkerGraphic", "geometry": {"x": 0, "y": 0}, "textString": "A", "symbol": {
        "type": "CIMTextSymbol", "height": 2, "offsetX": 5, "horizontalAlignment": "Center", "verticalAlignment": "Center"}}), "Décalage d'un texte"),
    (_marqueur(_graphique(PETIT, {"type": "CIMSolidFill", "enable": True, "color": None})), "Couleur illisible")])
def test_reglage_d_un_element_porte_annonce(catalogue, marqueur, mot):
    pertes = _messages(_lire(marqueur, catalogue=catalogue)[1])
    assert len(pertes) == 1 and mot in pertes[0]


# --- placement, taille calculée, écriture -------------------------------------------------------------------
def test_couches_d_un_marqueur_dans_la_meme_enveloppe(catalogue):
    placement = {"type": "CIMMarkerPlacementInsidePolygon", "gridType": "Fixed", "stepX": 30, "stepY": 30}
    m = _marqueur(_graphique(PETIT, _aplat()), _porteur(0, 0, _caractere()), markerPlacement=placement)
    qlr = api.convertir(_fichier(m, genre="CIMPolygonSymbol"), "p.lyrx", catalogue).donnees.decode()
    assert qlr.count('class="PointPatternFill"') == 1
    assert qlr.index('class="SvgMarker"') < qlr.index('class="FontMarker"')


def test_taille_calculee_suivie_par_chaque_couche(catalogue):
    m = _marqueur(_graphique(PETIT, _aplat()), _porteur(1, 0, _caractere()), primitiveName="m", scaleSymbolsProportionally=True)
    remplacement = {"type": "CIMPrimitiveOverride", "primitiveName": "m", "propertyName": "Size", "valueExpressionInfo": {"expression": "$feature.T"}}
    couches, rapport = _lire(m, catalogue=catalogue, primitiveOverrides=[remplacement])
    assert [cs.dynamiques["taille"].expression for cs in couches] == ['"T"', '("T") * 0.5']
    assert _messages(rapport) == [] and any("position de ses éléments" in x for x in _messages(rapport, "avertissement"))


def test_couleur_calculee_d_un_dessin_annoncee(catalogue):
    aplat = {**_aplat(), "primitiveName": "f"}
    remplacement = {"type": "CIMPrimitiveOverride", "primitiveName": "f", "propertyName": "Color", "valueExpressionInfo": {"expression": "$feature.C"}}
    _, rapport = _lire(_marqueur(_graphique(PETIT, aplat)), catalogue=catalogue, primitiveOverrides=[remplacement])
    assert any("« Color »" in x for x in _messages(rapport))


def test_dessin_ecrit_par_lyrx2qlr_reste_un_dessin(catalogue):
    """Un SVG de QGIS qui est un simple carré doit revenir en SVG, pas en marqueur simple."""
    m = _marqueur(*dessins.vers_cim([dessins.graphique("surface", [[[-50, -50], [-50, 50], [50, 50], [50, -50]]], ROUGE + [255], None, 0)],
                                    lambda c: _couleur(c[:3])), scaleSymbolsProportionally=True, frame={"xmin": -50, "ymin": -50, "xmax": 50, "ymax": 50})
    assert _lire(m, catalogue=catalogue)[0][0].type == "marqueur_vectoriel"


# --- angles et décalages : même sens dans les deux logiciels ---------------------------------------------------
def _options(donnees, classe):
    """Options de la première couche de symbole QGIS de cette classe."""
    couche = next(c for c in ET.fromstring(donnees).iter("layer") if c.get("class") == classe)
    return {o.get("name"): o.get("value") for o in couche.findall("Option/Option")}


def _retour(donnees, catalogue):
    lyrx = json.loads(api.convertir(donnees, "p.qlr", catalogue).donnees)
    return lyrx["layerDefinitions"][0]["renderer"]["symbol"]["symbol"]["symbolLayers"][0]


def test_angle_d_une_grille(catalogue):
    """« gridAngle » tourne en sens antihoraire, l'angle d'une grille QGIS en sens horaire (vu dans les deux logiciels)."""
    placement = {"type": "CIMMarkerPlacementInsidePolygon", "gridType": "Fixed", "stepX": 30, "stepY": 30, "gridAngle": 30}
    m = _marqueur(_graphique(CARRE, _aplat()), markerPlacement=placement)
    qlr = api.convertir(_fichier(m, genre="CIMPolygonSymbol"), "p.lyrx", catalogue).donnees
    assert float(_options(qlr, "PointPatternFill")["angle"]) % 360 == 330
    assert _retour(qlr, catalogue)["markerPlacement"]["gridAngle"] == 30


def test_angle_d_une_image_de_remplissage(catalogue):
    image = {"type": "CIMPictureFill", "enable": True, "url": "data:image/png;base64,iVBORw0KGgo=", "height": 20, "rotation": 30}
    qlr = api.convertir(_fichier(image, genre="CIMPolygonSymbol"), "p.lyrx", catalogue).donnees
    assert float(_options(qlr, "RasterFill")["angle"]) % 360 == 330
    assert _retour(qlr, catalogue)["rotation"] == 30


@pytest.mark.parametrize("marqueur, classe", [
    (_marqueur(_graphique(CARRE, _aplat())), "SimpleMarker"), (_marqueur(_graphique(PETIT, _aplat())), "SvgMarker"), (_caractere(), "FontMarker")])
def test_decalage_d_un_marqueur_tourne(catalogue, marqueur, classe):
    """QGIS tourne le décalage avec le marqueur, ArcGIS non : à 90°, 10 pt vers la droite s'écrivent vers le bas dans QGIS
    (y vers le bas, puis un quart de tour antihoraire)."""
    qlr = api.convertir(_fichier({**marqueur, "rotation": 90, "offsetX": 10, "offsetY": 0}), "p.lyrx", catalogue).donnees
    options = _options(qlr, classe)
    unite = {"MM": 25.4 / 72, "Point": 1}[options["offset_unit"]]
    assert [float(v) / unite for v in options["offset"].split(",")] == pytest.approx([0, 10], abs=0.01)
    if classe != "SvgMarker":  # sa lecture est testée avec les SVG
        relu = _retour(qlr, catalogue)
        assert (relu["offsetX"], relu.get("offsetY", 0), relu["rotation"]) == pytest.approx((10, 0, 90), abs=0.01)


def test_angle_en_sens_horaire(catalogue):
    """« rotateClockwise » : l'angle d'ArcGIS se lit alors en sens horaire, y compris dans un marqueur."""
    for marqueur in (_caractere(rotation=20, rotateClockwise=True), _marqueur(_graphique(PETIT, _aplat()), rotation=20, rotateClockwise=True),
                     _marqueur(_graphique(CARRE, _aplat()), rotation=20, rotateClockwise=True),
                     _marqueur(_porteur(0, 0, _caractere(rotation=20, rotateClockwise=True)))):
        couches, rapport = _lire(marqueur, catalogue=catalogue)
        assert couches[0].props["angle"] % 360 == 340 and _messages(rapport, "info") == []


def test_remplacement_d_un_caractere_garde_niveau_et_taille_calculee(catalogue):
    """Un caractère remplacé par une forme perdait son niveau de dessin et ses propriétés calculées, sans rien dire."""
    aplat = {**_aplat(), "primitiveName": "f"}
    lettre = _caractere(fontFamilyName="ESRI Default Marker", characterIndex=33, primitiveName="m", name="haut")
    lettre["symbol"]["symbolLayers"] = [aplat]
    rampe = ('// lyrx2qlr {"sorte": "rampe", "val_min": 0, "val_max": 10, "arrets": [[0, [255, 0, 0, 255]], [1, [0, 0, 255, 255]]], '
             '"discret": false, "nul": null}\nvar v = $feature.C;')
    lyrx = json.loads(_fichier(lettre, _aplat() | {"type": "CIMSolidFill"}, primitiveOverrides=[
        {"type": "CIMPrimitiveOverride", "primitiveName": "m", "propertyName": "Size", "valueExpressionInfo": {"expression": "$feature.T"}},
        {"type": "CIMPrimitiveOverride", "primitiveName": "f", "propertyName": "Color", "valueExpressionInfo": {"expression": rampe}}]))
    couche = lyrx["layerDefinitions"][0]
    couche["renderer"]["symbol"]["symbol"]["symbolLayers"][1:] = [{**_marqueur(_graphique(CARRE, _aplat())), "name": "bas"}]
    couche["symbolLayerDrawing"] = {"useSymbolLayerDrawing": True, "symbolLayers": [{"symbolLayerName": "haut"}, {"symbolLayerName": "bas"}]}
    qlr = api.convertir(json.dumps(lyrx).encode(), "p.lyrx", catalogue).donnees
    remplace = ET.fromstring(qlr).findall(".//renderer-v2/symbols/symbol/layer")[1]
    assert remplace.get("class") == "SimpleMarker" and remplace.get("pass") == "1"
    calculees = {o.get("name"): o for o in remplace.findall("data_defined_properties/Option/Option[@name='properties']/Option")}
    assert set(calculees) == {"size", "fillColor", "outlineColor"}
    expression = next(o.get("value") for o in calculees["size"].iter("Option") if o.get("name") == "expression")
    assert "0.661" in expression  # la forme est plus petite que le caractère


def test_caractere_remplace_par_un_dessin(catalogue):
    """Losange allongé : QGIS n'a pas cette forme, le catalogue en donne le dessin."""
    lettre = _caractere(fontFamilyName="ESRI Default Marker", characterIndex=88, size=40, rotation=20)
    resultat = api.convertir(_fichier(lettre), "p.lyrx", catalogue)
    options = _options(resultat.donnees, "SvgMarker")
    assert float(options["size"]) / {"MM": 25.4 / 72, "Point": 1}[options["size_unit"]] == pytest.approx(40 * 0.701, abs=0.01)
    assert float(options["angle"]) % 360 == 340
    assert any("un dessin de même forme" in e.message for e in resultat.rapport.entrees)


def test_dessin_de_police_verifie(catalogue):
    casse = {**catalogue.d, "polices": {**catalogue.d["polices"], "substitutions": [
        {"police": "P", "caractere": 1, "facteur_taille": 1, "dessin": [[[0, 0], ["a", 1]]]}]}}
    assert any("« dessin » illisible" in e for e in type(catalogue)(casse).verifier())


# --- images : hauteur dans ArcGIS, largeur dans QGIS ------------------------------------------------------------
def _png(largeur, hauteur):
    def morceau(nom, d):
        return struct.pack(">I", len(d)) + nom + d + struct.pack(">I", zlib.crc32(nom + d))
    d = (b"\x89PNG\r\n\x1a\n" + morceau(b"IHDR", struct.pack(">IIBBBBB", largeur, hauteur, 8, 2, 0, 0, 0))
         + morceau(b"IDAT", zlib.compress((b"\0" + b"\xc8\x1e\x1e" * largeur) * hauteur)) + morceau(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(d).decode()


@pytest.mark.parametrize("genre, couche, classe, cle_taille", [
    ("CIMPolygonSymbol", {"type": "CIMPictureFill", "height": 18}, "RasterFill", "width"),
    ("CIMPointSymbol", {"type": "CIMPictureMarker", "size": 18}, "RasterMarker", "size")])
@pytest.mark.parametrize("etirement", [1, 0.625])
def test_image_non_carree(catalogue, genre, couche, classe, cle_taille, etirement):
    couche = {**couche, "enable": True, "url": _png(48, 24), "scaleX": etirement}
    resultat = api.convertir(_fichier(couche, genre=genre), "p.lyrx", catalogue)
    o = _options(resultat.donnees, classe)
    points = {"MM": 25.4 / 72, "Point": 1}[o[cle_taille + "_unit"]]
    assert float(o[cle_taille]) / points == pytest.approx(36 * etirement, abs=0.01)
    if etirement != 1:
        if classe == "RasterFill":
            assert float(o["height"]) / points == pytest.approx(18, abs=0.01)
        else:
            assert float(o["fixedAspectRatio"]) == pytest.approx(0.8)
    relu = _retour(resultat.donnees, catalogue)
    assert relu["height" if classe == "RasterFill" else "size"] == pytest.approx(18, abs=0.01)
    assert relu.get("scaleX", 1) == pytest.approx(etirement)


def test_image_de_proportions_inconnues_annoncee(catalogue):
    couche = {"type": "CIMPictureFill", "enable": True, "url": "data:image/png;base64,iVBORw0KGgo=", "height": 20}
    _, rapport = _lire(couche, catalogue=catalogue, genre="CIMPolygonSymbol")
    resultat = api.convertir(_fichier(couche, genre="CIMPolygonSymbol"), "p.lyrx", catalogue)
    assert any("Proportions de l'image inconnues" in e.message for e in resultat.rapport.entrees)


def test_dimensions_d_une_image():
    def url(d):
        return "data:image/x;base64," + base64.b64encode(d).decode()
    jpeg = b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x11\x08" + struct.pack(">HH", 30, 40) + b"\0" * 12
    assert images.dimensions(_png(48, 24)) == (48, 24)
    assert images.dimensions(url(jpeg)) == (40, 30)
    assert images.dimensions(url(b"GIF89a" + struct.pack("<HH", 7, 5))) == (7, 5)
    assert images.dimensions(url(b"BM" + b"\0" * 16 + struct.pack("<ii", 32, -16))) == (32, 16)
    for mauvais in (None, "", "image.png", url(b""), url(b"\xff\xd8\xff\xe0\xff"), url(b"\xff\xd8\xff\xe0\x00\x00"), url(b"\x89PNG\r\n\x1a\n")):
        assert images.dimensions(mauvais) is None


# --- ancrage d'un caractère ou d'une image, enveloppe, halo ------------------------------------------------------
@pytest.mark.parametrize("couche, attendu", [
    (_caractere(anchorPoint={"x": 4, "y": 0}, anchorPointUnits="Absolute"), (-4, 0)),
    (_caractere(anchorPoint={"x": 4, "y": 0}, anchorPointUnits="Absolute", rotation=90, offsetX=1), (1, -4)),
    ({"type": "CIMPictureMarker", "url": _png(48, 24), "size": 10, "anchorPoint": {"x": 0.5, "y": -0.5}, "anchorPointUnits": "Relative"}, (-10, 5))])
def test_ancrage_d_un_caractere_ou_d_une_image(catalogue, couche, attendu):
    couches, rapport = _lire(couche, catalogue=catalogue)
    props = couches[0].props
    assert (props.get("decalage_x", 0), props.get("decalage_y", 0)) == pytest.approx(attendu)
    assert _messages(rapport, "avertissement") == []


def test_ancrage_relatif_d_un_caractere_annonce(catalogue):
    _, rapport = _lire(_caractere(anchorPoint={"x": 0, "y": -0.5}, anchorPointUnits="Relative"), catalogue=catalogue)
    assert any("Point d'ancrage" in m for m in _messages(rapport, "avertissement"))


def test_premier_marqueur_eteint_ne_cache_pas_les_autres(catalogue):
    placement = {"type": "CIMMarkerPlacementInsidePolygon", "gridType": "Fixed", "stepX": 30, "stepY": 30}
    eteint = _marqueur(_graphique(CARRE, _aplat()), markerPlacement=placement, enable=False)
    allume = _marqueur(_graphique(CERCLE, _aplat()), markerPlacement=placement)
    for couches in ((eteint, allume), (allume, eteint)):
        racine = ET.fromstring(api.convertir(_fichier(*couches, genre="CIMPolygonSymbol"), "p.lyrx", catalogue).donnees)
        enveloppe, = [c for c in racine.iter("layer") if c.get("class") == "PointPatternFill"]
        assert enveloppe.get("enabled") == "1"
        assert sorted(c.get("enabled") for c in enveloppe.iter("layer") if c.get("class") == "SimpleMarker") == ["0", "1"]


def test_halo_d_un_symbole_annonce(catalogue):
    lyrx = json.loads(_fichier(_marqueur(_graphique(CARRE, _aplat()))))
    lyrx["layerDefinitions"][0]["renderer"]["symbol"]["symbol"].update(haloSize=1, haloSymbol={"type": "CIMPolygonSymbol", "symbolLayers": [_aplat()]})
    rapport = api.convertir(json.dumps(lyrx).encode(), "p.lyrx", catalogue).rapport
    assert any("Halo du symbole" in m for m in _messages(rapport))


def test_contour_des_surfaces_en_sens_horaire(catalogue):
    """ArcGIS parcourt les contours en sens horaire ; QGIS, dans le sens des données si on ne le lui dit pas."""
    for genre, attendu in (("CIMPolygonSymbol", "1"), ("CIMPointSymbol", "0")):
        qlr = api.convertir(_fichier(_aplat() if attendu == "1" else _caractere(), genre=genre), "p.lyrx", catalogue).donnees
        assert ET.fromstring(qlr).find(".//renderer-v2/symbols/symbol").get("force_rhr") == attendu
