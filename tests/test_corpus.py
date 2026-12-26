"""Tests des corrections trouvées grâce au corpus de symbologies réelles (lot 1.5, docs/corpus.md)."""
from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET

import pytest

from conftest import RACINE
from lyrx2qlr import api
from lyrx2qlr.rapport import Rapport

sys.path.insert(0, str(RACINE / "outils" / "entrainement"))


# --- petits fichiers d'essai ----------------------------------------------------------------
def _qml(rendu: str, symboles: str = "", geometrie: str = "Polygon", etiquettes: str = "") -> bytes:
    return f"""<!DOCTYPE qgis><qgis version="3.34" styleCategories="AllStyleCategories">
<renderer-v2 {rendu}<symbols>{symboles}</symbols></renderer-v2>{etiquettes}
<layerGeometryType>{ {"Point": 0, "Line": 1, "Polygon": 2}[geometrie] }</layerGeometryType></qgis>""".encode()


def _aplat(nom: str, couleur: str = "255,0,0,255") -> str:
    return f"""<symbol type="fill" name="{nom}" alpha="1"><layer class="SimpleFill" enabled="1" locked="0" pass="0">
<Option type="Map"><Option name="color" value="{couleur}" type="QString"/><Option name="style" value="solid" type="QString"/>
<Option name="outline_style" value="no" type="QString"/></Option></layer></symbol>"""


def _lyrx(couche: dict) -> bytes:
    base = {"type": "CIMFeatureLayer", "name": "essai"}
    return json.dumps({"type": "CIMLayerDocument", "version": "3.1.0", "layerDefinitions": [base | couche]}).encode()


def _ligne(marqueur_placement: dict) -> dict:
    marqueur = {"type": "CIMVectorMarker", "enable": True, "size": 4, "markerPlacement": marqueur_placement}
    return {"renderer": {"type": "CIMSimpleRenderer", "symbol": {"type": "CIMSymbolReference", "symbol": {
        "type": "CIMLineSymbol", "symbolLayers": [marqueur]}}}}


def _options_qlr(qlr: bytes) -> list[dict]:
    racine = ET.fromstring(qlr)
    return [{o.get("name"): o.get("value") for o in c.iter("Option") if o.get("name")} | {"_classe": c.get("class")}
            for c in racine.iter("layer") if c.get("class")]


# --- ensembles de règles simples → valeurs uniques -----------------------------------------------
def test_regles_simples_deviennent_des_valeurs_uniques(catalogue):
    regles = """type="RuleRenderer"><rules key="r"><rule key="a" filter="&quot;usage&quot; = 'forêt'" symbol="0" label="Forêt"/>
<rule key="b" filter="&quot;usage&quot; IN ('pré', 'champ')" symbol="1" label="Cultures"/>
<rule key="c" filter="ELSE" symbol="2" label="Autre"/></rules>"""
    doc = api.lire(_qml(regles, _aplat("0") + _aplat("1") + _aplat("2")), "essai.qml", catalogue)
    rendu = doc.couches[0].rendu
    assert rendu.type == "categories" and rendu.champs == ["usage"]
    assert [k.valeurs for k in rendu.classes] == [[["forêt"]], [["pré"], ["champ"]]] or \
           [k.valeurs for k in rendu.classes] == [["forêt"], ["pré", "champ"]]
    assert rendu.symbole_defaut is not None and rendu.etiquette_defaut == "Autre"


def test_regles_intraduisibles_restent_signalees(catalogue):
    regles = """type="RuleRenderer"><rules key="r"><rule key="a" filter="$area &gt; 100" symbol="0" label="Grand"/></rules>"""
    r = api.convertir(_qml(regles, _aplat("0")), "essai.qml", catalogue)
    assert "valeurs uniques" not in r.rapport.en_texte()
    assert any(e.niveau == "perte" and "Ensemble de règles" in e.message for e in r.rapport.entrees)


def test_regles_quelconques_deviennent_une_expression(catalogue):
    """Règles imbriquées, ELSE, IN, IS NULL, LIKE → valeurs uniques sur CASE WHEN (When() en Arcade)."""
    regles = """type="RuleRenderer"><rules key="r">
<rule key="a" filter="&quot;modele&quot; = 'AL_7000'" label="Conduite">
  <rule key="a1" filter="&quot;largeur&quot; &gt; 0" symbol="0" label="Connue"/>
  <rule key="a2" filter="ELSE" symbol="1" label="Inconnue"/>
</rule>
<rule key="b" filter="&quot;etat&quot; IN ('aba', 'hs') AND &quot;nom&quot; LIKE '%vanne%'" symbol="2" label="Abandon"/>
<rule key="c" filter="&quot;date&quot; IS NULL" symbol="1" label="Sans date" checkstate="0"/>
<rule key="d" filter="ELSE" symbol="2" label="Autre"/>
</rules>"""
    doc = api.lire(_qml(regles, _aplat("0") + _aplat("1") + _aplat("2")), "essai.qml", catalogue)
    rendu = doc.couches[0].rendu
    assert rendu.type == "categories"
    # QGIS dessine toutes les règles qui conviennent : « Abandon » se superpose aux conduites.
    noms = [k.etiquette for k in rendu.classes]
    assert {"Conduite / Connue", "Conduite / Inconnue", "Abandon", "Conduite / Connue + Abandon"} <= set(noms)
    # « Sans date » est décochée : rien n'est dessiné, et « ELSE » non plus (comportement de QGIS).
    assert [k.visible for k in rendu.classes if k.etiquette == "Sans date"] == [False]
    assert "WHEN \"modele\" = 'AL_7000' AND \"largeur\" > 0 THEN 'Conduite / Connue'" in rendu.expression
    assert rendu.etiquette_defaut == "Autre" and rendu.symbole_defaut is not None
    lyrx = json.loads(api.ecrire(doc, ".lyrx", catalogue))
    r = lyrx["layerDefinitions"][0]["renderer"]
    arcade = r["valueExpressionInfo"]["expression"]
    assert '$feature.modele == "AL_7000" && $feature.largeur > 0, "Conduite / Connue"' in arcade
    assert 'Includes(["aba", "hs"], $feature.etat) && Find("vanne", $feature.nom) > -1' in arcade
    relu = api.lire(api.ecrire(doc, ".lyrx", catalogue), "x.lyrx", catalogue).couches[0].rendu
    assert relu.expression == rendu.expression  # aller-retour exact
    assert [k.valeurs for k in relu.classes] == [k.valeurs for k in rendu.classes]


def test_parent_qui_dessine_donne_son_symbole_aux_enfants(catalogue):
    regles = """type="RuleRenderer"><rules key="r">
<rule key="a" filter="&quot;type&quot; = 1" symbol="0" label="Route"><rule key="a1" filter="&quot;pont&quot; = 1" symbol="1" label="Pont"/></rule>
</rules>"""
    rendu = api.lire(_qml(regles, _aplat("0") + _aplat("1")), "essai.qml", catalogue).couches[0].rendu
    assert [k.etiquette for k in rendu.classes] == ["Route / Pont", "Route"]
    assert len(rendu.classes[0].symbole.couches) == 2 and len(rendu.classes[1].symbole.couches) == 1


# --- lecture ArcGIS robuste ----------------------------------------------------------------------
def test_nan_ecrit_en_texte_est_absent(catalogue):
    trait = {"type": "CIMSolidStroke", "enable": True, "width": "NaN", "color": {"type": "CIMRGBColor", "values": [0, 0, 0, 100]}}
    couche = {"renderer": {"type": "CIMSimpleRenderer", "symbol": {"type": "CIMSymbolReference", "symbol": {
        "type": "CIMLineSymbol", "symbolLayers": [trait]}}}}
    r = api.convertir(_lyrx(couche), "essai.lyrx", catalogue)
    assert r.reussi and "erreur interne" not in r.rapport.en_texte().lower()


def test_nan_json_est_absent(catalogue):
    texte = _lyrx({"minScale": 1}).replace(b'"minScale": 1', b'"minScale": NaN')
    r = api.convertir(texte, "essai.lyrx", catalogue)
    assert r.reussi


def test_classe_sans_borne_superieure_vaut_zero(catalogue):
    """ArcGIS n'écrit pas les nombres nuls : une classe sans « upperBound » s'arrête à 0 (elle était écartée avant la v1.13.0)."""
    couche = {"renderer": {"type": "CIMClassBreaksRenderer", "field": "pop", "minimumBreak": -5, "breaks": [
        {"type": "CIMClassBreak", "label": "sans borne"},
        {"type": "CIMClassBreak", "label": "ok", "upperBound": 10}]}}
    r = api.convertir(_lyrx(couche), "essai.lyrx", catalogue)
    assert r.reussi and "sans borne supérieure" not in r.rapport.en_texte()
    texte = r.donnees.decode()
    assert 'lower="-5' in texte and 'upper="0' in texte and 'upper="10' in texte


# --- placements des marqueurs le long d'une ligne ------------------------------------------------
def test_marqueur_au_milieu(catalogue):
    r = api.convertir(_lyrx(_ligne({"type": "CIMMarkerPlacementAtRatioPositions", "positionArray": [0.5]})), "essai.lyrx", catalogue)
    ligne = next(o for o in _options_qlr(r.donnees) if o["_classe"] == "MarkerLine")
    assert "CentralPoint" in (ligne.get("placements") or ligne.get("placement") or "").replace("centralpoint", "CentralPoint")


def test_marqueurs_aux_extremites_par_positions(catalogue):
    r = api.convertir(_lyrx(_ligne({"type": "CIMMarkerPlacementAtRatioPositions", "positionArray": [0, 1]})), "essai.lyrx", catalogue)
    ligne = next(o for o in _options_qlr(r.donnees) if o["_classe"] == "MarkerLine")
    valeur = (ligne.get("placements") or ligne.get("placement") or "").lower()
    assert "first" in valeur and "last" in valeur


# --- catalogue : conditions et motifs -------------------------------------------------------------
def test_condition_nombre_positif():
    from lyrx2qlr.catalogue import _condition_valeur
    assert _condition_valeur(">0", 0.5) and not _condition_valeur(">0", 0) and not _condition_valeur(">0", None)


def test_motif_propre_a_une_classe(catalogue):
    assert catalogue.ignore("qgis", "outline_width", "0.26", classe="SimpleLine")
    assert not catalogue.ignore("qgis", "outline_width", "0.26", classe="SimpleFill")
    assert catalogue.visible("qgis", "outline_width", classe="SimpleFill")


# --- étiquettes : placements et casse ---------------------------------------------------------------
def test_casse_titre_annoncee_vers_arcgis(catalogue):
    etiquettes = """<labeling type="simple"><settings><text-style fieldName="nom" fontFamily="Arial" fontSize="10"
 capitalization="1004"/><placement placement="1" quadOffset="2"/></settings></labeling>"""
    r = api.convertir(_qml('type="singleSymbol">', _aplat("0"), "Point", etiquettes), "essai.qml", catalogue)
    assert r.reussi
    texte = r.rapport.en_texte().lower()
    assert "casse" in texte or "titre" in texte, texte


# --- diagrammes désactivés -------------------------------------------------------------------------
def test_diagramme_desactive_non_signale(catalogue):
    diag = """<SingleCategoryDiagramRenderer diagramType="Pie"><DiagramCategory enabled="0"/></SingleCategoryDiagramRenderer>"""
    qml = _qml('type="singleSymbol">', _aplat("0")).replace(b"</qgis>", diag.encode() + b"</qgis>")
    r = api.convertir(qml, "essai.qml", catalogue)
    assert "diagramme" not in r.rapport.en_texte().lower()


# --- images intégrées : format reconnu aux premiers octets ---------------------------------------
@pytest.mark.parametrize("debut, format_", [("Qk", "bmp"), ("iVBOR", "png"), ("/9j/", "jpeg"), ("R0lG", "gif")])
def test_format_image_integree(outils_conv, debut, format_):
    from lyrx2qlr.proprietes import _qgis_vers_pivot
    image = _qgis_vers_pivot(outils_conv, {"type": "image", "qgis": "x"}, lambda _: "base64:" + debut + "AAAA", {}, "essai")
    assert image.startswith(f"data:image/{format_};base64,")


@pytest.fixture()
def outils_conv(catalogue):
    from lyrx2qlr.proprietes import Convertisseur
    from lyrx2qlr.rapport import Rapport
    return Convertisseur(catalogue, Rapport())


# --- outil corpus : jamais de secret dans le dépôt -------------------------------------------------
def test_nettoyage_des_secrets(tmp_path):
    import corpus
    f = tmp_path / "x.lyrx"
    f.write_text('{"workspaceConnectionString": "SERVER=s;USER=u;ENCRYPTED_PASSWORD=00022e68;TOKEN=abc;DATABASE=d"}', encoding="utf-8")
    assert corpus.nettoyer(f)
    texte = f.read_text(encoding="utf-8")
    assert "00022e68" not in texte and "abc" not in texte and "DATABASE=d" in texte
    assert not corpus.nettoyer(f)  # déjà propre


def test_nettoyage_garde_le_xml_lisible(tmp_path):
    """Un .qlr nettoyé reste du XML valide et ne garde pas le mot de passe entre apostrophes."""
    import xml.etree.ElementTree as ET
    import corpus
    f = tmp_path / "x.qlr"
    f.write_text("<qlr><datasource>dbname='b' host=h user='u' password='secret1' table=\"s\".\"t\"</datasource></qlr>",
                 encoding="utf-8")
    assert corpus.nettoyer(f)
    texte = f.read_text(encoding="utf-8")
    assert "secret1" not in texte and "user='u'" in texte and "table=" in texte
    ET.fromstring(texte)
    # un fichier nettoyé par l'ancienne version (marqueur entre chevrons) est réparé
    f.write_text("<qlr><datasource>user='u' password=<retiré>'secret2' key='id'</datasource></qlr>", encoding="utf-8")
    assert corpus.nettoyer(f)
    texte = f.read_text(encoding="utf-8")
    assert "secret2" not in texte and "key='id'" in texte
    ET.fromstring(texte)


def test_regles_parent_qui_dessine_avec_niveaux_de_symboles(catalogue):
    """Le symbole d'une règle parente, donné à plusieurs enfants, est copié : les niveaux se règlent sans erreur."""
    regles = """type="RuleRenderer" symbollevels="1"><rules key="r">
<rule key="a" filter="&quot;type&quot; = 1" symbol="0" label="Route">
  <rule key="a1" filter="&quot;pont&quot; = 1" symbol="1" label="Pont"/>
  <rule key="a2" filter="&quot;tunnel&quot; = 1" symbol="2" label="Tunnel"/>
</rule></rules>"""
    rendu = api.lire(_qml(regles, _aplat("0") + _aplat("1") + _aplat("2")), "essai.qml", catalogue).couches[0].rendu
    assert rendu.niveaux and [k.etiquette for k in rendu.classes] == ["Route / Pont + Route / Tunnel", "Route / Pont", "Route / Tunnel", "Route"]
    assert rendu.classes[0].symbole.couches[0] is not rendu.classes[1].symbole.couches[0]


# --- règles superposées et échelles propres --------------------------------------------------------
_TROIS = _aplat("0", "255,0,0,255") + _aplat("1", "0,255,0,255") + _aplat("2", "0,0,255,255")


def _rendu_regles(catalogue, corps: str):
    r = Rapport()
    source = _qml(f'type="RuleRenderer"><rules key="r">{corps}</rules>', _TROIS)
    return api.lire(source, "essai.qml", catalogue, r), r


def test_regles_exclusives_sans_avertissement(catalogue):
    doc, r = _rendu_regles(catalogue, """<rule filter="v &lt; 10" symbol="0" label="petit"/>
<rule filter="v &gt;= 10 AND v &lt; 20" symbol="1" label="moyen"/><rule filter="NOT (v &lt; 20)" symbol="2" label="grand"/>""")
    assert [k.etiquette for k in doc.couches[0].rendu.classes] == ["petit", "moyen", "grand"]
    assert not [e for e in r.entrees if e.niveau != "info"]


def test_regles_qui_se_recouvrent_empilent_leurs_symboles(catalogue):
    doc, r = _rendu_regles(catalogue, """<rule filter="a = 1" symbol="0" label="A"/><rule filter="b = 1" symbol="1" label="B"/>""")
    classes = {k.etiquette: k for k in doc.couches[0].rendu.classes}
    assert set(classes) == {"A + B", "A", "B"}
    assert [c.props["couleur"][:3] for c in classes["A + B"].symbole.couches] == [[255, 0, 0], [0, 255, 0]]  # B au-dessus
    assert doc.couches[0].rendu.expression.startswith('CASE WHEN "a" = 1 AND "b" = 1 THEN \'A + B\'')
    assert not [e for e in r.entrees if e.niveau != "info"]


def test_trop_de_recouvrements_restent_annonces(catalogue):
    doc, r = _rendu_regles(catalogue, "".join(f'<rule filter="c{i} = 1" symbol="0" label="R{i}"/>' for i in range(12)))
    assert len(doc.couches[0].rendu.classes) == 12
    assert any(e.niveau == "avertissement" and "que le symbole de la première" in e.message for e in r.entrees)


def test_echelles_propres_aux_regles_aller_retour(catalogue):
    doc, r = _rendu_regles(catalogue, """<rule filter="a = 1" symbol="0" label="A" scalemaxdenom="2000"/>
<rule filter="a = 1" symbol="1" label="A" scalemindenom="2000" scalemaxdenom="9000"/><rule filter="a = 2" symbol="2" label="B"/>""")
    lyrx = api.ecrire(doc, ".lyrx", catalogue)
    k = json.loads(lyrx)["layerDefinitions"][0]["renderer"]["groups"][0]["classes"][0]
    assert k["symbol"]["minScale"] == 2000 and "maxScale" not in k["symbol"]
    assert [(s["minScale"], s["maxScale"]) for s in k["alternateSymbols"]] == [(9000, 2000)]
    qlr = api.ecrire(api.lire(lyrx, "x.lyrx", catalogue), ".qlr", catalogue)
    assert qlr.count(b"<rule ") == 3 and b'scalemindenom="2000"' in qlr
    assert api.lire(qlr, "x.qlr", catalogue).couches[0].rendu == doc.couches[0].rendu
    assert not [e for e in r.entrees if e.niveau != "info"]


def test_regle_hors_echelle_ou_decochee_retient_l_entite_devant_else(catalogue):
    """Vérifié dans QGIS 3.44 : « ELSE » ne dessine pas une entité retenue par une règle décochée ou hors échelle."""
    from lyrx2qlr.regles import Regle, dessinees
    a = Regle(filtre=("bin", "=", ("champ", "a"), ("num", "1")), symbole=0, haut=1000)
    sinon = Regle(sinon=True, symbole=1)
    vrais = frozenset([a.cle()])
    assert dessinees([a, sinon], vrais, 500) == [a] and dessinees([a, sinon], vrais, 5000) == []
    a.active = False
    assert dessinees([a, sinon], vrais, 500) == [] and dessinees([a, sinon], frozenset(), 500) == [sinon]


def test_plages_qui_se_recouvrent_comme_arcgis():
    from lyrx2qlr.modele import Symbole, plages_sans_recouvrement
    loin, pres = Symbole("point", opacite=0.5, echelle_min=5000, echelle_max=1700), Symbole("point", echelle_min=3000, echelle_max=1200)
    assert [(s.echelle_max, s.echelle_min, s.opacite) for s in plages_sans_recouvrement([loin, pres])] == [(1200, 3000, 1.0), (3000, 5000, 0.5)]
