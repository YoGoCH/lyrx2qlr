"""Rasters, services de cartes, cartes de chaleur et groupes (données inventées)."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET

import pytest

from conftest import comparer_documents
from lyrx2qlr import api, rampes
from lyrx2qlr.rapport import Rapport


def _rvb(*v):
    return {"type": "CIMRGBColor", "values": list(v)}


ROUGE, VERT, BLEU = _rvb(255, 0, 0, 100), _rvb(0, 160, 0, 100), _rvb(0, 0, 255, 100)


def _rampe(a, b):
    return {"type": "CIMLinearContinuousColorRamp", "fromColor": a, "toColor": b}


def _raster(z, **k):
    return {"type": "CIMRasterLayer", "name": "image", "uRI": "CIMPATH=m/image.json", "visibility": True, "blendingMode": "Alpha",
            "dataConnection": {"type": "CIMStandardDataConnection", "workspaceConnectionString": "DATABASE=C:\\donnees",
                               "workspaceFactory": "Raster", "dataset": "pente.tif", "datasetType": "esriDTAny"}, "colorizer": z, **k}


def _lyrx(*definitions, racines=None):
    return json.dumps({"type": "CIMLayerDocument", "version": "3.0.0", "layers": racines or [d["uRI"] for d in definitions],
                       "layerDefinitions": list(definitions)}).encode()


def _aller_retour(donnees, catalogue, nom="x.lyrx"):
    """Convertit, vérifie que le modèle revient identique ; renvoie (document, sortie, rapport)."""
    autre, r = (".qlr" if nom.endswith(".lyrx") else ".lyrx"), Rapport()
    doc = api.lire(donnees, nom, catalogue, r)
    sortie = api.ecrire(doc, autre, catalogue, r)
    ecarts = comparer_documents(doc, api.lire(sortie, "x" + autre, catalogue))
    assert [e for e in ecarts if not (nom.endswith(".qml") and ".source." in e)] == []  # un .qml n'a pas de source
    return doc, sortie, r


ETIREMENT = {"type": "CIMRasterStretchColorizer", "colorRamp": {"type": "CIMMultipartColorRamp", "weights": [0.2, 0.8],
             "colorRamps": [_rampe(BLEU, VERT), _rampe(VERT, ROUGE)]}, "stretchType": "MinimumMaximum",
             "useCustomStretchMinMax": True, "customStretchMin": 40, "customStretchMax": 150}


def test_etirement(catalogue):
    doc, sortie, r = _aller_retour(_lyrx(_raster(ETIREMENT, transparency=40)), catalogue)
    e = ET.fromstring(sortie).find(".//rasterrenderer")
    assert e.get("type") == "singlebandpseudocolor" and e.get("opacity") == "0.6"
    assert [(i.get("value"), i.get("color")) for i in e.iter("item")] == [("40", "#0000ff"), ("62", "#00a000"), ("150", "#ff0000")]
    assert ET.fromstring(sortie).findtext(".//datasource") == "C:/donnees/pente.tif"
    assert r.compter("perte") == 0
    inverse = api.lire(_lyrx(_raster({**ETIREMENT, "invert": True})), "x.lyrx", catalogue).couches[0].raster.rampe
    assert inverse == rampes.inverser(doc.couches[0].raster.rampe)


def test_etirement_d_apres_les_statistiques(catalogue):
    stats = {"type": "StatsHistogram", "min": 0, "max": 100, "mean": 50, "stddev": 10, "limitMin": 0, "limitMax": 100, "histogram": [1] * 100}
    z = {**ETIREMENT, "useCustomStretchMinMax": False, "stretchStats": stats, "standardDeviationParam": 2, "minPercent": 10, "maxPercent": 20}
    for sorte, bornes in (("MinimumMaximum", [0, 100]), ("StandardDeviations", [30, 70]), ("PercentMinimumMaximum", [10, 80])):
        raster = _aller_retour(_lyrx(_raster({**z, "stretchType": sorte})), catalogue)[0].couches[0].raster
        assert raster.etirement == "fixe" and raster.bornes == [bornes]
    del z["stretchStats"]
    doc, sortie, r = _aller_retour(_lyrx(_raster(z)), catalogue)
    assert doc.couches[0].raster.etirement == "vue" and "UpdatedCanvas" in sortie.decode()
    assert any("statistiques" in e.message for e in r.entrees)


def test_classes(catalogue):
    z = {"type": "CIMRasterClassifyColorizer", "field": "Value", "minimumBreak": -5, "classBreaks": [
        {"type": "CIMRasterClassBreak", "label": "froid", "color": BLEU},  # borne absente : zéro
        {"type": "CIMRasterClassBreak", "upperBound": 8.5, "label": "chaud", "color": ROUGE}]}
    _, sortie, r = _aller_retour(_lyrx(_raster(z)), catalogue)
    ombre = ET.fromstring(sortie).find(".//colorrampshader")
    assert ombre.get("colorRampType") == "DISCRETE" and ombre.get("maximumValue") == "8.5"
    assert [(i.get("value"), i.get("label")) for i in ombre.iter("item")] == [("0", "froid"), ("inf", "chaud")]
    assert r.compter("perte") == 0


@pytest.mark.parametrize("champ,valeurs,pertes", [("Value", ["1", "2", "5"], 0), ("SOL", ["1", "2", "5"], 1), ("Value", ["A", "B", "C"], 1)])
def test_valeurs(catalogue, champ, valeurs, pertes):
    classes = [{"type": "CIMRasterUniqueValueClass", "values": valeurs[:2], "label": "a", "color": VERT},
               {"type": "CIMRasterUniqueValueClass", "values": valeurs[2:], "label": "b", "color": ROUGE}]
    z = {"type": "CIMRasterUniqueValueColorizer", "fieldName": champ, "groups": [{"classes": classes}]}
    doc, _, r = _aller_retour(_lyrx(_raster(z)), catalogue)
    assert [k.valeur for k in doc.couches[0].raster.classes] == ([1, 2, 5] if not pertes else [-1, -2, -3])
    assert r.compter("perte") == pertes


def test_rvb(catalogue):
    z = {"type": "CIMRasterRGBColorizer", "stretchType": "None", "redBandIndex": 3, "greenBandIndex": 2,
         "useRedBand": True, "useGreenBand": True, "useBlueBand": True, "blueBandIndex": 1}
    doc, sortie, r = _aller_retour(_lyrx(_raster(z)), catalogue)
    e = ET.fromstring(sortie).find(".//rasterrenderer")
    assert [e.get(c + "Band") for c in ("red", "green", "blue")] == ["4", "3", "2"] and doc.couches[0].raster.etirement == "aucun"
    assert r.compter("perte") == 0


def test_lumiere(catalogue):
    for b, c in ((20, 30), (-15, -40), (0, 60)):
        doc, sortie, _ = _aller_retour(_lyrx(_raster({**ETIREMENT, "brightness": b, "contrast": c})), catalogue)
        retour = json.loads(api.ecrire(api.lire(sortie, "x.qlr", catalogue), ".lyrx", catalogue))["layerDefinitions"][0]["colorizer"]
        assert retour.get("brightness", 0) == pytest.approx(b, abs=1) and retour.get("contrast", 0) == pytest.approx(c, abs=1)


def test_raster_mal_forme_ne_perd_pas_les_autres(catalogue):
    casse = {**_raster({**ETIREMENT, "customStretchMin": "abc"}), "uRI": "CIMPATH=m/casse.json"}
    r = api.convertir(_lyrx(casse, _raster(ETIREMENT)), "x.lyrx", catalogue)
    assert r.reussi and r.donnees.count(b"<maplayer ") == 1 and r.rapport.compter("perte") == 1


def test_qml_de_raster(catalogue):
    qml = b"""<qgis version="3.34"><pipe><rasterrenderer type="hillshade" band="1" opacity="0.5"/></pipe><blendMode>6</blendMode></qgis>"""
    r = api.convertir(qml, "ombrage.qml", catalogue)
    couche = json.loads(r.donnees)["layerDefinitions"][0]
    assert couche["blendingMode"] == "Multiply" and couche["transparency"] == 50 and r.rapport.compter("perte") == 1


# == services ====================================================================
def test_wms(catalogue):
    def feuille(nom, visible):
        return {"type": "CIMWMSSubLayer", "name": nom, "subLayerID": nom, "visibility": visible}
    wms = {"type": "CIMWMSLayer", "name": "fond", "uRI": "CIMPATH=m/fond.json", "visibility": True, "serviceConnection": {
        "type": "CIMWMSServiceConnection", "version": "1.3.0", "serverConnection": {
            "type": "CIMInternetServerConnection", "user": "moi-invente", "password": "secret-invente",
            "url": "https://moi-invente:secret-invente@carte.exemple.test/wms?map=a&TOKEN=jeton-invente"}},
        "subLayers": [{"type": "CIMServiceCompositeSubLayer", "visibility": True,
                       "subLayers": [feuille("dessus", True), feuille("cachee", False), feuille("dessous", True)]}]}
    doc, sortie, r = _aller_retour(_lyrx(wms), catalogue)
    source = ET.fromstring(sortie).findtext(".//datasource")
    assert re.findall(r"layers=(\w+)", source) == ["dessous", "dessus"]
    assert source.endswith("url=https://carte.exemple.test/wms?map=a")
    for texte in (sortie.decode(), r.en_texte(), json.dumps(json.loads(api.ecrire(doc, ".lyrx", catalogue)))):
        assert "invente" not in texte
    assert not api.convertir(_lyrx(wms), "x.lyrx", catalogue, garder_source=False).donnees.count(b"exemple.test")


def test_wms_de_qgis_sans_identifiant(catalogue):
    qlr = """<qlr><layer-tree-group/><maplayers><maplayer type="raster"><id>a</id><layername>t</layername><provider>wms</provider>
      <datasource>%s</datasource></maplayer></maplayers></qlr>"""
    adresse = "username=moi-invente&amp;password=secret-invente&amp;type=xyz&amp;url=https://t.exemple.test/%7Bz%7D/%7Bx%7D/%7By%7D.png?apikey%3Dcle-invente"
    r = api.convertir((qlr % adresse).encode(), "t.qlr", catalogue)
    assert "invente" not in r.donnees.decode() + r.rapport.en_texte()
    assert json.loads(r.donnees)["layerDefinitions"][0]["serviceConnection"]["url"].startswith("https://t.exemple.test/{level}/{col}/{row}.png")


# == cartes de chaleur ===========================================================
CHALEUR = """<qgis version="3.34"><renderer-v2 type="heatmapRenderer" radius="10" radius_unit="0" max_value="0" weight_expression="%s">
  <colorramp type="gradient" name="[source]"><Option type="Map"><Option name="color1" value="255,255,255,%d,rgb:1,1,1,0"/>
  <Option name="color2" value="255,0,0,255,rgb:1,0,0,1"/><Option name="stops" value="0.3;0,0,255,255,rgb:0,0,1,1;rgb;ccw:0.6;0,255,0,255"/>
  </Option></colorramp></renderer-v2></qgis>"""


@pytest.mark.parametrize("poids,champ,pertes", [("&quot;poids&quot;", "poids", 0), ("", None, 0), ("a * 2", None, 1)])
def test_chaleur(catalogue, poids, champ, pertes):
    _, sortie, r = _aller_retour((CHALEUR % (poids, 0)).encode(), catalogue, "x.qml")
    couche = json.loads(sortie)["layerDefinitions"][0]
    z = couche["renderer"]
    assert z["type"] == "CIMHeatMapRenderer" and z.get("field") == champ and z["radius"] == pytest.approx(28.3465, abs=0.001)
    assert z["colorScheme"]["weights"] == [0.3, 0.3, 0.4] and r.compter("perte") == pertes


def test_chaleur_transparente_loin_des_points(catalogue):
    """ArcGIS ne dessine rien là où la densité est nulle : dans QGIS, la rampe commence transparente."""
    lyrx = api.convertir((CHALEUR % ("", 255)).encode(), "x.qml", catalogue).donnees
    _, sortie, _ = _aller_retour(lyrx, catalogue)
    props = {o.get("name"): o.get("value") for o in ET.fromstring(sortie).find(".//colorramp").iter("Option")}
    assert props["color1"] == "255,255,255,0" and props["stops"].startswith("0.001;255,255,255,255:")


# == groupes =====================================================================
def test_groupes(catalogue):
    def image(nom):
        return {**_raster(ETIREMENT), "name": nom, "uRI": f"CIMPATH=m/{nom}.json"}

    def groupe(nom, uri, *enfants, **k):
        return {"type": "CIMGroupLayer", "name": nom, "uRI": uri, "visibility": True, "layers": [f"CIMPATH=m/{e}.json" for e in enfants], **k}
    definitions = [image("d"), image("b"), image("a"), groupe("G", "CIMPATH=m/g.json", "a", "h", minScale=5000), image("c"),
                   groupe("G", "CIMPATH=m/h.json", "b", "g")]  # même nom, et une boucle
    doc, sortie, _ = _aller_retour(_lyrx(*definitions, racines=["CIMPATH=m/g.json", "CIMPATH=m/c.json", "CIMPATH=m/d.json"]), catalogue)
    assert [(c.nom, [g.rang for g in c.groupes]) for c in doc.couches] == [("a", [1]), ("b", [1, 2]), ("c", []), ("d", [])]
    assert doc.couches[1].echelle_min == 5000 and doc.couches[2].echelle_min is None
    arbre = ET.fromstring(sortie).find("layer-tree-group")
    assert [n.get("name") for n in arbre if n.tag != "customproperties"] == ["G", "c", "d"]
    assert [n.get("name") for n in arbre.iter("layer-tree-layer")] == ["a", "b", "c", "d"]


def test_rampe_simplifiee_une_fois():
    arrets = [[i / 200, [i, 255 - i, min(255, 2 * i), 255]] for i in range(201)]
    simple = rampes.simplifier(arrets)
    assert len(simple) < 6 and rampes.simplifier(simple) == simple


def test_qgis_ouvre_les_rasters_et_la_chaleur(catalogue):
    pytest.importorskip("qgis.core")
    from qgis.core import QgsFeatureRenderer, QgsReadWriteContext, QgsSingleBandPseudoColorRenderer
    from qgis.PyQt.QtXml import QDomDocument
    doc = QDomDocument()
    doc.setContent(api.convertir(_lyrx(_raster(ETIREMENT)), "x.lyrx", catalogue).donnees.decode())
    e = doc.elementsByTagName("rasterrenderer").at(0).toElement()
    assert QgsSingleBandPseudoColorRenderer.create(e, None).shader().rasterShaderFunction().colorRampItemList()[1].value == pytest.approx(62)
    lyrx = api.convertir((CHALEUR % ("&quot;poids&quot;", 0)).encode(), "x.qml", catalogue).donnees
    doc.setContent(api.convertir(lyrx, "x.lyrx", catalogue).donnees.decode())
    chaleur = QgsFeatureRenderer.load(doc.elementsByTagName("renderer-v2").at(0).toElement(), QgsReadWriteContext())
    assert chaleur.type() == "heatmapRenderer" and chaleur.weightExpression() == '"poids"' and chaleur.radius() == pytest.approx(10, abs=0.01)


def test_raster_calcule_par_une_fonction(catalogue):
    """La source est alors une description XML : annoncée, jamais recopiée."""
    couche = _raster(ETIREMENT)
    couche["dataConnection"]["dataset"] = "<XmlRasterDataset><Path>C:\\invente</Path></XmlRasterDataset>"
    r = api.convertir(_lyrx(couche), "x.lyrx", catalogue)
    assert r.reussi and b"invente" not in r.donnees and r.rapport.compter("perte") == 1
