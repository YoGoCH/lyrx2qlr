"""Lecture prudente des .qlr / .qml : les déclarations d'entités (attaques XML) sont refusées."""
from __future__ import annotations

import pytest

from conftest import EXEMPLES_QLR, avec_exemples_reels
from lyrx2qlr import api, xml_sur

MILLIARD_DE_RIRES = b"""<?xml version="1.0"?>
<!DOCTYPE qlr [
  <!ENTITY rire "ha">
  <!ENTITY rires "&rire;&rire;&rire;&rire;&rire;&rire;&rire;&rire;&rire;&rire;">
]>
<qlr><layer-tree-group name="&rires;"/></qlr>"""

ENTITE_EXTERNE = b"""<?xml version="1.0"?>
<!DOCTYPE qlr [<!ENTITY fichier SYSTEM "file:///etc/passwd">]>
<qlr><layer-tree-group name="&fichier;"/></qlr>"""


@pytest.mark.parametrize("donnees", [MILLIARD_DE_RIRES, ENTITE_EXTERNE,
                                     MILLIARD_DE_RIRES.decode().encode("utf-16")])
def test_declarations_refusees(donnees):
    with pytest.raises(xml_sur.XmlRefuse):
        xml_sur.lire(donnees)


def test_doctype_simple_accepte():
    racine = xml_sur.lire(b"<!DOCTYPE qgis-layer-definition>\n<qlr><layers/></qlr>")
    assert racine.tag == "qlr"
    racine = xml_sur.lire(b"<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>\n<qgis version='3.40'/>")
    assert racine.get("version") == "3.40"


def test_texte_dans_un_commentaire_apres_la_racine_accepte():
    assert xml_sur.lire(b"<qlr><!-- <!ENTITY x 'y'> --></qlr>").tag == "qlr"


def test_convertir_ne_leve_pas():
    r = api.convertir(MILLIARD_DE_RIRES, "piege.qlr")
    assert not r.reussi and "entités" in r.erreur


@avec_exemples_reels
@pytest.mark.parametrize("chemin", EXEMPLES_QLR, ids=lambda p: p.name)
def test_exemples_reels_acceptes(chemin):
    xml_sur.verifier(chemin.read_bytes())


def test_chaque_import_xml_du_coeur_est_marque_pour_bandit():
    """plugins.qgis.org bloque l'extension si Bandit trouve un import de xml.etree non marqué (B405) :
    arrivé avec dynamiques.py en v1.13.0. Toute lecture passe par xml_sur.lire()."""
    import re
    from pathlib import Path
    paquet = Path(__file__).resolve().parents[1] / "src" / "lyrx2qlr"
    fautifs = []
    for f in sorted(paquet.rglob("*.py")):
        for n, ligne in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.match(r"\s*(import xml\.|from xml\.)", ligne) and "# nosec B405" not in ligne:
                fautifs.append(f"{f.name}:{n}")
            if re.search(r"\bET\.(parse|fromstring|XML|iterparse)\(", ligne) and "# nosec B314" not in ligne:
                fautifs.append(f"{f.name}:{n} (lecture hors de xml_sur)")
    assert fautifs == []
