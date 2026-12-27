"""Symboles SVG de QGIS (SvgMarker, SVGFill) vers ArcGIS Pro : lecture, témoin quand le SVG manque,
résolveurs de fichiers, ligne de commande et page web. Tous les cas sont inventés."""
from __future__ import annotations

import base64
import io
import json
import sys
import time
import zipfile
from pathlib import Path
from xml.sax.saxutils import quoteattr

import pytest

from lyrx2qlr import api, bibliotheque_svg
from lyrx2qlr.bibliotheque_svg import dans_les_dossiers, en_memoire, noms_manquants
from lyrx2qlr.contribution import preparer
from lyrx2qlr.__main__ import principal
from lyrx2qlr.rapport import Rapport

from conftest import RACINE

# Deux fois plus haut que large : la taille de QGIS (la largeur) n'est pas la hauteur
HAUT = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 20">'
        b'<rect width="10" height="20" fill="param(fill) #000" stroke="param(outline) #000" stroke-width="param(outline-width) 0"/></svg>')
CARRE = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M2 2H8V8H2Z" fill="param(fill) #000"/></svg>'


def _b64(contenu: bytes) -> str:
    return "base64:" + base64.b64encode(contenu).decode()


def _couche(classe: str, props: dict, sous: str = "", extra: str = "") -> str:
    options = "".join(f'<Option type="QString" name="{k}" value={quoteattr(str(v))}/>' for k, v in props.items())
    return f'<layer class="{classe}" enabled="1" pass="0"><Option type="Map">{options}{extra}</Option>{sous}</layer>'


def _qml(genre: str, couches: str) -> bytes:
    types = {"point": ("0", "marker"), "surface": ("2", "fill")}
    code, symbole = types[genre]
    return (f'<qgis version="3.44" ><renderer-v2 type="singleSymbol"><symbols><symbol type="{symbole}" name="0" alpha="1">'
            f'{couches}</symbol></symbols></renderer-v2><layerGeometryType>{code}</layerGeometryType></qgis>').encode()


def _marqueur(nom: str, **props) -> bytes:
    base = {"name": nom, "size": "10", "size_unit": "Point", "color": "200,30,30,255", "outline_color": "0,0,0,255",
            "outline_width": "0", "outline_width_unit": "Point"}
    return _qml("point", _couche("SvgMarker", {**base, **props}))


def _remplissage(nom: str, contour: bool = True, **props) -> bytes:
    base = {"svgFile": nom, "width": "20", "pattern_width_unit": "Point", "color": "20,60,220,255",
            "outline_color": "0,0,0,255", "outline_width": "0", "svg_outline_width_unit": "Point", "angle": "30"}
    sous = ('<symbol type="line" name="@0@0" alpha="1">'
            + _couche("SimpleLine", {"line_color": "0,128,0,255", "line_width": "2", "line_width_unit": "Point"})
            + "</symbol>") if contour else ""
    return _qml("surface", _couche("SVGFill", {**base, **props}, sous))


def _convertir(donnees: bytes, svg=None):
    r = api.convertir(donnees, "a.qml", svg=svg)
    assert r.reussi, r.erreur
    cim = json.loads(r.donnees)
    rendu = cim["layerDefinitions"][0]["renderer"]
    return rendu["symbol"]["symbol"]["symbolLayers"], r.rapport


def _messages(rapport: Rapport, niveau: str) -> list[str]:
    return [e.message for e in rapport.entrees if e.niveau == niveau]


# -- marqueurs -------------------------------------------------------------------------------------------
def test_marqueur_integre_dessine_a_la_bonne_taille():
    couches, rapport = _convertir(_marqueur(_b64(HAUT), angle="15"))
    (m,) = couches
    assert m["type"] == "CIMVectorMarker" and m["size"] == 20  # largeur 10 pt, hauteur 20 pt
    assert m["rotation"] == 345
    # sans angle : avec un angle, QGIS tourne aussi le décalage (voir test_dessins.py)
    (d,), _ = _convertir(_marqueur(_b64(HAUT), offset="3,4", offset_unit="Point"))
    assert (d["offsetX"], d["offsetY"]) == (3, -4)
    remplissage = next(c for c in m["markerGraphics"][0]["symbol"]["symbolLayers"] if c["type"] == "CIMSolidFill")
    assert remplissage["color"]["values"] == [200, 30, 30, 100]
    assert not _messages(rapport, "perte")


def test_marqueur_nomme_trouve_par_le_resolveur_une_seule_fois():
    demandes = []

    def resolveur(nom):
        demandes.append(nom)
        return CARRE

    xml = _marqueur("dossier/carre.svg")
    xml = xml.replace(b"</symbol></symbols>", _couche("SvgMarker", {"name": "dossier/carre.svg", "size": "4", "size_unit": "Point"}).encode()
                      + b"</symbol></symbols>")
    couches, rapport = _convertir(xml, resolveur)
    assert [c["type"] for c in couches] == ["CIMVectorMarker"] * 2 and demandes == ["dossier/carre.svg"]
    assert not _messages(rapport, "perte")


@pytest.mark.parametrize("nom, mot", [
    (r"C:\Users\personne\secret\absent.svg", "introuvable"),
    ("dossier/absent.svg", "introuvable"),
    ("http://exemple.test/dossier/absent.svg?jeton=abc", "adresse web"),
    (r"\\serveur\partage\absent.svg", "introuvable"),
])
def test_svg_absent_temoin_et_perte_sans_le_chemin(nom, mot):
    def resolveur(n):
        assert "://" not in n and not n.startswith("\\\\"), "jamais demandé au résolveur"
        return None

    couches, rapport = _convertir(_marqueur(nom), resolveur)
    (m,) = couches
    assert m["type"] == "CIMVectorMarker" and m["size"] == 10  # cercle témoin
    (perte,) = _messages(rapport, "perte")
    assert "« absent.svg »" in perte and mot in perte
    for interdit in ("secret", "serveur", "jeton", "dossier", "exemple.test"):
        assert interdit not in rapport.en_texte() and interdit not in rapport.en_texte("en")
    assert "not found" in rapport.en_texte("en") or "never opened" in rapport.en_texte("en")


def test_temoin_blanc_reste_visible():
    couches, _ = _convertir(_marqueur("absent.svg", color="255,255,255,255"))
    types = [c["type"] for c in couches[0]["markerGraphics"][0]["symbol"]["symbolLayers"]]
    assert "CIMSolidStroke" in types


def test_svg_sans_dessin_et_svg_refuse():
    texte = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><text>a</text></svg>'
    _, rapport = _convertir(_marqueur(_b64(texte)))
    pertes = _messages(rapport, "perte")
    assert any("texte du SVG" in m for m in pertes) and any("sans aucun dessin" in m for m in pertes)
    bombe = b'<!DOCTYPE svg [<!ENTITY a "b">]><svg/>'
    _, rapport = _convertir(_marqueur(_b64(bombe)))
    assert any("XML refusé" in m for m in _messages(rapport, "perte"))
    _, rapport = _convertir(_marqueur("gros.svg"), lambda n: b" " * (bibliotheque_svg.TAILLE_MAX + 1))
    assert any("plus de 1 Mo" in m for m in _messages(rapport, "perte"))


@pytest.mark.parametrize("contenu", [
    b"pas du xml", b"<svg", b'<?xml version="1.0" encoding="inconnu"?><svg/>', b"<a/>",
    b'<svg viewBox="0 0 10 10"><path d="M0 0L1e300 5Z"/></svg>',
    b'<svg viewBox="0 0 10 10"><path d="M0 0A1e200 1e-200 0 0 1 5 5Z"/></svg>',
    b"<svg>" + b"<g>" * 2000 + b"</g>" * 2000 + b"</svg>",
    b'<svg viewBox="0 0 10 10"><g id="a"><use href="#a"/></g></svg>',
    b'<svg viewBox="0 0 10 10"><path d="M0 0' + b"L1 1" * 30_000 + b'"/></svg>',
])
def test_svg_hostile_ne_bloque_rien(contenu):
    debut = time.perf_counter()
    for donnees in (_marqueur(_b64(contenu)), _remplissage(_b64(contenu))):
        _, rapport = _convertir(donnees)
        assert not any("Conversion impossible" in m for m in _messages(rapport, "perte"))
    assert time.perf_counter() - debut < 5


def test_plafond_de_points_par_fichier():
    # 5 000 segments : environ 40 usages avant d'atteindre 200 000 points
    zigzag = "M0 0" + "".join(f"L{i % 90} {(i * 7) % 90}" for i in range(5000))
    gros = f'<svg viewBox="0 0 90 90"><path d="{zigzag}" fill="none" stroke="red"/></svg>'.encode()
    couche = _couche("SvgMarker", {"name": "gros.svg", "size": "10", "size_unit": "Point"})
    couches, rapport = _convertir(_qml("point", couche * 60), lambda n: gros)
    assert sum(len(c["markerGraphics"][0]["geometry"].get("paths", [[]])[0]) for c in couches) <= 200_000 + 60 * 40
    assert any("200 000 points" in m for m in _messages(rapport, "perte"))


def test_taille_definie_par_les_donnees_suit_le_dessin():
    dd = ('<data_defined_properties><Option type="Map"><Option name="name" type="QString" value=""/>'
          '<Option name="properties" type="Map"><Option name="size" type="Map"><Option name="active" type="bool" value="true"/>'
          '<Option name="expression" type="QString" value="&quot;T&quot;"/><Option name="type" type="int" value="3"/>'
          '</Option></Option><Option name="type" type="QString" value="collection"/></Option></data_defined_properties>')
    xml = _marqueur(_b64(HAUT)).replace(b"</Option></layer>", b"</Option>" + dd.encode() + b"</layer>")
    r = api.convertir(xml, "a.qml")
    assert b"* 2" in r.donnees and b'"Size"' in r.donnees


# -- remplissages ----------------------------------------------------------------------------------------
def test_remplissage_en_grille_avec_contour_au_dessus():
    couches, rapport = _convertir(_remplissage(_b64(HAUT)))
    contour, motif = couches  # CIM : la première couche est au-dessus
    assert contour["type"] == "CIMSolidStroke" and contour["width"] == 2
    grille = motif["markerPlacement"]
    assert grille["type"] == "CIMMarkerPlacementInsidePolygon"
    assert (grille["stepX"], grille["stepY"], grille["gridAngle"]) == (20, 40, 330)
    assert motif["size"] == 40 and motif["rotation"] == 330
    assert not _messages(rapport, "perte") and any("grille" in m for m in _messages(rapport, "info"))


def test_remplissage_sans_svg_garde_le_contour():
    couches, rapport = _convertir(_remplissage("motifs/absent.svg", angle="0"))
    contour, semis = couches
    assert contour["type"] == "CIMSolidStroke"
    assert semis["size"] == 2.5 and semis["markerPlacement"]["stepX"] == 20
    (perte,) = _messages(rapport, "perte")
    assert "« absent.svg »" in perte and "semis de points" in perte


def test_semis_temoin_visible_meme_pour_un_grand_carreau():
    couches, _ = _convertir(_remplissage("absent.svg", contour=False, width="140"))
    assert couches[0]["markerPlacement"]["stepX"] == 24 and couches[0]["size"] == 4


def test_remplissage_ancien_format_hexadecimal_et_largeur_nulle():
    couches, rapport = _convertir(_remplissage("", contour=False, data=CARRE.hex()))
    assert [c["type"] for c in couches] == ["CIMVectorMarker"] and not _messages(rapport, "perte")
    couches, rapport = _convertir(_remplissage(_b64(CARRE), width="0"))
    assert [c["type"] for c in couches] == ["CIMSolidStroke"]
    assert any("largeur nulle" in m for m in _messages(rapport, "perte"))


# -- résolveurs ------------------------------------------------------------------------------------------
def test_resolveur_de_dossiers(tmp_path):
    dossier = tmp_path / "autorise"
    (dossier / "sous").mkdir(parents=True)
    (dossier / "sous" / "a.svg").write_bytes(b"A")
    (dossier / "b.svg").write_bytes(b"B")
    (dossier / "c.txt").write_bytes(b"C")
    (tmp_path / "dehors.svg").write_bytes(b"D")
    (dossier / "gros.svg").write_bytes(b" " * (bibliotheque_svg.TAILLE_MAX + 10))
    chercher = bibliotheque_svg.dans_les_dossiers([dossier])
    assert chercher("sous/a.svg") == b"A" and chercher(r"sous\a.svg") == b"A"
    assert chercher("ailleurs/b.svg") == b"B"  # le seul nom
    assert chercher(str(dossier / "sous" / "a.svg")) == b"A"  # chemin absolu sous le dossier autorisé
    assert chercher(str(tmp_path / "dehors.svg")) is None
    assert chercher("../dehors.svg") is None and chercher("sous/../../dehors.svg") is None
    assert chercher("c.txt") is None and chercher("b.svg:flux") is None
    assert len(chercher("gros.svg")) == bibliotheque_svg.TAILLE_MAX + 1
    for distant in (r"\\serveur\p\b.svg", "//serveur/p/b.svg", "http://x/b.svg", "file:///c:/b.svg"):
        assert chercher(distant) is None


def test_resolveur_en_memoire_et_a_la_suite():
    memoire = bibliotheque_svg.en_memoire({"Arbre.SVG": b"A"})
    assert memoire("gps/arbre.svg") == b"A" and memoire("http://x/arbre.svg") is None
    assert bibliotheque_svg.a_la_suite(None, None) is None
    assert bibliotheque_svg.a_la_suite(lambda n: None, memoire)("arbre.svg") == b"A"


# -- ligne de commande et page web ------------------------------------------------------------------------
def test_svg_a_cote_du_fichier_et_option_svg(tmp_path, capsys):
    (tmp_path / "entree").mkdir()
    (tmp_path / "biblio").mkdir()
    (tmp_path / "entree" / "a.qml").write_bytes(_marqueur("x/a_cote.svg"))
    (tmp_path / "entree" / "a_cote.svg").write_bytes(CARRE)
    (tmp_path / "entree" / "b.qml").write_bytes(_marqueur("loin.svg"))
    (tmp_path / "biblio" / "loin.svg").write_bytes(CARRE)
    assert principal([str(tmp_path / "entree"), "-o", str(tmp_path / "s")]) == 0
    assert "loin.svg" in capsys.readouterr().out
    assert principal([str(tmp_path / "entree"), "-o", str(tmp_path / "s"), "--svg", str(tmp_path / "biblio")]) == 0
    assert "introuvable" not in capsys.readouterr().out
    assert principal([str(tmp_path / "entree"), "--svg", str(tmp_path / "rien")]) == 2


def test_passerelle_de_la_page_svg_deposes(monkeypatch):
    monkeypatch.syspath_prepend(str(RACINE / "web"))
    sys.modules.pop("passerelle", None)
    import passerelle
    qml = _marqueur("dossier/Arbre.svg")
    _, texte, donnees = passerelle.convertir([["a.qml", qml]])
    assert json.loads(texte)[0]["svg_manquants"] == ["Arbre.svg"]
    archive, texte, donnees = passerelle.convertir([["a.qml", qml], ["arbre.svg", CARRE]])
    (r,) = json.loads(texte)  # le .svg déposé n'est pas un fichier converti
    assert r["entree"] == "a.qml" and r["svg_manquants"] == [] and len(donnees) == 1
    assert b"arbre" not in archive.lower() or b".svg" not in archive.lower()


# -- fichier produit par QGIS lui-même --------------------------------------------------------------------
def test_couches_svg_ecrites_par_qgis(qgis_app, tmp_path):
    """Les noms d'options sont ceux que QGIS écrit : un fichier exporté par QGIS est lu en entier."""
    from qgis.core import (QgsLayerDefinition, QgsPathResolver, QgsProject, QgsReadWriteContext, QgsSVGFillSymbolLayer,
                           QgsSvgMarkerSymbolLayer, QgsVectorLayer)
    from qgis.PyQt.QtXml import QDomDocument
    chemin = tmp_path / "forme.svg"
    chemin.write_bytes(CARRE)
    for geometrie, couche_symbole in (("Point", QgsSvgMarkerSymbolLayer(chemin.as_posix(), 6)),
                                      ("Polygon", QgsSVGFillSymbolLayer(chemin.as_posix(), 8))):
        projet = QgsProject()
        couche = QgsVectorLayer(f"{geometrie}?crs=EPSG:2056", "essai", "memory")
        couche.renderer().symbol().changeSymbolLayer(0, couche_symbole)
        projet.addMapLayer(couche)
        document = QDomDocument("qgis-layer-definition")
        contexte = QgsReadWriteContext()
        contexte.setPathResolver(QgsPathResolver())
        ok, erreur = QgsLayerDefinition.exportLayerDefinition(document, [projet.layerTreeRoot().findLayer(couche.id())], contexte)
        assert ok, erreur
        r = api.convertir(bytes(document.toByteArray()), "essai.qlr", svg=bibliotheque_svg.dans_les_dossiers([tmp_path]))
        assert r.reussi and b"CIMVectorMarker" in r.donnees, r.rapport.en_texte()
        assert all("source temporaire" in m.lower() for m in _messages(r.rapport, "perte")), r.rapport.en_texte()
        assert all("source" in m.lower() for m in _messages(r.rapport, "avertissement")), r.rapport.en_texte()


# -- chemins réseau et absolus : seul le nom du fichier est cherché --------------------------------------
@pytest.mark.parametrize("chemin", [r"\\serveur\partage\formes\carre.svg", "//serveur/partage/carre.svg",
                                    r"C:\Users\quelquun\formes\carre.svg", "/home/quelquun/carre.svg"])
def test_chemin_reseau_ou_absolu_retrouve_par_le_nom_depose(chemin):
    couches, rapport = _convertir(_marqueur(chemin), svg=en_memoire({"carre.svg": CARRE}))
    assert couches[0]["type"] == "CIMVectorMarker"
    assert not _messages(rapport, "perte")


def test_chemin_reseau_jamais_transmis_au_resolveur_et_redemande():
    demandes = []

    def resolveur(nom):
        demandes.append(nom)

    _, rapport = _convertir(_marqueur(r"\\serveur\partage\carre.svg"), svg=resolveur)
    assert demandes == ["carre.svg"]
    assert noms_manquants(rapport) == ["carre.svg"]
    assert "serveur" not in rapport.en_texte()


def test_dossier_autorise_sert_le_fichier_d_un_chemin_reseau(tmp_path):
    (tmp_path / "carre.svg").write_bytes(CARRE)
    couches, _ = _convertir(_marqueur(r"\\serveur\partage\carre.svg"), svg=dans_les_dossiers([tmp_path]))
    assert couches[0]["type"] == "CIMVectorMarker"


def test_adresse_web_jamais_cherchee_et_conseil_adapte():
    _, rapport = _convertir(_marqueur("https://exemple.invalid/carre.svg"), svg=en_memoire({"carre.svg": CARRE}))
    (perte,) = [e for e in rapport.entrees if e.niveau == "perte"]
    assert "adresse web" in perte.message and "déposer" not in perte.conseil


def test_resolveur_en_panne_n_arrete_pas_la_conversion():
    def resolveur(nom):
        raise KeyError(nom)

    couches, rapport = _convertir(_marqueur("carre.svg"), svg=resolveur)
    assert couches  # le témoin est là
    assert noms_manquants(rapport) == ["carre.svg"]


def test_marqueur_de_taille_nulle_ni_dessine_ni_grossi():
    couches, rapport = _convertir(_marqueur(_b64(CARRE), size="0"))
    assert not [c for c in couches if c.get("enable", True) and c["type"] == "CIMVectorMarker"]
    assert any("taille nulle" in m for m in _messages(rapport, "info"))


# -- effets de dessin de QGIS ------------------------------------------------------------------------------
def _effet(xml_couche, *sous, actif="1"):
    contenu = "".join(
        f'<effect type="{t}"><Option type="Map">' + "".join(
            f'<Option type="QString" name="{k}" value="{v}"/>' for k, v in p.items()) + "</Option></effect>"
        for t, p in sous)
    return xml_couche.replace("</layer>", f'<effect type="effectStack" enabled="{actif}">{contenu}</effect></layer>', 1)


_SOURCE = ("drawSource", {"enabled": "1", "opacity": "1", "blend_mode": "0"})
_OMBRE = ("dropShadow", {"enabled": "1", "opacity": "1"})


@pytest.mark.parametrize("classe, props", [("SimpleMarker", {"name": "circle", "size": "3"}),
                                           ("SvgMarker", {"name": "carre.svg", "size": "3"})])
def test_effet_actif_annonce_en_perte(classe, props):
    xml = _qml("point", _effet(_couche(classe, props), _OMBRE, _SOURCE))
    _, rapport = _convertir(xml, svg=en_memoire({"carre.svg": CARRE}))
    assert [m for m in _messages(rapport, "perte") if "ombre portée" in m]
    en = [e["message"] for e in rapport.entrees_en("en")]
    assert "QGIS effect not converted on this symbol layer: drop shadow." in en


@pytest.mark.parametrize("sous, actif", [((_OMBRE, _SOURCE), "0"), ((_SOURCE,), "1"),
                                         ((("dropShadow", {"enabled": "0"}), _SOURCE), "1"),
                                         ((("outerGlow", {"enabled": "1", "opacity": "0"}), _SOURCE), "1")])
def test_effet_inactif_ou_invisible_sans_message(sous, actif):
    xml = _qml("point", _effet(_couche("SimpleMarker", {"name": "circle", "size": "3"}), *sous, actif=actif))
    _, rapport = _convertir(xml)
    assert not [m for m in _messages(rapport, "perte") if "Effet" in m]


def test_colis_de_contribution_nomme_les_svg_absents():
    xml = _marqueur("formes/carre.svg")
    colis, apercu = preparer({"type": "a_corriger", "commentaire": "symbole"}, [("style.qml", xml)])
    assert apercu["conversion"]["svg_manquants"] == ["carre.svg"]
    assert not [n for n in zipfile.ZipFile(io.BytesIO(colis)).namelist() if n.endswith(".svg")]
