"""Améliorations du modèle (feuille de route « amélioration du modèle », étape 1) : niveaux de
symboles, rendu « Aucun symbole », opacité d'un symbole, cadres d'étiquettes, rotation selon un champ."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET

import pytest

from conftest import comparer_documents
from lyrx2qlr import api
from lyrx2qlr.modele import Classe, Couche, CoucheSymbole, Document, Placement, Rendu, Symbole
from lyrx2qlr.rapport import Rapport


def _aplat(couleur, niveau=None):
    return CoucheSymbole("remplissage_uni", {"couleur": couleur}, niveau=niveau)


def _trait(largeur, niveau=None):
    return CoucheSymbole("trait_uni", {"couleur": [0, 0, 0, 255], "largeur": largeur}, niveau=niveau)


def _stable(doc, catalogue, ext):
    """Écrit puis relit deux fois : le modèle relu doit ensuite rester identique."""
    relu = api.lire(api.ecrire(doc, ext, catalogue), "x" + ext, catalogue)
    relu2 = api.lire(api.ecrire(relu, ext, catalogue), "x" + ext, catalogue)
    assert comparer_documents(relu, relu2) == []
    return relu


def _niveaux_de(doc):
    return [[cs.niveau for cs in s.couches] for s in doc.couches[0].rendu.symboles()]


def _document_niveaux(niveaux=True):
    classes = [
        Classe(Symbole("surface", [_aplat([255, 0, 0, 255], 0), _trait(2.0, 2)]), "A", [["a"]]),
        Classe(Symbole("surface", [_aplat([0, 0, 255, 255], 1), _trait(1.0, 2)]), "B", [["b"]]),
    ]
    rendu = Rendu("categories", champs=["type"], classes=classes, niveaux=niveaux)
    if not niveaux:
        for k in classes:
            for cs in k.symbole.couches:
                cs.niveau = None
    return Document([Couche("zones", "surface", rendu=rendu)])


# --- niveaux de symboles ------------------------------------------------------------------------
def test_niveaux_vers_arcgis(catalogue):
    lyrx = json.loads(api.ecrire(_document_niveaux(), ".lyrx", catalogue))
    couche = lyrx["layerDefinitions"][0]
    dessin = couche["symbolLayerDrawing"]
    assert dessin["useSymbolLayerDrawing"] is True
    # ArcGIS : le niveau dessiné au-dessus en premier ; dans un niveau, la dernière classe au-dessus (comme QGIS)
    assert [i["symbolLayerName"] for i in dessin["symbolLayers"]] == [
        "Level_2_classe_2", "Level_2_classe_1", "Level_1_classe_2", "Level_0_classe_1"]
    classe_a = couche["renderer"]["groups"][0]["classes"][0]["symbol"]["symbol"]["symbolLayers"]
    assert [(sl["type"], sl["name"]) for sl in classe_a] == [("CIMSolidStroke", "Level_2_classe_1"),
                                                             ("CIMSolidFill", "Level_0_classe_1")]


def test_niveaux_vers_qgis(catalogue):
    xml = ET.fromstring(api.ecrire(_document_niveaux(), ".qlr", catalogue))
    r = xml.find(".//renderer-v2")
    assert r.get("symbollevels") == "1"
    passes = [[c.get("pass") for c in s.findall("layer")] for s in r.findall("symbols/symbol")]
    assert passes == [["0", "2"], ["1", "2"]]


def test_niveaux_aller_retour(catalogue):
    doc = _document_niveaux()
    for ext in (".lyrx", ".qlr"):
        relu = _stable(doc, catalogue, ext)
        assert relu.couches[0].rendu.niveaux is True
        assert _niveaux_de(relu) == [[0, 2], [1, 2]]


def test_sans_niveaux_rien_n_est_ecrit(catalogue):
    doc = _document_niveaux(niveaux=False)
    lyrx = api.ecrire(doc, ".lyrx", catalogue)
    assert b"symbolLayerDrawing" not in lyrx and b"Level_" not in lyrx
    xml = ET.fromstring(api.ecrire(doc, ".qlr", catalogue))
    assert xml.find(".//renderer-v2").get("symbollevels") == "0"
    assert {c.get("pass") for c in xml.iter("layer")} == {"0"}
    for ext in (".lyrx", ".qlr"):
        relu = _stable(doc, catalogue, ext)
        assert relu.couches[0].rendu.niveaux is False
        assert _niveaux_de(relu) == [[None, None], [None, None]]


def test_niveaux_lus_depuis_arcgis(catalogue):
    """Liste ArcGIS Level_4, Level_3, Level_0 (comme dans des fichiers réels) : seul l'ordre compte (0, 1)."""
    symbole = {"type": "CIMSymbolReference", "symbol": {"type": "CIMPolygonSymbol", "symbolLayers": [
        {"type": "CIMSolidStroke", "enable": True, "name": "Level_4", "width": 1, "color": {"type": "CIMRGBColor", "values": [0, 0, 0, 100]}},
        {"type": "CIMSolidFill", "enable": True, "name": "Level_0", "color": {"type": "CIMRGBColor", "values": [255, 0, 0, 100]}}]}}
    couche = {"type": "CIMFeatureLayer", "name": "zones", "renderer": {"type": "CIMSimpleRenderer", "symbol": symbole},
              "symbolLayerDrawing": {"type": "CIMSymbolLayerDrawing", "useSymbolLayerDrawing": True, "symbolLayers": [
                  {"type": "CIMSymbolLayerIdentifier", "symbolLayerName": n} for n in ("Level_4", "Level_3", "Level_0")]}}
    r = Rapport()
    doc = api.lire(json.dumps({"type": "CIMLayerDocument", "layerDefinitions": [couche]}).encode(), "x.lyrx", catalogue, r)
    rendu = doc.couches[0].rendu
    assert rendu.niveaux is True
    assert [cs.niveau for cs in rendu.classes[0].symbole.couches] == [0, 1]  # aplat dessous, contour dessus
    assert not any("niveaux" in e.message for e in r.entrees)


def test_marqueurs_de_niveaux_differents_restent_separes(catalogue):
    """QGIS enveloppe les marqueurs d'une ligne : deux niveaux différents → deux enveloppes."""
    p = Placement("sommets")
    m1 = CoucheSymbole("marqueur_simple", {"forme": "circle", "taille": 4.0, "couleur": [255, 0, 0, 255]}, placement=p, niveau=0)
    m2 = CoucheSymbole("marqueur_simple", {"forme": "square", "taille": 2.0, "couleur": [0, 0, 255, 255]}, placement=p, niveau=1)
    rendu = Rendu("unique", classes=[Classe(Symbole("ligne", [_trait(1.0, 0), m1, m2]))], niveaux=True)
    doc = Document([Couche("routes", "ligne", rendu=rendu)])
    xml = ET.fromstring(api.ecrire(doc, ".qlr", catalogue))
    haut = xml.find(".//renderer-v2/symbols/symbol").findall("layer")
    assert [(c.get("class"), c.get("pass")) for c in haut] == [("SimpleLine", "0"), ("MarkerLine", "0"), ("MarkerLine", "1")]
    relu = _stable(doc, catalogue, ".qlr")
    assert _niveaux_de(relu) == [[0, 0, 1]]


# --- rendu « Aucun symbole » ------------------------------------------------------------------
def test_aucun_symbole_qgis_vers_arcgis_et_retour(catalogue):
    qml = b"""<qgis version="3.34"><renderer-v2 type="nullSymbol" symbollevels="0" forceraster="0" enableorderby="0"/>
    <labeling type="simple"><settings><text-style fieldName="nom" fontFamily="Arial" fontSize="10"/></settings></labeling></qgis>"""
    r = Rapport()
    doc = api.lire(qml, "x.qml", catalogue, r)
    assert doc.couches[0].rendu.type == "aucun"
    assert not any(e.niveau == "perte" and "Aucun symbole" in e.message for e in r.entrees)
    doc.couches[0].geometrie = "surface"
    r = Rapport()
    lyrx = json.loads(api.ecrire(doc, ".lyrx", catalogue, r))
    rendu = lyrx["layerDefinitions"][0]["renderer"]
    assert rendu["type"] == "CIMSimpleRenderer"
    assert rendu["symbol"]["symbol"] == {"type": "CIMPolygonSymbol", "symbolLayers": []}
    assert any("Aucun symbole" in e.message for e in r.entrees)
    relu = _stable(doc, catalogue, ".lyrx")
    assert relu.couches[0].rendu.type == "aucun"
    xml = ET.fromstring(api.ecrire(relu, ".qlr", catalogue))
    assert xml.find(".//renderer-v2").get("type") == "nullSymbol"
    assert xml.find(".//renderer-v2/symbols") is None


def test_symbole_unique_invisible_devient_aucun_symbole(catalogue):
    """Un symbole unique qui ne dessine rien (aucune couche) : même dessin que « Aucun symbole »."""
    doc = Document([Couche("vide", "ligne", rendu=Rendu("unique", classes=[Classe(Symbole("ligne", []))]))])
    for ext in (".lyrx", ".qlr"):
        relu = _stable(doc, catalogue, ext)
        assert relu.couches[0].rendu.type == "aucun"


# --- opacité d'un symbole ------------------------------------------------------------------------
def test_opacite_du_symbole_reportee_sur_les_couleurs(catalogue):
    symbole = Symbole("surface", [_aplat([255, 0, 0, 255]), _trait(1.0)], opacite=0.5)
    doc = Document([Couche("zones", "surface", rendu=Rendu("unique", classes=[Classe(symbole)]))])
    r = Rapport()
    lyrx = json.loads(api.ecrire(doc, ".lyrx", catalogue, r))
    couches = lyrx["layerDefinitions"][0]["renderer"]["symbol"]["symbol"]["symbolLayers"]
    assert {c["type"]: c["color"]["values"][3] for c in couches} == {"CIMSolidStroke": 50, "CIMSolidFill": 50}
    assert any("reportée" in e.message and e.niveau == "info" for e in r.entrees)


# --- cadres d'étiquettes ------------------------------------------------------------------------
_QML_CADRE = b"""<qgis version="3.34" labelsEnabled="1">
<renderer-v2 type="singleSymbol" symbollevels="0"><symbols><symbol type="marker" name="0" alpha="1">
<layer class="SimpleMarker" enabled="1" pass="0"><Option type="Map"><Option type="QString" name="name" value="circle"/>
<Option type="QString" name="size" value="2"/><Option type="QString" name="size_unit" value="MM"/>
<Option type="QString" name="color" value="255,0,0,255"/></Option></layer></symbol></symbols></renderer-v2>
<labeling type="simple"><settings>
<text-style fieldName="nom" fontFamily="Arial" fontSize="10" fontSizeUnit="Point" textColor="0,0,0,255">
<background shapeDraw="1" shapeType="0" shapeSizeType="0" shapeSizeX="1.5" shapeSizeY="0.5" shapeSizeUnit="Point"
 shapeRadiiX="2" shapeRadiiY="2" shapeRadiiUnit="Point" shapeFillColor="255,255,200,255"
 shapeStrokeColor="80,80,80,255" shapeStrokeWidth="0.5" shapeStrokeWidthUnit="Point"/>
</text-style><placement placement="6"/><rendering drawLabels="1"/></settings></labeling></qgis>"""


def test_cadre_d_etiquette_qgis_vers_arcgis(catalogue):
    doc = api.lire(_QML_CADRE, "x.qml", catalogue)
    props = doc.couches[0].etiquettes[0].props
    assert props["cadre_forme"] == "rectangle_arrondi"
    assert props["cadre_couleur"] == [255, 255, 200, 255]
    assert props["cadre_marge_x"] == 1.5 and props["cadre_marge_y"] == 0.5
    lyrx = json.loads(api.ecrire(doc, ".lyrx", catalogue))
    appel = lyrx["layerDefinitions"][0]["labelClasses"][0]["textSymbol"]["symbol"]["callout"]
    assert appel["type"] == "CIMBalloonCallout" and appel["balloonStyle"] == "RoundedRectangle"
    assert appel["margin"] == {"type": "CIMTextMargin", "left": 1.5, "right": 1.5, "top": 0.5, "bottom": 0.5}
    couches = {c["type"]: c for c in appel["backgroundSymbol"]["symbolLayers"]}
    assert couches["CIMSolidFill"]["enable"] and couches["CIMSolidFill"]["color"]["values"] == [255, 255, 200, 100]
    assert couches["CIMSolidStroke"]["enable"] and couches["CIMSolidStroke"]["width"] == 0.5
    for ext in (".lyrx", ".qlr"):
        relu = _stable(doc, catalogue, ext)
        cadre = {k: v for k, v in relu.couches[0].etiquettes[0].props.items() if k.startswith("cadre_")}
        attendu = {k: v for k, v in props.items() if k.startswith("cadre_")}
        assert cadre.keys() == attendu.keys()
        for k, v in attendu.items():
            assert cadre[k] == (pytest.approx(v, abs=1e-3) if isinstance(v, float) else v), k


def test_fond_d_etiquette_arcgis_lu_comme_rectangle(catalogue):
    lc = {"type": "CIMLabelClass", "name": "c", "expression": "$feature.nom", "expressionEngine": "Arcade",
          "textSymbol": {"type": "CIMSymbolReference", "symbol": {"type": "CIMTextSymbol", "height": 10, "fontFamilyName": "Arial",
                         "callout": {"type": "CIMBackgroundCallout", "margin": {"type": "CIMTextMargin", "left": 2, "right": 2, "top": 1, "bottom": 1},
                                     "backgroundSymbol": {"type": "CIMPolygonSymbol", "symbolLayers": [
                                         {"type": "CIMSolidFill", "enable": True, "color": {"type": "CIMRGBColor", "values": [255, 255, 255, 100]}}]}}}}}
    couche = {"type": "CIMFeatureLayer", "name": "p", "labelClasses": [lc], "labelVisibility": True,
              "renderer": {"type": "CIMSimpleRenderer", "symbol": {"type": "CIMSymbolReference", "symbol": {"type": "CIMPointSymbol", "symbolLayers": [
                  {"type": "CIMVectorMarker", "enable": True, "size": 4}]}}}}
    r = Rapport()
    doc = api.lire(json.dumps({"type": "CIMLayerDocument", "layerDefinitions": [couche]}).encode(), "x.lyrx", catalogue, r)
    props = doc.couches[0].etiquettes[0].props
    assert props["cadre_forme"] == "rectangle" and props["cadre_couleur"] == [255, 255, 255, 255] and props["cadre_marge_x"] == 2
    assert not any("non converti" in e.message and "ppel" in e.message for e in r.entrees)
    xml = ET.fromstring(api.ecrire(doc, ".qlr", catalogue))
    fond = xml.find(".//text-style/background")
    assert fond.get("shapeDraw") == "1" and fond.get("shapeType") == "0" and fond.get("shapeFillColor") == "255,255,255,255"


# --- rotation selon un champ --------------------------------------------------------------------
def _document_rotation(expression, sorte="geographique", angle=0.0):
    marqueur = CoucheSymbole("marqueur_simple", {"couleur": [200, 0, 0, 255], "taille": 6.0, "angle": angle})
    rendu = Rendu("unique", classes=[Classe(Symbole("point", [marqueur]))],
                  rotation_expression=expression, rotation_type=sorte)
    return Document([Couche("points", "point", rendu=rendu)])


def test_rotation_vers_arcgis(catalogue):
    lyrx = json.loads(api.ecrire(_document_rotation('"cap"', "arithmetique"), ".lyrx", catalogue))
    vv = lyrx["layerDefinitions"][0]["renderer"]["visualVariables"]
    assert len(vv) == 1 and vv[0]["type"] == "CIMRotationVisualVariable" and vv[0]["rotationTypeZ"] == "Arithmetic"
    assert vv[0]["visualVariableInfoZ"]["valueExpressionInfo"]["expression"] == "$feature.cap"


@pytest.mark.parametrize("sorte, attendu", [("geographique", '"cap" / 10'), ("arithmetique", '90 - ("cap" / 10)')])
def test_rotation_vers_qgis(catalogue, sorte, attendu):
    xml = ET.fromstring(api.ecrire(_document_rotation('"cap" / 10', sorte), ".qlr", catalogue))
    angle = xml.find(".//symbol/layer/data_defined_properties//Option[@name='angle']")
    options = {o.get("name"): o.get("value") for o in angle.findall("Option")}
    assert options == {"active": "true", "expression": attendu, "type": "3"}


@pytest.mark.parametrize("sorte", ["geographique", "arithmetique"])
@pytest.mark.parametrize("angle", [0.0, 30.0])
def test_rotation_aller_retour(catalogue, sorte, angle):
    for ext in (".lyrx", ".qlr"):
        rendu = _stable(_document_rotation('"cap" / 10', sorte, angle), catalogue, ext).couches[0].rendu
        assert (rendu.rotation_expression, rendu.rotation_type) == ('"cap" / 10', sorte)


def test_rotation_lue_dans_arcgis_ancienne_forme(catalogue):
    """Forme des styles Ordnance Survey : expression « [champ] » et rotation arithmétique."""
    vv = {"type": "CIMRotationVisualVariable", "rotationTypeZ": "Arithmetic",
          "visualVariableInfoX": {"type": "CIMVisualVariableInfo", "randomMax": 360, "visualVariableInfoType": "None"},
          "visualVariableInfoZ": {"type": "CIMVisualVariableInfo", "expression": "[Orientation]/10", "randomMax": 360,
                                  "visualVariableInfoType": "Expression"}}
    couche = {"type": "CIMFeatureLayer", "name": "p", "renderer": {
        "type": "CIMSimpleRenderer", "visualVariables": [vv, {"type": "CIMSizeVisualVariable"}],
        "symbol": {"type": "CIMSymbolReference", "symbol": {"type": "CIMPointSymbol", "symbolLayers": [
            {"type": "CIMVectorMarker", "enable": True, "size": 4}]}}}}
    r = Rapport()
    doc = api.lire(json.dumps({"type": "CIMLayerDocument", "layerDefinitions": [couche]}).encode(), "x.lyrx", catalogue, r)
    rendu = doc.couches[0].rendu
    assert (rendu.rotation_expression, rendu.rotation_type) == ('"Orientation"/10', "arithmetique")
    assert any("Taille selon un champ" in e.message for e in r.entrees)
    assert not any("rotation" in e.message.lower() and e.niveau == "perte" for e in r.entrees)


def test_rotation_lue_dans_qgis_champ_et_ancienne_forme(catalogue):
    """QGIS : angle défini par un champ (type 2) ; QGIS 2 : propriétés angle_dd_*."""
    def qml(couche):
        return f"""<qgis><renderer-v2 type="singleSymbol"><symbols><symbol type="marker" name="0">{couche}</symbol></symbols>
        </renderer-v2></qgis>""".encode()
    nouveau = """<layer class="SimpleMarker" enabled="1"><Option type="Map"><Option name="angle" value="0" type="QString"/></Option>
      <data_defined_properties><Option type="Map"><Option name="properties" type="Map"><Option name="angle" type="Map">
      <Option name="active" type="bool" value="true"/><Option name="field" type="QString" value="cap"/>
      <Option name="type" type="int" value="2"/></Option></Option></Option></data_defined_properties></layer>"""
    ancien = """<layer class="SimpleMarker" enabled="1"><prop k="angle" v="0"/><prop k="angle_dd_active" v="1"/>
      <prop k="angle_dd_expression" v="360 - orientation / 10"/><prop k="angle_dd_useexpr" v="1"/></layer>"""
    rendu = api.lire(qml(nouveau), "x.qml", catalogue).couches[0].rendu
    assert (rendu.rotation_expression, rendu.rotation_type) == ('"cap"', "geographique")
    rendu = api.lire(qml(ancien), "x.qml", catalogue).couches[0].rendu
    assert (rendu.rotation_expression, rendu.rotation_type) == ("360 - orientation / 10", "geographique")


@pytest.mark.parametrize("texte, attendu", [
    ("90 - (a) + (b)", ("90 - (a) + (b)", "geographique")),
    ("90 - a - b", ("90 - a - b", "geographique")),
    ("90-(\"x\" * 2)", ('"x" * 2', "arithmetique")),
])
def test_rotation_depuis_qgis(texte, attendu):
    from lyrx2qlr.modele import rotation_depuis_qgis
    assert rotation_depuis_qgis(texte) == attendu


# --- retrait des marqueurs aux extrémités -------------------------------------------------------
def _ligne_marqueurs_extremites(debut, fin):
    placement = {"type": "CIMMarkerPlacementAtRatioPositions", "angleToLine": True, "beginPosition": debut,
                 "endPosition": fin, "flipFirst": True, "positionArray": [0, 1]}
    couche = {"type": "CIMFeatureLayer", "name": "l", "renderer": {"type": "CIMSimpleRenderer", "symbol": {
        "type": "CIMSymbolReference", "symbol": {"type": "CIMLineSymbol", "symbolLayers": [
            {"type": "CIMVectorMarker", "enable": True, "size": 4, "markerPlacement": placement},
            {"type": "CIMSolidStroke", "enable": True, "width": 1, "color": {"type": "CIMRGBColor", "values": [0, 0, 0, 100]}}]}}}}
    return json.dumps({"type": "CIMLayerDocument", "layerDefinitions": [couche]}).encode()


def test_retrait_des_marqueurs_aux_extremites(catalogue):
    r = Rapport()
    doc = api.lire(_ligne_marqueurs_extremites(2, 2), "x.lyrx", catalogue, r)
    assert not [e.message for e in r.entrees if "Position »" in e.message]
    xml = ET.fromstring(api.ecrire(doc, ".qlr", catalogue))
    marqueurs = next(c for c in xml.iter("layer") if c.get("class") == "MarkerLine")
    options = {o.get("name"): o.get("value") for o in marqueurs.findall("Option/Option")}
    assert float(options["offset_along_line"]) == pytest.approx(2 * 25.4 / 72, abs=1e-3) or \
        (float(options["offset_along_line"]) == pytest.approx(2) and options["offset_along_line_unit"] == "Point")
    for ext in (".lyrx", ".qlr"):
        relu = _stable(doc, catalogue, ext)
        placement = relu.couches[0].rendu.symboles()[0].couches[-1].placement
        assert placement.props["retrait"] == pytest.approx(2, abs=1e-3)
    lyrx = json.loads(api.ecrire(doc, ".lyrx", catalogue))
    assert "offsetAlongLine\": 2" in json.dumps(lyrx).replace(".0", "")


def test_retrait_different_au_debut_et_a_la_fin_averti(catalogue):
    r = Rapport()
    api.lire(_ligne_marqueurs_extremites(2, 5), "x.lyrx", catalogue, r)
    assert any("endPosition" in e.message and e.niveau == "avertissement" for e in r.entrees)


def test_symbole_vide_reenregistre_par_arcgis_reste_aucun_symbole(catalogue):
    """ArcGIS Pro n'écrit pas la liste « symbolLayers » quand elle est vide (relecture du lot 2)."""
    couche = {"type": "CIMFeatureLayer", "name": "rien", "renderer": {"type": "CIMSimpleRenderer", "patch": "Default",
              "symbol": {"type": "CIMSymbolReference", "symbol": {"type": "CIMPolygonSymbol", "angleAlignment": "Map"}}}}
    doc = api.lire(json.dumps({"type": "CIMLayerDocument", "layerDefinitions": [couche]}).encode(), "x.lyrx", catalogue)
    assert doc.couches[0].rendu.type == "aucun" and doc.couches[0].geometrie == "surface"


# --- formes de marqueur QGIS (flèche, demi-cercle…) ---------------------------------------------
@pytest.mark.parametrize("forme", ["arrow", "filled_arrowhead", "arrowhead", "semi_circle", "quarter_circle",
                                   "half_square", "square", "triangle", "star"])
def test_formes_qgis_aller_retour_par_arcgis(catalogue, forme):
    doc = _document_rotation(None)
    doc.couches[0].rendu.classes[0].symbole.couches[0].props["forme"] = forme
    relu = api.lire(api.ecrire(doc, ".lyrx", catalogue), "x.lyrx", catalogue)
    assert relu.couches[0].rendu.classes[0].symbole.couches[0].props["forme"] == forme


@pytest.mark.parametrize("ancien, actuel", [("rectangle", "square"), ("regular_star", "star")])
def test_anciens_noms_de_formes_qgis(catalogue, ancien, actuel):
    doc = _document_rotation(None)
    doc.couches[0].rendu.classes[0].symbole.couches[0].props["forme"] = ancien
    relu = api.lire(api.ecrire(doc, ".qlr", catalogue), "x.qlr", catalogue)
    assert relu.couches[0].rendu.classes[0].symbole.couches[0].props["forme"] == actuel


# --- allers-retours du corpus élargi (v1.11.1) --------------------------------------------------
def _traducteur(catalogue):
    from lyrx2qlr.expressions import Traducteur
    return Traducteur(catalogue, Rapport())


@pytest.mark.parametrize("expression", [
    "'Ajout aujourd\\'hui' || \"nom\"",
    '"ID_TRM_(N)" || \' m\'',
    '"coalesce(""a"", ""b"")"',
    "concat(\"a\", ' (', \"b\", ')')",
])
def test_expressions_qgis_stables_par_arcade(catalogue, expression):
    t = _traducteur(catalogue)
    arcade, _ = t.depuis_qgis(expression, "Arcade", "x")
    retour = t.vers_qgis(arcade, "Arcade", "x")
    assert re.sub(r"\s+", "", retour) == re.sub(r"\s+", "", expression)


def test_champ_arcade_entre_crochets_redevient_un_champ(catalogue):
    assert _traducteur(catalogue).vers_qgis('$feature["Nom (FR)"] + "!"', "Arcade", "x") == "\"Nom (FR)\" || '!'"


def test_guillemet_echappe_vers_sql_est_double(catalogue):
    sql, _ = _traducteur(catalogue).depuis_qgis("\"nom\" = 'l\\'eau'", "SQL", "x")
    assert sql == "nom = 'l''eau'"


def _qml_categories(valeurs, attr="type"):
    cats = "".join(f'<category symbol="{i}" value="{v}" label="{v}" render="true" type="string"/>'
                   for i, v in enumerate(valeurs))
    syms = "".join(f'<symbol type="marker" name="{i}" alpha="1"><layer class="SimpleMarker">'
                   f'<Option type="Map"><Option name="name" value="circle" type="QString"/></Option></layer></symbol>'
                   for i in range(len(valeurs)))
    return (f'<qgis><renderer-v2 type="categorizedSymbol" attr="{attr}"><categories>{cats}</categories>'
            f'<symbols>{syms}</symbols></renderer-v2></qgis>').encode()


def test_texte_vide_reste_texte_vide_par_arcgis(catalogue):
    sym = Symbole("point", [CoucheSymbole("marqueur_simple", {"forme": "circle"})])
    classes = [Classe(sym, "A", [["A"]]), Classe(sym, "vide", [[""]])]
    doc = Document([Couche("c", "point", rendu=Rendu("categories", champs=["t"], classes=classes))])
    relu = api.lire(api.ecrire(doc, ".lyrx", catalogue), "x.lyrx", catalogue)
    assert [k.valeurs for k in relu.couches[0].rendu.classes] == [[["A"]], [[""]]]


def test_valeur_numerique_lue_en_texte(catalogue):
    lyrx = json.loads(api.ecrire(api.lire(_qml_categories(["1", "2"]), "x.qml", catalogue), ".lyrx", catalogue))
    for g in lyrx["layerDefinitions"][0]["renderer"]["groups"]:
        for k in g["classes"]:
            for v in k["values"]:
                v["fieldValues"] = [int(x) for x in v["fieldValues"]]
    relu = api.lire(json.dumps(lyrx).encode(), "x.lyrx", catalogue)
    assert [k.valeurs for k in relu.couches[0].rendu.classes] == [[["1"]], [["2"]]]


def test_separateur_dans_la_derniere_valeur(catalogue):
    classes = [Classe(Symbole("point", [CoucheSymbole("marqueur_simple", {"forme": "circle"})]), "R",
                      [["1110", "RESIDENTIAL, HIGH DENSITY"]])]
    doc = Document([Couche("c", "point", rendu=Rendu("categories", champs=["code", "nom"], classes=classes))])
    relu = _stable(doc, catalogue, ".qlr")
    assert relu.couches[0].rendu.classes[0].valeurs == [["1110", "RESIDENTIAL, HIGH DENSITY"]]


def test_classe_ouverte_inf_par_arcgis(catalogue):
    sym = Symbole("point", [CoucheSymbole("marqueur_simple", {"forme": "circle"})])
    classes = [Classe(sym, "bas", min=0.0, max=5.0), Classe(sym, "haut", min=5.0, max=float("inf"))]
    doc = Document([Couche("c", "point", rendu=Rendu("classes", champs=["v"], classes=classes))])
    texte = api.ecrire(doc, ".lyrx", catalogue)
    assert b"Infinity" not in texte
    relu = api.lire(texte, "x.lyrx", catalogue)
    assert [k.max for k in relu.couches[0].rendu.classes] == [5.0, float("inf")]
    assert b'upper="inf"' in api.ecrire(relu, ".qlr", catalogue)


def test_requete_sql_simple_devient_la_table(catalogue):
    qlr = ('<qlr><maplayers><maplayer type="vector" geometry="Point"><id>c1</id><layername>obs</layername>'
           '<provider>postgres</provider><datasource>dbname=\'base\' host=serveur.exemple port=5432 key=\'id\' '
           'table="( SELECT * FROM sig.observations )" (geom) sql=</datasource></maplayer></maplayers></qlr>')
    rapport = Rapport()
    doc = api.lire(qlr.encode(), "x.qlr", catalogue, rapport)
    s = doc.couches[0].source
    assert not s.a_reconnecter and s.jeu == "sig.observations" and s.requete is None

def test_authentification_base_sans_utilisateur_gardee(catalogue):
    from lyrx2qlr.modele import Source
    src = Source(type="postgresql", jeu="public.routes",
                 connexion={"hote": "serveur.exemple", "base": "geo", "schema": "public", "table": "routes",
                            "authentification": "base"})
    sym = Symbole("ligne", [CoucheSymbole("trait_uni", {"couleur": [0, 0, 0, 255], "largeur": 1.0})])
    doc = Document([Couche("routes", "ligne", source=src, rendu=Rendu("unique", classes=[Classe(sym)]))])
    relu = api.lire(api.ecrire(doc, ".qlr", catalogue), "x.qlr", catalogue)
    assert relu.couches[0].source.connexion["authentification"] == "base"


def test_port_sans_serveur_garde(catalogue):
    """QGIS : « port=5432 » sans « host » (serveur local) ; le port survit à l'aller-retour par ArcGIS."""
    qlr = ('<qlr><maplayers><maplayer type="vector" geometry="Line"><id>c1</id><layername>v</layername>'
           '<provider>postgres</provider><datasource>dbname=\'geo\' port=5432 key=\'id\' '
           'table="sig"."vecteurs" (geom) sql=</datasource></maplayer></maplayers></qlr>')
    doc = api.lire(qlr.encode(), "x.qlr", catalogue)
    assert doc.couches[0].source.connexion.get("port") == "5432"
    relu = api.lire(api.ecrire(doc, ".lyrx", catalogue), "x.lyrx", catalogue)
    assert relu.couches[0].source.connexion.get("port") == "5432"
    assert not relu.couches[0].source.connexion.get("hote")


def test_etiquettes_activees_sans_regle(catalogue):
    qml = (b'<qgis labelsEnabled="1"><renderer-v2 type="singleSymbol"><symbols><symbol type="marker" name="0">'
           b'<layer class="SimpleMarker"/></symbol></symbols></renderer-v2>'
           b'<labeling type="rule-based"><rules key="{x}"/></labeling></qgis>')
    assert api.lire(qml, "x.qml", catalogue).couches[0].etiquettes_actives is False


@pytest.mark.parametrize("qgis, arcade", [
    ('"a" = 1 AND ("b" <> \'x\' OR "c" IS NOT NULL)', '($feature.a == 1 || $feature.a == "1") && (($feature.b != null && $feature.b != "x") || $feature.c != null)'),
    ('"code" NOT IN (\'A\', \'B\')', '($feature.code != null && !Includes(["A", "B"], $feature.code))'),
    ('substr("artcode", 1, 3) = \'510\'', 'Mid($feature.artcode, 0, 3) == "510"'),
    ('lower("nom") LIKE \'abc%\'', 'Find("abc", Lower($feature.nom)) == 0'),
    ('"nom" LIKE \'%rue\'', 'Right($feature.nom, 3) == "rue"'),
    ('NOT "x" = \'l\'\'eau\'', '!($feature.x == null || $feature.x == "l\'eau")'),
    ('CASE WHEN "n" > 10 THEN \'grand\' ELSE \'petit\' END', 'When($feature.n > 10, "grand", "petit")'),
    # QGIS convertit champ et valeur avant de comparer, Arcade jamais : comparer au nombre ET au texte
    ('"code" = \'706020500\'', '($feature.code == "706020500" || $feature.code == 706020500)'),
    ('"code" = \'007\'', '($feature.code == "007" || $feature.code == 7)'),
    ('"code" <> -7.50', '($feature.code != null && ($feature.code != -7.50 && $feature.code != "-7.5"))'),
    ('NOT "code" = \'7\'', '!($feature.code == null || ($feature.code == "7" || $feature.code == 7))'),
    ('"code" IN (\'7\', \'x\', 8)', 'Includes(["7", 7, "x", 8, "8"], $feature.code)'),
    ('"code" NOT IN (\'7\')', '($feature.code != null && !Includes(["7", 7], $feature.code))'),
    ('"code" = \'7\' OR "code" = 7', '($feature.code == "7" || $feature.code == 7) || ($feature.code == 7 || $feature.code == "7")'),
    ('"code" > \'10\'', '($feature.code != null && $feature.code > "10")'),  # < et > convertissent dans les deux langages
    ('substr("code", 1, 1) = \'7\'', 'Mid($feature.code, 0, 1) == "7"'),
    ('"nom de champ" || \' \' || "b"', 'Concatenate([$feature["nom de champ"], " ", $feature.b])'),
])
def test_conditions_qgis_arcade_aller_retour(catalogue, qgis, arcade):
    from lyrx2qlr import syntaxe
    from lyrx2qlr.expressions import Traducteur
    t = Traducteur(catalogue, Rapport())
    assert t.arcade_depuis_qgis(qgis) == arcade
    assert syntaxe.ecrire_qgis(t.arcade.lire(arcade)) == qgis


def test_condition_non_comprise_garde_l_ancienne_traduction(catalogue):
    from lyrx2qlr.expressions import Traducteur
    rapport = Rapport()
    texte, _ = Traducteur(catalogue, rapport).depuis_qgis("$area > 10 AND \"a\" = 1", "Arcade", "x")
    assert texte  # traduction par les règles de texte, comme avant


def test_propriete_definie_par_les_donnees_signalee(catalogue):
    """Un décalage « "largeur" / 2 » défini par les données n'est pas converti : le rapport le dit."""
    qml = (b'<qgis><renderer-v2 type="singleSymbol"><symbols><symbol type="line" name="0">'
           b'<layer class="SimpleLine"><Option type="Map"><Option name="line_width" value="0.5" type="QString"/></Option>'
           b'<data_defined_properties><Option type="Map"><Option name="name" value="" type="QString"/>'
           b'<Option name="properties" type="Map"><Option name="offset" type="Map">'
           b'<Option name="active" value="true" type="bool"/><Option name="expression" value="&quot;largeur&quot; / 2" type="QString"/>'
           b'<Option name="type" value="3" type="int"/></Option></Option></Option></data_defined_properties>'
           b'</layer></symbol></symbols></renderer-v2></qgis>')
    r = api.convertir(qml, "x.qml", catalogue)
    assert any(e.niveau == "perte" and "« offset »" in e.message and '"largeur" / 2' in e.message for e in r.rapport.entrees)


# -- propriétés calculées pour chaque entité (v1.13.0) ----------------------------------------------
def _dd(nom, corps):
    return (f'<data_defined_properties><Option type="Map"><Option name="name" value="" type="QString"/>'
            f'<Option name="properties" type="Map"><Option name="{nom}" type="Map">'
            f'<Option name="active" value="true" type="bool"/>{corps}</Option></Option>'
            f'<Option name="type" value="collection" type="QString"/></Option></data_defined_properties>')


_TAILLE = ('<Option name="field" value="POP" type="QString"/><Option name="transformer" type="Map"><Option name="d" type="Map">'
           '<Option name="exponent" value="0.57" type="double"/><Option name="maxSize" value="30" type="double"/>'
           '<Option name="maxValue" value="1000" type="double"/><Option name="minSize" value="1" type="double"/>'
           '<Option name="minValue" value="0" type="double"/><Option name="nullSize" value="0" type="double"/>'
           '<Option name="scaleType" value="2" type="int"/></Option><Option name="t" value="1" type="int"/></Option>'
           '<Option name="type" value="2" type="int"/>')
_RAMPE = ('<Option name="field" value="CENTRE" type="QString"/><Option name="transformer" type="Map"><Option name="d" type="Map">'
          '<Option name="colorramp" type="Map"><Option name="name" value="[source]" type="QString"/><Option name="properties" type="Map">'
          '<Option name="color1" value="242,242,242,255" type="QString"/><Option name="color2" value="82,82,82,255" type="QString"/>'
          '<Option name="discrete" value="0" type="QString"/><Option name="rampType" value="gradient" type="QString"/>'
          '<Option name="stops" value="0.5;255,0,0,255" type="QString"/></Option>'
          '<Option name="type" value="gradient" type="QString"/></Option>'
          '<Option name="maxValue" value="1" type="double"/><Option name="minValue" value="-1" type="double"/>'
          '<Option name="nullColor" value="" type="QString"/></Option><Option name="t" value="2" type="int"/></Option>'
          '<Option name="type" value="2" type="int"/>')


def _qml_dynamique():
    return ('<qgis><renderer-v2 type="singleSymbol"><symbols><symbol type="fill" name="0">'
            '<layer class="CentroidFill"><Option type="Map"/><symbol type="marker" name="@0@0">'
            '<layer class="SimpleMarker"><Option type="Map"><Option name="size" value="2" type="QString"/>'
            '<Option name="size_unit" value="MM" type="QString"/><Option name="color" value="0,200,100,255" type="QString"/>'
            '<Option name="outline_width" value="0" type="QString"/></Option>' + _dd("size", _TAILLE) + '</layer></symbol></layer>'
            '<layer class="SimpleFill"><Option type="Map"><Option name="style" value="no" type="QString"/>'
            '<Option name="outline_color" value="213,213,213,255" type="QString"/><Option name="outline_width" value="0.26" type="QString"/>'
            '</Option>' + _dd("outlineColor", _RAMPE) + '</layer>'
            '</symbol></symbols></renderer-v2></qgis>').encode()


def test_taille_et_rampe_qgis_deviennent_des_expressions_arcade(catalogue):
    """Cercles proportionnels (assistant de taille) et contour selon une rampe de couleurs : expressions Arcade
    sur les propriétés du symbole, puis retour exact vers QGIS."""
    r = api.convertir(_qml_dynamique(), "x.qml", catalogue)
    assert r.reussi and not [e for e in r.rapport.entrees if e.niveau == "perte"]
    j = json.loads(r.donnees)
    ref = j["layerDefinitions"][0]["renderer"]["symbol"]
    remplacements = {o["propertyName"]: o for o in ref["primitiveOverrides"]}
    taille, couleur = remplacements["Size"], remplacements["Color"]
    assert "$feature.POP" in taille["valueExpressionInfo"]["expression"]
    assert "Pow(" in taille["valueExpressionInfo"]["expression"] and "0.57" in taille["valueExpressionInfo"]["expression"]
    assert "rgba(" in couleur["valueExpressionInfo"]["expression"]
    couches = ref["symbol"]["symbolLayers"]
    noms = {c.get("primitiveName") for c in couches}
    assert {taille["primitiveName"], couleur["primitiveName"]} <= noms
    # Épaisseur 0 de QGIS (un pixel) : un trait fin, pas d'absence de trait.
    marqueur = next(c for c in couches if c["type"] == "CIMVectorMarker")
    trait = marqueur["markerGraphics"][0]["symbol"]["symbolLayers"][0]
    assert trait["type"] == "CIMSolidStroke" and trait["width"] > 0
    # Retour vers QGIS : l'assistant de QGIS est retrouvé tel quel.
    doc = api.lire(r.donnees, "x.lyrx", catalogue)
    couches_neutres = doc.couches[0].rendu.symbole_defaut.couches if doc.couches[0].rendu.symbole_defaut else \
        doc.couches[0].rendu.classes[0].symbole.couches
    dyn = {nom: d for c in couches_neutres for nom, d in c.dynamiques.items()}
    assert dyn["taille"].expression == '"POP"'
    assert dyn["taille"].transformation["methode"] == "flannery"
    assert dyn["couleur"].transformation["arrets"][1] == [0.5, [255, 0, 0, 255]]
    qlr = api.convertir(r.donnees, "x.lyrx", catalogue)
    texte = qlr.donnees.decode()
    assert 'name="scaleType" value="2"' in texte and 'name="field" value="POP"' in texte
    assert 'name="stops" value="0.5;255,0,0,255"' in texte and 'name="minValue" value="-1"' in texte


def test_propriete_dynamique_aller_retour_stable(catalogue):
    doc = api.lire(_qml_dynamique(), "x.qml", catalogue)
    _stable(doc, catalogue, ".lyrx")
    _stable(doc, catalogue, ".qlr")


def test_longueur_selon_une_expression(catalogue):
    """Épaisseur d'un trait donnée par une expression en millimètres : convertie en points dans ArcGIS, puis rendue."""
    qml = ('<qgis><renderer-v2 type="singleSymbol"><symbols><symbol type="line" name="0">'
           '<layer class="SimpleLine"><Option type="Map"><Option name="line_width" value="0.5" type="QString"/>'
           '<Option name="line_width_unit" value="MM" type="QString"/></Option>'
           + _dd("outlineWidth", '<Option name="expression" value="&quot;largeur&quot; / 2" type="QString"/>'
                                 '<Option name="type" value="3" type="int"/>') +
           '</layer></symbol></symbols></renderer-v2></qgis>').encode()
    r = api.convertir(qml, "x.qml", catalogue)
    o = json.loads(r.donnees)["layerDefinitions"][0]["renderer"]["symbol"]["primitiveOverrides"][0]
    assert o["propertyName"] == "Width"
    assert "($feature.largeur / 2) * 2.834646" in o["valueExpressionInfo"]["expression"]
    retour = api.convertir(r.donnees, "x.lyrx", catalogue).donnees.decode()
    assert 'name="outlineWidth"' in retour and 'value="&quot;largeur&quot; / 2"' in retour


def test_expression_arcade_quelconque_signalee(catalogue):
    """Une couleur calculée par une expression Arcade écrite à la main n'est pas convertie : le rapport le dit."""
    lyrx = {"type": "CIMLayerDocument", "layerDefinitions": [{"type": "CIMFeatureLayer", "name": "A",
            "renderer": {"type": "CIMSimpleRenderer", "symbol": {"type": "CIMSymbolReference",
                "symbol": {"type": "CIMPolygonSymbol", "symbolLayers": [
                    {"type": "CIMSolidFill", "enable": True, "primitiveName": "p1",
                     "color": {"type": "CIMRGBColor", "values": [255, 0, 0, 100]}}]},
                "primitiveOverrides": [{"type": "CIMPrimitiveOverride", "primitiveName": "p1", "propertyName": "Color",
                                        "valueExpressionInfo": {"type": "CIMExpressionInfo", "expression": "return $feature.COULEUR;"}}]}}}]}
    r = api.convertir(json.dumps(lyrx).encode(), "x.lyrx", catalogue)
    assert r.reussi
    assert any(e.niveau == "perte" and "« Color »" in e.message for e in r.rapport.entrees)


def test_borne_superieure_nulle_absente(catalogue):
    """ArcGIS n'écrit pas les nombres nuls : une classe « -0,3 à 0 » n'a pas d'upperBound ; elle vaut 0."""
    lyrx = {"type": "CIMLayerDocument", "layerDefinitions": [{"type": "CIMFeatureLayer", "name": "A",
            "renderer": {"type": "CIMClassBreaksRenderer", "field": "X", "minimumBreak": -0.3, "breaks": [
                {"type": "CIMClassBreak", "label": "-0.3 - 0", "symbol": None},
                {"type": "CIMClassBreak", "label": "0 - 1", "upperBound": 1, "symbol": None}]}}]}
    doc = api.lire(json.dumps(lyrx).encode(), "x.lyrx", catalogue)
    classes = doc.couches[0].rendu.classes
    assert [(c.min, c.max) for c in classes] == [(-0.3, 0.0), (0.0, 1.0)]


def test_epaisseur_nulle_d_arcgis_reste_invisible_dans_qgis(catalogue):
    """ArcGIS : épaisseur 0 = pas de trait. QGIS dessinerait 0 sur un pixel : il reçoit 0,0001 mm, puis le retour redonne 0."""
    doc = Document(couches=[Couche(nom="A", geometrie="ligne", rendu=Rendu(type="unique", symbole_defaut=Symbole(
        genre="ligne", couches=[_trait(0)])))])
    texte = api.ecrire(doc, ".qlr", catalogue).decode()
    assert 'name="line_width" value="0.0001"' in texte
    relu = _stable(doc, catalogue, ".qlr")
    rendu = relu.couches[0].rendu
    symbole = rendu.symbole_defaut or rendu.classes[0].symbole
    assert symbole.couches[0].props["largeur"] == 0


# -- essai à plusieurs échelles (v1.13.1) : ce qui casse en dézoomant ------------------------------

def _cercle_au_centre(chaque_partie=None):
    marqueur = CoucheSymbole("marqueur_simple", {"couleur": [236, 64, 122, 255], "taille": 6.0},
                             placement=Placement("centre_surface", {} if chaque_partie is None else {"chaque_partie": chaque_partie}))
    return Document(couches=[Couche(nom="A", geometrie="surface", rendu=Rendu(type="unique", symbole_defaut=Symbole(
        genre="surface", couches=[marqueur])))])


def test_sans_echelle_de_reference_qgis_arcgis_ne_reduit_pas_les_symboles(catalogue):
    """QGIS sans « échelle de référence » : symboles de taille fixe. ArcGIS doit ignorer celle de la carte
    (scaleSymbols faux), sinon les cercles rétrécissent en dézoomant (cas « Évolution de la population »)."""
    doc = _cercle_au_centre()
    j = json.loads(api.ecrire(doc, ".lyrx", catalogue))
    assert j["layerDefinitions"][0]["scaleSymbols"] is False


def test_echelle_de_reference_qgis(catalogue):
    doc = _cercle_au_centre()
    doc.couches[0].echelle_symboles = 25000
    rapport = Rapport(fichier="x")
    j = json.loads(api.ecrire(doc, ".lyrx", catalogue, rapport))
    assert j["layerDefinitions"][0]["scaleSymbols"] is True
    assert any("1:25 000" in m.message for m in rapport.entrees)
    texte = api.ecrire(doc, ".qlr", catalogue).decode()
    assert 'symbologyReferenceScale="25000"' in texte and 'referencescale="25000"' in texte
    assert _stable(doc, catalogue, ".qlr").couches[0].echelle_symboles == 25000


@pytest.mark.parametrize("chaque_partie", [True, False])
def test_un_point_sur_chaque_partie(catalogue, chaque_partie):
    doc = _cercle_au_centre(chaque_partie)
    texte = api.ecrire(doc, ".qlr", catalogue).decode()
    assert f'name="point_on_all_parts" value="{int(chaque_partie)}"' in texte
    j = api.ecrire(doc, ".lyrx", catalogue).decode()
    assert ('"placePerPart": true' in j) == chaque_partie
    for ext in (".qlr", ".lyrx"):
        rendu = _stable(doc, catalogue, ext).couches[0].rendu
        symbole = rendu.symbole_defaut or rendu.classes[0].symbole
        assert symbole.couches[0].placement.props["chaque_partie"] is chaque_partie


def test_marqueur_au_centre_sur_la_geometrie_entiere(catalogue):
    """ArcGIS place le marqueur au centre de la surface entière ; QGIS, par défaut, au centre de sa partie
    visible (il découpe à l'emprise) : vers QGIS, le symbole est écrit sans découpage."""
    texte = api.ecrire(_cercle_au_centre(), ".qlr", catalogue).decode()
    assert re.search(r'<symbol[^>]*type="fill"[^>]*clip_to_extent="0"', texte)
    rapport = Rapport(fichier="x")
    api.lire(texte.replace('clip_to_extent="0"', 'clip_to_extent="1"').encode(), "x.qlr", catalogue, rapport)
    assert any("partie visible" in m.message for m in rapport.entrees)
    rapport = Rapport(fichier="x")
    api.lire(texte.encode(), "x.qlr", catalogue, rapport)
    assert not any("partie visible" in m.message for m in rapport.entrees)


def test_effet_deplacer_ecrit_toujours_ses_deux_decalages(catalogue):
    """ArcGIS Pro remplit un décalage absent de l'effet « Déplacer » avec 1 (x) ou -1 (y), mesuré en
    v1.13.1 : un contour décalé seulement en hauteur était aussi décalé d'un point vers la droite."""
    trait = CoucheSymbole("trait_uni", {"couleur": [213, 213, 213, 255], "largeur": 0.74, "deplacement_y": 0.57})
    doc = Document(couches=[Couche(nom="A", geometrie="surface", rendu=Rendu(type="unique", symbole_defaut=Symbole(
        genre="surface", couches=[trait])))])
    texte = api.ecrire(doc, ".lyrx", catalogue).decode()
    m = re.search(r'\{[^{}]*"CIMGeometricEffectMove"[^{}]*\}', texte)
    effet = json.loads(m.group(0))
    assert effet["offsetX"] == 0 and effet["offsetY"] == 0.57
    sans_x = re.sub(r',\s*"offsetX": 0\b|"offsetX": 0,\s*', "", texte)
    assert '"offsetX"' not in sans_x
    relu = api.lire(sans_x.encode(), "x.lyrx", catalogue)
    rendu = relu.couches[0].rendu
    symbole = rendu.symbole_defaut or rendu.classes[0].symbole
    assert symbole.couches[0].props.get("deplacement_x") == 1
