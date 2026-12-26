"""Socle du dessin vectoriel neutre : dessins.py, svg.py, type de propriété « dessin », taille calculée
multipliée, résolveur de symboles SVG. Tous les cas sont inventés."""
from __future__ import annotations

import base64
import copy
import inspect
import json
import math
import time
import xml.etree.ElementTree as ET

import pytest

from lyrx2qlr import api, dessins, dynamiques, non_zero, svg, xml_sur
from lyrx2qlr.catalogue import Catalogue
from lyrx2qlr.modele import Classe, Couche, CoucheSymbole, Document, Dynamique, Rendu, Symbole
from lyrx2qlr.proprietes import Convertisseur
from lyrx2qlr.rapport import Rapport

ROUGE, NOIR, BLEU = [200, 30, 30, 255], [0, 0, 0, 255], [20, 60, 220, 128]
CARRE = [[-50, -50], [-50, 50], [50, 50], [50, -50], [-50, -50]]
TROU = [[-20, -20], [20, -20], [20, 20], [-20, 20], [-20, -20]]
CERCLE = [[30, 0]] + dessins.arc_beziers(0, 0, 30, 0, 0, 30, 0, 2 * math.pi)


def _dessin():
    return [dessins.graphique("surface", [CARRE, TROU], ROUGE, None, 0),
            dessins.graphique("surface", [CERCLE], None, NOIR, 4),
            dessins.graphique("ligne", [[[-30, -30], [30, 30.5]]], None, NOIR, 2.5)]


def _document(dessin, **props):
    cs = CoucheSymbole("marqueur_vectoriel", {"dessin": dessin, "taille": 20.0, "angle": 30.0, "decalage_x": 3.0,
                                              "decalage_y": 5.0, **props})
    return Document([Couche("points", "point", rendu=Rendu("unique", classes=[Classe(Symbole("point", [cs]))]))])


def _lire(texte, fond=None, trait=None, largeur=0.0):
    return svg.depuis_svg(xml_sur.lire(texte), {"fond": fond, "trait": trait, "largeur": largeur})


def _svg(contenu, vue="0 0 100 100"):
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vue}">{contenu}</svg>'


def _boite(contours):
    points = [p for c in contours for p in dessins.aplati(c, 16)]
    return [round(f(p[i] for p in points), 1) for f in (min, max) for i in (0, 1)]


# --- écriture dans les deux formats, puis relecture ---------------------------------------------------
def test_dessin_ecrit_et_relu_dans_arcgis(catalogue):
    doc = _document(_dessin())
    rapport = Rapport()
    lyrx = json.loads(api.ecrire(doc, ".lyrx", catalogue, rapport))
    marqueur = lyrx["layerDefinitions"][0]["renderer"]["symbol"]["symbol"]["symbolLayers"][0]
    assert marqueur["type"] == "CIMVectorMarker" and marqueur["size"] == 20 and marqueur["rotation"] == 30
    assert (marqueur["offsetX"], marqueur["offsetY"]) == (3, 5)
    assert marqueur["respectFrame"] and marqueur["scaleSymbolsProportionally"]
    assert len(marqueur["markerGraphics"]) == 3
    conv = Convertisseur(catalogue, rapport)
    dessin, facteur, restes = dessins.depuis_cim(marqueur, lambda c: conv.couleur_lyrx_vers_pivot(c, ""))
    assert (dessin, facteur, restes) == (_dessin(), 1, [])
    assert rapport.compter("perte") == 0


def test_dessin_ecrit_et_relu_dans_qgis(catalogue):
    rapport = Rapport()
    qlr = ET.fromstring(api.ecrire(_document(_dessin()), ".qlr", catalogue, rapport))
    couche = next(c for c in qlr.iter("layer") if c.get("class") == "SvgMarker")
    props = {o.get("name"): o.get("value") for o in couche.findall("Option/Option")}
    assert props["color"] == "200,30,30,255" and props["outline_color"] == "0,0,0,255"
    assert float(props["angle"]) == -30
    texte = base64.b64decode(props["name"].removeprefix("base64:"))
    dessin, facteur, proportion, notes = _lire(texte, ROUGE, NOIR)
    assert (dessin, facteur, proportion, notes) == (_dessin(), 1, 1, [])
    # La couleur commune se règle dans QGIS
    assert _lire(texte, BLEU, NOIR)[0][0]["fond"] == BLEU
    assert rapport.compter("perte") == 0


def test_dessin_de_plusieurs_couleurs_garde_les_siennes():
    dessin = [dessins.graphique("surface", [CARRE], ROUGE, None, 0), dessins.graphique("surface", [TROU], BLEU, None, 0)]
    texte, couleurs = svg.vers_svg(dessin)
    assert couleurs == {"fond": None, "trait": None, "largeur": None} and "param(" not in texte
    assert _lire(texte)[0] == dessin


def test_dessin_affiche_par_qgis(qgis_app, catalogue):
    """QGIS charge la couche et dessine le SVG intégré : fond rouge, trou vide, à la bonne taille."""
    from qgis.core import QgsReadWriteContext, QgsSymbolLayerUtils
    from qgis.PyQt.QtCore import QSize
    from qgis.PyQt.QtXml import QDomDocument
    dessin = [dessins.graphique("surface", [CARRE, TROU], ROUGE, None, 0)]
    qlr = ET.fromstring(api.ecrire(_document(dessin, angle=0, decalage_x=0, decalage_y=0), ".qlr", catalogue))
    document = QDomDocument()
    document.setContent(ET.tostring(qlr.find(".//renderer-v2/symbols/symbol"), encoding="unicode"))
    symbole = QgsSymbolLayerUtils.loadSymbol(document.documentElement(), QgsReadWriteContext())
    assert symbole.symbolLayer(0).layerType() == "SvgMarker"
    image = symbole.asImage(QSize(100, 100))
    centre, bord = image.pixelColor(50, 50), image.pixelColor(50, 41)  # taille de 20 pt : 27 pixels
    assert (bord.red(), bord.green(), bord.blue()) == (200, 30, 30)
    assert centre.alpha() == 0 or centre.lightness() > 240


# --- dessins.py -----------------------------------------------------------------------------------------
def test_contenu_qui_depasse_du_cadre_reduit_une_seule_fois():
    grand = [dessins.graphique("surface", [[[-100, 0], [0, 100], [100, 0]]], ROUGE, None, 0)]
    dessin, facteur = dessins.normaliser(grand)
    assert facteur == 2 and _boite(dessin[0]["contours"]) == [-50, 0, 50, 50]
    assert dessins.normaliser(dessin) == (dessin, 1.0)


def _marqueur(geometrie, **cles):
    return {"type": "CIMVectorMarker", "size": 10, "frame": {"xmin": -5, "ymin": -5, "xmax": 5, "ymax": 5},
            "respectFrame": True, "markerGraphics": [{"geometry": geometrie, "symbol": {"symbolLayers": [
                {"type": "CIMSolidFill", "enable": True, "color": ROUGE}]}}], **cles}


@pytest.mark.parametrize("arc, boite", [
    ({"a": [[0, 5], [0, 0], 0, 1]}, [-50, -50, 50, 50]),  # cercle complet
    ({"a": [[0, 5], [0, 0], 0, 1, 0, 2.5, 2]}, [-25, -50, 25, 50]),  # ellipse, rayons 2,5 et 5
    ({"c": [[0, -5], [5, 0]]}, [0, -50, 50, 50]),  # demi-disque qui passe à droite
    ({"c": [[0, -5], [-5, 0]]}, [-50, -50, 0, 50]),
])
def test_arcs_d_arcgis(arc, boite):
    dessin, facteur, _ = dessins.depuis_cim(_marqueur({"curveRings": [[[0, 5], arc]]}), lambda c: c)
    assert facteur == 1 and _boite(dessin[0]["contours"]) == boite


def test_boucle_d_une_seule_courbe_gardee():
    dessin, _, _ = dessins.depuis_cim(_marqueur({"curveRings": [[[0, 0], {"b": [[0, 0], [5, 5], [-5, 5]]}]]}), lambda c: c)
    assert len(dessin) == 1


def test_cadre_large_et_epaisseur_du_trait():
    """« size » est la hauteur du cadre : pour un cadre deux fois plus large, le carré fait deux fois la taille."""
    trait = [{"type": "CIMSolidStroke", "enable": True, "width": 1, "color": NOIR}]
    m = _marqueur({"paths": [[[-10, 0], [10, 0]]]}, frame={"xmin": -20, "ymin": -10, "xmax": 20, "ymax": 10})
    m["markerGraphics"][0]["symbol"]["symbolLayers"] = trait
    dessin, facteur, _ = dessins.depuis_cim(m, lambda c: c)
    assert facteur == 2 and dessin[0]["largeur"] == 5  # 1 pt sur un carré de 20 pt
    dessin, _, _ = dessins.depuis_cim({**m, "scaleSymbolsProportionally": True}, lambda c: c)
    assert dessin[0]["largeur"] == 2.5  # 1 unité sur les 40 du cadre


def test_restes_rendus_a_l_appelant():
    m = _marqueur({"x": 0, "y": 0})
    assert dessins.depuis_cim(m, lambda c: c) == ([], 1, m["markerGraphics"])
    m = _marqueur({"rings": [CARRE]})
    m["markerGraphics"][0]["symbol"]["symbolLayers"].append({"type": "CIMHatchFill", "enable": True})
    dessin, _, restes = dessins.depuis_cim(m, lambda c: c)
    assert len(dessin) == 1 and [r["type"] for r in restes] == ["CIMHatchFill"]


@pytest.mark.parametrize("change", [
    {"frame": {}}, {"frame": {"xmin": None}}, {"markerGraphics": [{"geometry": {"rings": [[[0]]]}}]},
    {"markerGraphics": [{"geometry": {"curveRings": [[[0, 0], {"b": [[1, 1]]}]]}}]},
    {"markerGraphics": [{"geometry": {"curveRings": [[[0, 0], {"z": 1}]]}}]},
    {"markerGraphics": [{"geometry": {"curveRings": [[[0, 0], {"c": [[0, 0], [1, 1]]}]]}}]},
    {"markerGraphics": [{"geometry": {"rings": [[[0, 0]] * 20_001]}}]},
])
def test_marqueur_illisible_refuse(change):
    with pytest.raises(dessins.DessinRefuse):
        dessins.depuis_cim({**_marqueur({"rings": [CARRE]}), **change}, lambda c: c)


# --- svg.py -----------------------------------------------------------------------------------------------
def test_formes_et_facteur_d_un_svg_haut():
    """QGIS compte la largeur du SVG : pour un SVG deux fois plus haut, le carré fait deux fois la taille."""
    dessin, facteur, proportion, notes = _lire(_svg('<rect width="100%" height="50%" rx="10"/>', "0 0 100 200"))
    assert (facteur, proportion, notes) == (2, 2, [])
    assert _boite(dessin[0]["contours"]) == [-25, 0, 25, 50] and dessin[0]["fond"] == NOIR


def test_drapeaux_d_arc_colles_et_commandes_relatives():
    a = _lire(_svg('<path d="M10 50A40 40 0 0 1 90 50Z"/>'))[0]
    b = _lire(_svg('<path d="m10 50a40 40 0 0180 0z"/>'))[0]
    assert a == b and _boite(a[0]["contours"]) == [-40, 0, 40, 40]


def test_parametres_de_qgis():
    contenu = ('<g transform="scale(2)"><rect x="5" y="5" width="20" height="20" fill="param(fill) #FFF" '
               'fill-opacity="param(fill-opacity)" stroke="param(outline)" stroke-width="param(outline-width) 1"/></g>')
    g = _lire(_svg(contenu), BLEU, NOIR, 0.02)[0][0]
    assert (g["fond"], g["trait"], g["largeur"]) == (BLEU, NOIR, 4)  # 2 % de la largeur, agrandi deux fois par le SVG
    assert _lire(_svg(contenu))[0][0]["fond"] == [255, 255, 255, 255]
    assert "inconnu" in _lire(_svg('<circle cx="50" cy="50" r="5" fill="param(autre) #123"/>'))[3][0]


def test_style_css_et_opacites():
    contenu = '<style>/* x */ .a{fill:#f00;opacity:.5} #b{fill:rgba(0,0,255,.5)}</style><circle cx="9" cy="9" class="a" r="5"/><circle cx="9" cy="9" id="b" r="5"/>'
    dessin, _, _, notes = _lire(_svg(contenu))
    assert [g["fond"] for g in dessin] == [[255, 0, 0, 128], [0, 0, 255, 128]] and notes == []


def test_regle_non_nulle():
    """Un carré dans un autre : trou seulement s'il tourne à l'envers ; sinon il ne compte pas."""
    dehors, meme_sens, envers = "M0 0H90V90H0Z", "M30 30H60V60H30Z", "M30 30V60H60V30Z"
    assert [len(g["contours"]) for g in _lire(_svg(f'<path d="{dehors}{meme_sens}"/>'))[0]] == [1]
    trait = 'stroke="#f00" stroke-width="2"'  # le trait, lui, suit les deux contours
    assert [len(g["contours"]) for g in _lire(_svg(f'<path d="{dehors}{meme_sens}" {trait}/>'))[0]] == [1, 2]
    assert [len(g["contours"]) for g in _lire(_svg(f'<path d="{dehors}{envers}"/>'))[0]] == [2]
    assert [len(g["contours"]) for g in _lire(_svg(f'<path fill-rule="evenodd" d="{dehors}{meme_sens}"/>'))[0]] == [2]


def _entoure(contours, x, y):
    """(tours autour du point, croisements d'une demi-droite) : règles « non nulle » et « pair-impair »."""
    tours = croisements = 0
    for contour in contours:
        plat = [p[:2] for p in dessins.aplati(contour, 24)]
        for a, b in zip(plat, plat[1:] + plat[:1]):
            if min(a[1], b[1]) <= y < max(a[1], b[1]) and x < a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
                tours += 1 if b[1] > a[1] else -1
                croisements += 1
    return tours, croisements


@pytest.mark.parametrize("trace", [
    "M50 5L79 95L3 38L97 38L21 95z",  # étoile qui se recoupe
    "M10 10H60V60H10ZM40 40H90V90H40Z", "M10 10H50V50H10ZM10 10H50V50H10Z", "M10 10H90V90H10ZM10 10H50V50H10Z",
    "M10 50A30 30 0 1 0 70 50A30 30 0 1 0 10 50ZM30 50A30 30 0 1 0 90 50A30 30 0 1 0 30 50Z",
    "M10 10H90V90H10ZM20 20H80V80H20ZM30 30V60H60V30ZM35 35V55H55V35Z", "M10 10L90 90V10L10 90z",
    "M5 5L80 60L20 90L60 10L70 80L10 40L90 30z",
])
def test_remplissage_non_nul_exact(trace):
    contours = [points for points, _ in svg.tracer(trace)]
    remplis, _ = non_zero.remplir(contours, svg.MAX_TRAVAIL)
    for i in range(40):
        for j in range(40):
            x, y = i * 2.5 + 0.61, j * 2.5 + 0.83
            assert (_entoure(contours, x, y)[0] != 0) == (_entoure(remplis, x, y)[1] % 2 == 1), (x, y)


def test_calculs_de_remplissage_bornes_pour_tout_le_fichier(catalogue):
    """Des dizaines de tracés emmêlés : la conversion reste rapide et le rapport dit ce qui n'est pas calculé."""
    couches = ""
    for j in range(60):
        points = "L".join(f"{(i * 7919 + j * 31) % 199} {(i * 104729 + j * 17) % 197}" for i in range(400))
        contenu = base64.b64encode(_svg(f'<path d="M{points}z"/>').encode()).decode()
        couches += (f'<layer class="SvgMarker" enabled="1"><Option type="Map"><Option name="name" value="base64:{contenu}"/>'
                    '<Option name="size" value="5"/></Option></layer>')
    qml = ('<qgis version="3.44"><renderer-v2 type="singleSymbol"><symbols><symbol type="marker" name="0" alpha="1">'
           f'{couches}</symbol></symbols></renderer-v2><layerGeometryType>0</layerGeometryType></qgis>')
    debut = time.perf_counter()
    resultat = api.convertir(qml.encode(), "x.qml", catalogue)
    assert time.perf_counter() - debut < 4  # deux secondes au plus sur un poste libre
    assert resultat.reussi and any("trous à vérifier" in e.message for e in resultat.rapport.entrees)


def test_meme_trace_compte_une_seule_fois():
    trace = _svg('<path d="M50 5L79 95L3 38L97 38L21 95z" fill="param(fill)"/>')
    budget = svg.budget_neuf()
    restes = []
    for rouge in range(4):
        dessin, _, _, notes = svg.depuis_svg(xml_sur.lire(trace.encode()), {"fond": [rouge, 0, 0, 255]}, budget)
        restes.append(budget["reste"])
        assert notes == [] and dessin
    assert restes[0] < svg.MAX_TRAVAIL and len(set(restes)) == 1
    epuise = {**svg.budget_neuf(), "reste": 0}
    assert any("trous à vérifier" in n for n in svg.depuis_svg(xml_sur.lire(trace.encode()), {"fond": [0, 0, 0, 255]}, epuise)[3])


def _surface_a_marqueurs(force_rhr="0", decalage="0", orienter="1", forme="circle", decalage_marqueur="0,0", genre="fill"):
    return (f'<qgis version="3.44"><renderer-v2 type="singleSymbol"><symbols><symbol type="{genre}" name="0" alpha="1" force_rhr="{force_rhr}">'
            '<layer class="MarkerLine" enabled="1"><Option type="Map"><Option name="placements" value="Interval"/><Option name="interval" value="5"/>'
            f'<Option name="offset" value="{decalage}"/><Option name="rotate" value="{orienter}"/></Option>'
            '<symbol type="marker" name="@0@0" alpha="1"><layer class="SimpleMarker" enabled="1"><Option type="Map">'
            f'<Option name="name" value="{forme}"/><Option name="size" value="2"/><Option name="offset" value="{decalage_marqueur}"/></Option>'
            f'</layer></symbol></layer></symbol></symbols></renderer-v2><layerGeometryType>{1 if genre == "line" else 2}</layerGeometryType></qgis>')


@pytest.mark.parametrize("cas, annonce", [
    ({}, False), ({"forme": "square"}, False), ({"forme": "cross"}, False), ({"decalage": "1"}, True), ({"forme": "triangle"}, True),
    ({"decalage_marqueur": "0,1"}, True), ({"forme": "triangle", "orienter": "0"}, False), ({"decalage": "1", "force_rhr": "1"}, False),
    ({"decalage": "1", "genre": "line"}, False)])
def test_cote_des_marqueurs_de_contour_annonce(catalogue, cas, annonce):
    resultat = api.convertir(_surface_a_marqueurs(**cas).encode(), "x.qml", catalogue)
    assert any("sens horaire" in e.message for e in resultat.rapport.entrees) == annonce


def test_bouts_et_coins_par_defaut_du_svg():
    g = _lire(_svg('<path d="M20 90L50 20L80 90" fill="none" stroke="#000" stroke-width="9"/>'))[0][0]
    assert dessins.reglages(g) == {"bout": "plat", "jointure": "angle", "onglet": 4}


def test_transparence_moyenne_d_un_degrade():
    degrade = '<linearGradient id="d"><stop stop-color="red"/><stop offset="1" stop-color="red" stop-opacity="0"/></linearGradient>'
    assert _lire(_svg(degrade + '<rect width="9" height="9" fill="url(#d)"/>'))[0][0]["fond"] == [255, 0, 0, 128]


def test_attribut_devant_la_feuille_de_style_comme_dans_qgis():
    style = '<style>#z{fill:#00f}.a{fill:#0f0}rect{fill:#f00}</style>'
    dessin = _lire(_svg(style + '<rect width="9" height="9"/><rect class="a" width="9" height="9"/>'
                        '<rect id="z" class="a" width="9" height="9"/><rect class="a" fill="darkorange" width="9" height="9"/>'))[0]
    assert [g["fond"][:3] for g in dessin] == [[255, 0, 0], [0, 255, 0], [0, 0, 255], [255, 140, 0]]


def test_svg_sans_cadre_ni_taille_cadre_sur_son_contenu():
    dessin, facteur, proportion, notes = _lire('<svg xmlns="http://www.w3.org/2000/svg"><rect x="5" y="5" width="40" height="90"/></svg>')
    assert _boite(dessin[0]["contours"]) == pytest.approx([-22.2, -50, 22.2, 50]) and (facteur, proportion, notes) == (2.25, 2.25, [])


def test_dessin_hors_du_cadre_retire_sans_message():
    dessin, _, _, notes = _lire(_svg('<rect width="9" height="9"/><rect x="200" width="9" height="9"/><rect width="9" height="9" clip-path="url(#c)"/>'))
    assert (len(dessin), notes) == (2, [])  # QGIS ne montre pas le deuxième, et ignore « clip-path »


@pytest.mark.parametrize("contenu", [
    '<path id="a" d="' + "M0 0" * 19_000 + '"/>' + '<use href="#a"/>' * 1000,
    '<polygon id="a" points="' + " " * 800_000 + '"/>' + '<use href="#a"/>' * 1000,
    "<style>" + "".join(f".a{i}{{fill:#000}}" for i in range(500)) + '</style>' + '<g class="a1 a2"/>' * 9000,
    '<path d="M0 0' + "".join(f"L{i * 7919 % 100} {i * 104729 % 97}" for i in range(3000)) + 'z"/>',
])
def test_svg_hostile_lu_vite(contenu):
    debut = time.perf_counter()
    try:
        _lire(_svg(contenu))
    except dessins.DessinRefuse:
        pass
    assert time.perf_counter() - debut < 2


@pytest.mark.parametrize("contenu, mot", [
    ("<text>a</text>", "texte"), ('<image href="file:///c:/x"/>', "image"), ('<use href="http://exemple.test/a#b"/>', "lien externe"),
    ('<pattern id="p"/><circle cx="50" cy="50" r="5" fill="url(#p)"/>', "motif"), ('<circle cx="50" cy="50" r="5" fill="bidule"/>', "couleur"),
    ('<linearGradient id="d"><stop stop-color="red"/><stop offset="1"/></linearGradient><circle cx="50" cy="50" r="5" fill="url(#d)"/>', "dégradé"),
    ('<circle cx="50" cy="50" r="5" mask="url(#c)"/>', "découpe"), ('<bidule/>', "bidule"), ('<style>a > b{fill:red}</style>', "règle"),
    ('<line x1="5" y1="5" x2="9" y2="9" stroke="red" stroke-dasharray="2 1"/>', "tirets"),
    ('<linearGradient id="d"><stop stop-opacity="0"/><stop offset="1"/></linearGradient><rect width="9" height="9" fill="url(#d)"/>', "transparence"),
    ('<rect x="-20" width="90" height="9"/>', "dépasse"), ('<svg x="5"><rect width="9" height="9"/></svg>', "imbriqué"),
    ('<g transform="scale(1,.2)"><circle cx="50" cy="250" r="40" fill="none" stroke="red" stroke-width="9"/></g>', "étiré"),
])
def test_ce_qui_n_est_pas_repris_est_note(contenu, mot):
    notes = _lire(_svg(contenu))[3]
    assert len(notes) == 1 and mot in notes[0]


@pytest.mark.parametrize("arc", ["1e200 1e-200", "1e-200 1e200", "1e200 1e200", "1e-200 1e-200", "1e999 1"])
@pytest.mark.parametrize("drapeaux", ["0 0", "0 1", "1 0", "1 1"])
def test_arc_aux_rayons_extremes(arc, drapeaux):
    """Un rayon énorme levait OverflowError : maintenant un dessin, ou un refus propre."""
    try:
        dessin = _lire(_svg(f'<path d="M0 0A{arc} 0 {drapeaux} 5 5L9 0Z"/>'))[0]
    except dessins.DessinRefuse:
        return
    assert all(math.isfinite(v) for g in dessin for c in g["contours"] for p in c for v in p)


@pytest.mark.parametrize("contenu", [
    '<g id="a"><use href="#a"/></g>', "<g>" * 60 + "</g>" * 60, '<path d="M0 0' + "L1 1" * 30_000 + '"/>',
    "".join(f'<g id="a{i}">' + f'<use href="#a{i + 1}"/>' * 10 + "</g>" for i in range(9)) + '<g id="a9"><path d="M0 0L1 1"/></g>',
    '<path d="M0 0L1e300 5Z"/>', '<g transform="scale(1e300)"><circle r="1e300"/></g>',
])
def test_svg_hostile_refuse_vite(contenu):
    debut = time.perf_counter()
    with pytest.raises((ValueError, ArithmeticError)):
        _lire(_svg(contenu))
    assert time.perf_counter() - debut < 5


# --- taille calculée, résolveur, catalogue ----------------------------------------------------------------
def test_multiplier_une_taille_calculee():
    directe = Dynamique('"T"', unite="MM")
    assert dynamiques.multiplier(directe, 1) is directe
    assert dynamiques.multiplier(directe, 1.5) == Dynamique('("T") * 1.5', unite="MM")
    tr = {"sorte": "taille", "methode": "surface", "exposant": 0.5, "val_min": 0, "val_max": 10, "min": 1, "max": 4, "nul": 0}
    doublee = dynamiques.multiplier(Dynamique('"T"', tr), 2).transformation
    assert (doublee["min"], doublee["max"], doublee["nul"], doublee["val_max"]) == (2, 8, 0, 10) and tr["max"] == 4
    with pytest.raises(dynamiques.NonConvertible):
        dynamiques.multiplier(Dynamique('"T"', {"sorte": "rampe"}), 2)


def test_taille_calculee_d_un_dessin(catalogue):
    doc = _document(_dessin())
    doc.couches[0].rendu.classes[0].symbole.couches[0].dynamiques["taille"] = Dynamique('"T"', unite="Point")
    rapport = Rapport()
    assert b'"propertyName": "Size"' in api.ecrire(doc, ".lyrx", catalogue, rapport)
    assert b'name="size" type="Map"' in api.ecrire(doc, ".qlr", catalogue, rapport).replace(b'type="Map" name="size"', b'name="size" type="Map"')
    assert rapport.compter("perte") == 0


def test_resolveur_accepte_partout(tmp_path, catalogue):
    qlr = api.ecrire(_document(_dessin()), ".qlr", catalogue)
    (tmp_path / "a.qlr").write_bytes(qlr)
    for fonction in (api.lire, api.convertir, api.convertir_fichier, api.convertir_lot):
        assert list(inspect.signature(fonction).parameters)[-1] == "svg"
    assert api.convertir(qlr, "a.qlr", catalogue, svg=lambda nom: None).reussi
    assert api.convertir_fichier(tmp_path / "a.qlr", svg=lambda nom: None).reussi
    assert api.convertir_lot([("a.qlr", qlr)], svg=lambda nom: None)[1][0].reussi


def test_catalogue_controle_le_type_dessin(catalogue):
    d = copy.deepcopy(catalogue.d)
    entree = next(c for c in d["symboles"]["couches"] if c.get("pivot") == "marqueur_vectoriel")
    del next(p for p in entree["proprietes"] if p["type"] == "dessin")["qgis_couleurs"]
    assert any("qgis_couleurs" in e for e in Catalogue(d).verifier())
    assert catalogue.couche_par_qgis("SvgMarker", {}) is None  # le code de lecture choisira ce type lui-même
