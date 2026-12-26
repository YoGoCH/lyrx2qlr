"""Tailles, couleurs et rotations calculées d'ArcGIS Pro, et couches de symbole QGIS récrites (mesures : docs/limites.md)."""
import json

import pytest
from conftest import comparer_documents
from test_corpus import _qml

from lyrx2qlr import api
from lyrx2qlr.catalogue import Catalogue

CAT = Catalogue.charger()


def _options(**k):
    return '<Option type="Map">' + "".join(f'<Option name="{a}" value="{b}" type="QString"/>' for a, b in k.items()) + "</Option>"


def _couche(classe, sous="", **k):
    return f'<layer class="{classe}" enabled="1" pass="0">{_options(**k)}{sous}</layer>'


def _symbole(genre, *couches, nom="0"):
    return f'<symbol type="{genre}" name="{nom}" alpha="1">{"".join(couches)}</symbol>'


def _calcul(propriete, expression):
    e = expression.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")
    return ('<data_defined_properties><Option type="Map"><Option name="properties" type="Map">'
            f'<Option name="{propriete}" type="Map"><Option name="active" value="true" type="bool"/><Option name="expression" value="{e}" '
            'type="QString"/><Option name="type" value="3" type="int"/></Option></Option></Option></data_defined_properties>')


def _memes(a, nom_a, b, nom_b):
    """Mêmes symboles, aux arrondis d'unités près."""
    return [e for e in comparer_documents(api.lire(a, nom_a, CAT), api.lire(b, nom_b, CAT)) if ".rendu" in e] == []


def _unique(genre, *couches):
    return _qml('type="singleSymbol">', _symbole(genre, *couches))


def _pertes(r):
    return [e.message for e in r.rapport.entrees if e.niveau == "perte"]


def _rendu(donnees, nom):
    return api.lire(donnees, nom, CAT).couches[0].rendu


def _marqueurs(*tailles, forme="circle", **k):
    return [_couche("SimpleMarker", name=forme, size=t, size_unit="Point", color="0,0,0,255", outline_style="no", **k) for t in tailles]


def _lyrx(genre, *couches):
    return json.loads(api.convertir(_unique(genre, *couches), "s.qml", CAT).donnees)


def _variable(**k):
    return {"type": "CIMSizeVisualVariable", "minSize": 4, "maxSize": 30, "minValue": 20, "maxValue": 80, "variableType": "Graduated",
            "normalizationType": "Nothing", "valueExpressionInfo": {"type": "CIMExpressionInfo", "expression": "$feature.v"}, **k}


def _aller_retour_stable(j):
    """Le .lyrx converti en .qlr puis en .lyrx garde le même rendu neutre."""
    r = api.convertir(json.dumps(j).encode(), "s.lyrx", CAT)
    retour = api.convertir(r.donnees, "s.qlr", CAT)
    source = json.dumps(j).encode()
    assert _memes(source, "s.lyrx", r.donnees, "s.qlr") and _memes(source, "s.lyrx", retour.donnees, "s.lyrx")
    return r, _rendu(source, "s.lyrx")


def test_variable_de_taille_graduee():
    j = _lyrx("marker", *_marqueurs(10, 5))
    j["layerDefinitions"][0]["renderer"]["visualVariables"] = [_variable()]
    r, rendu = _aller_retour_stable(j)
    assert _pertes(r) == []
    grand, petit = (c.dynamiques["taille"] for c in rendu.classes[0].symbole.couches)
    assert grand.expression == '"v"'
    assert (grand.transformation["min"], grand.transformation["max"], grand.transformation["nul"]) == (4, 30, 10)
    assert (petit.transformation["min"], petit.transformation["max"], petit.transformation["nul"]) == (2, 15, 5)


def test_variable_de_taille_directe_et_symboles_proportionnels():
    j = _lyrx("marker", *_marqueurs(10))
    ancien = j["layerDefinitions"][0]["renderer"]
    ancien["visualVariables"] = [_variable(variableType="Expression")]
    r, rendu = _aller_retour_stable(j)
    d = rendu.classes[0].symbole.couches[0].dynamiques["taille"]
    assert _pertes(r) == [] and (d.expression, d.transformation, d.unite) == ('"v"', None, "Point")
    j["layerDefinitions"][0]["renderer"] = {"type": "CIMProportionalRenderer", "field": "v", "minSymbol": ancien["symbol"],
                                            "visualVariables": [_variable()]}
    r, rendu = _aller_retour_stable(j)
    assert _pertes(r) == [] and rendu.classes[0].symbole.couches[0].dynamiques["taille"].transformation["max"] == 30
    j["layerDefinitions"][0]["renderer"]["unitSymbolization"] = {"type": "CIMUnitSymbolization"}
    assert _pertes(api.convertir(json.dumps(j).encode(), "s.lyrx", CAT))


@pytest.mark.parametrize("reglage", [
    {"variableType": "Random"}, {"sizeValues": [1, 2], "dataValues": [3, 4]}, {"normalizationType": "Field"}, {"minValue": 80},
    {"minValue": "x"}, {"valueExpressionInfo": {"expression": "$view.scale"}}, {"valueExpressionInfo": None}])
def test_variable_de_taille_refusee_est_une_perte(reglage):
    j = _lyrx("marker", *_marqueurs(10))
    j["layerDefinitions"][0]["renderer"]["visualVariables"] = [_variable(**reglage)]
    r = api.convertir(json.dumps(j).encode(), "s.lyrx", CAT)
    assert any("Taille selon un champ" in m for m in _pertes(r))


def _relier(j, propriete, expression, cible):
    ref = j["layerDefinitions"][0]["renderer"]["symbol"]
    cible(ref["symbol"]["symbolLayers"][0])["primitiveName"] = "p"
    ref["primitiveOverrides"] = [{"type": "CIMPrimitiveOverride", "primitiveName": "p", "propertyName": propriete,
                                  "valueExpressionInfo": {"type": "CIMExpressionInfo", "expression": expression}}]
    return j


@pytest.mark.parametrize("horaire, attendu", [(False, '-"cap"'), (True, '"cap"')])
def test_rotation_reliee(horaire, attendu):
    j = _relier(_lyrx("marker", *_marqueurs(10, forme="triangle")), "Rotation", "$feature.cap", lambda s: s)
    j["layerDefinitions"][0]["renderer"]["symbol"]["symbol"]["symbolLayers"][0].update(rotation=45, rotateClockwise=horaire)
    r, rendu = _aller_retour_stable(j)
    assert _pertes(r) == [] and rendu.rotation_expression == attendu
    assert not rendu.classes[0].symbole.couches[0].props.get("angle")


def test_rotations_differentes_gardent_les_angles():
    j = _relier(_lyrx("marker", *_marqueurs(10, 20, forme="triangle", angle=30)), "Rotation", "$feature.cap", lambda s: s)
    r = api.convertir(json.dumps(j).encode(), "s.lyrx", CAT)
    rendu = _rendu(json.dumps(j).encode(), "s.lyrx")
    assert any("Rotations reliées" in m for m in _pertes(r)) and rendu.rotation_expression is None
    assert len({c.props["angle"] for c in rendu.classes[0].symbole.couches}) == 1


@pytest.mark.parametrize("propriete, cible", [
    ("Color", lambda s: s["markerGraphics"][0]["symbol"]["symbolLayers"][-1]), ("FillColor", lambda s: s["markerGraphics"][0])])
def test_couleur_ecrite_dans_un_champ_arcgis(propriete, cible):
    r, rendu = _aller_retour_stable(_relier(_lyrx("marker", *_marqueurs(10)), propriete, "$feature.teinte", cible))
    d = rendu.classes[0].symbole.couches[0].dynamiques["couleur"]
    assert _pertes(r) == [] and (d.expression, d.transformation) == ('"teinte"', {"sorte": "couleur_arcgis"})
    assert "color_cmyk" in r.donnees.decode()


def test_couleur_par_expression_qgis():
    q = _unique("marker", _marqueurs(10)[0].replace("</layer>", _calcul("fillColor", "if(\"a\" > 1, '255,0,0,128', '#00ff00')") + "</layer>"))
    r = api.convertir(q, "s.qml", CAT)
    assert _pertes(r) == [] and "IIf($feature.a > 1" in r.donnees.decode() and "/ 255" in r.donnees.decode()
    assert _memes(q, "s.qml", r.donnees, "s.lyrx")


@pytest.mark.parametrize("couleur, perte", [("0,160,223,255", False), ("0,160,220,255", True)])
def test_couleur_du_projet(couleur, perte):
    ligne = _couche("SimpleLine", _calcul("outlineColor", "project_color('bleu_#00A0DF')"), line_color=couleur, line_width=1)
    r = api.convertir(_unique("line", ligne), "s.qml", CAT)
    assert bool(_pertes(r)) == perte
    assert perte or any("Couleur du projet" in e.message for e in r.rapport.entrees if e.niveau == "avertissement")


def test_filtres_d_affichage_coupes():
    j = _lyrx("marker", *_marqueurs(10))
    couche = j["layerDefinitions"][0]
    couche["displayFilters"] = [{"type": "CIMDisplayFilter", "name": "f", "minScale": 5000}]
    couche.pop("enableDisplayFilters", None)
    assert _pertes(api.convertir(json.dumps(j).encode(), "s.lyrx", CAT)) == []
    couche["enableDisplayFilters"] = True
    assert _pertes(api.convertir(json.dumps(j).encode(), "s.lyrx", CAT))


def _trait(**k):
    return _couche("SimpleLine", line_color="200,0,0,255", line_width=0.5, line_width_unit="MM", **k)


def _hachures(sous):
    return _couche("HashLine", _symbole("line", sous, nom="@0@0"), hash_angle=30, hash_length=6, hash_length_unit="Point", interval=4,
                   interval_unit="Point", offset=2, offset_unit="Point", placements="Interval", rotate=1)


def test_trait_a_hachures():
    q = _unique("line", _hachures(_trait()))
    r = api.convertir(q, "s.qml", CAT)
    c = _rendu(q, "s.qml").classes[0].symbole.couches[0]
    assert _pertes(r) == [] and c.type == "marqueur_simple" and c.props["forme"] == "line" and c.props["taille"] == 6
    assert c.placement.props["intervalle"] == 4 and _memes(q, "s.qml", r.donnees, "s.lyrx")
    tirets = api.convertir(_unique("line", _hachures(_trait(line_style="dash"))), "s.qml", CAT)
    assert any("HashLine" in m for m in _pertes(tirets))


def test_decalage_de_marqueurs_le_long_d_une_ligne():
    """Positif : à droite de la ligne dans QGIS, à gauche dans ArcGIS Pro (vérifié par le dessin)."""
    j = _lyrx("line", _couche("MarkerLine", _symbole("marker", *_marqueurs(4), nom="@0@0"), interval=5, interval_unit="Point", offset=2,
                              offset_unit="Point", placements="Interval", rotate=1))
    couche = j["layerDefinitions"][0]["renderer"]["symbol"]["symbol"]["symbolLayers"][0]
    assert couche["markerPlacement"]["offset"] == -2


def test_marqueur_rempli_et_ellipse():
    fond = _couche("SimpleFill", color="0,200,0,255", style="solid", outline_color="0,0,0,255", outline_style="solid", outline_width=0.4,
                   outline_width_unit="MM")
    rempli = _couche("FilledMarker", _symbole("fill", fond, nom="@0@0"), name="star", size=10, size_unit="Point", angle=20)
    ellipse = {"symbol_name": "rectangle", "symbol_width": 10, "symbol_width_unit": "Point", "symbol_height_unit": "Point",
               "color": "255,0,0,255", "outline_color": "0,0,0,255", "outline_width": 1, "outline_width_unit": "Point"}
    q = _unique("marker", rempli, _couche("EllipseMarker", symbol_height=5, **ellipse), _couche("EllipseMarker", symbol_height=10, **ellipse))
    r = api.convertir(q, "s.qml", CAT)
    couches = _rendu(q, "s.qml").classes[0].symbole.couches
    assert _pertes(r) == [] and [c.type for c in couches] == ["marqueur_simple", "marqueur_vectoriel", "marqueur_simple"]
    assert couches[0].props["forme"] == "star" and couches[0].props["couleur"] == [0, 200, 0, 255]
    assert _memes(q, "s.qml", r.donnees, "s.lyrx")
    degrade = _couche("FilledMarker", _symbole("fill", _couche("GradientFill"), nom="@0@0"), name="star", size=10)
    assert any("FilledMarker" in m for m in _pertes(api.convertir(_unique("marker", degrade), "s.qml", CAT)))


def test_grille_a_colonnes_decalees():
    def grille(**k):
        return _unique("fill", _couche("PointPatternFill", _symbole("marker", *_marqueurs(2), nom="@0@0"), distance_x=10, distance_y=8,
                                       distance_x_unit="Point", distance_y_unit="Point", displacement_x_unit="Point", displacement_y_unit="Point", **k))
    q = grille(displacement_x=3, displacement_y=2)
    r = api.convertir(q, "s.qml", CAT)
    places = [c.placement.props for c in _rendu(q, "s.qml").classes[0].symbole.couches]
    assert not [e for e in r.rapport.entrees if "displacement" in e.message or "Décalage des lignes" in e.message]
    assert {(p.get("decalage_x") or 0, p.get("decalage_y") or 0) for p in places} == {(0, 0), (10, 2), (3, -8), (13, -6)}
    assert all((p["pas_x"], p["pas_y"]) == (20, 16) for p in places) and _memes(q, "s.qml", r.donnees, "s.lyrx")
    assert len(_rendu(grille(displacement_x=5), "s.qml").classes[0].symbole.couches) == 1


def test_deplacement_de_points_garde_le_rendu_interieur():
    interieur = ('<renderer-v2 type="categorizedSymbol" attr="a"><categories><category value="1" symbol="0" label="un"/>'
                 f'<category value="2" symbol="1" label="deux"/></categories><symbols>{_symbole("marker", *_marqueurs(5))}'
                 f'{_symbole("marker", *_marqueurs(9), nom="1")}</symbols></renderer-v2>')
    q = _qml('type="pointDisplacement" tolerance="3">' + interieur, _symbole("marker", *_marqueurs(3), nom="centerSymbol"))
    r = api.convertir(q, "s.qml", CAT)
    assert any("Déplacement de points" in m for m in _pertes(r))
    assert [k.symbole.couches[0].props["taille"] for k in _rendu(q, "s.qml").classes] == [5, 9]
