"""Rien n'est produit : le message dit ce qui s'est passé et quoi faire, en français et en anglais."""
import pytest

from lyrx2qlr import api, echecs
from lyrx2qlr.__main__ import principal
from lyrx2qlr.traduction import traduire

CAS = [
    (b"PK\x03\x04reste", "a.zip", echecs.ARCHIVE),
    (b"PK\x03\x04reste", "a.lyrx", echecs.ARCHIVE),
    (b"\x00\x01", "a.lyr", echecs.LYR),
    (b"x", "a.stylx", echecs.FORMAT),
    (b"  ", "a.qml", echecs.VIDE),
    (b'{"type": "CIMLayerDocu', "a.lyrx", echecs.ILLISIBLE_LYRX),
    (b"<qlr><maplayers>", "a.qlr", echecs.ILLISIBLE_QGIS),
    (b'{"type": "CIMLayerDocument", "layerDefinitions": [{"type": "CIMSceneServiceLayer", "name": "r"}]}', "a.lyrx",
     echecs.SANS_COUCHE_LYRX),
    (b"<qlr><maplayers/></qlr>", "a.qlr", echecs.SANS_COUCHE_QGIS),
]


@pytest.mark.parametrize("donnees,nom,phrase", CAS)
def test_message_d_echec(donnees, nom, phrase):
    r = api.convertir(donnees, nom)
    assert not r.reussi and r.erreur == phrase and phrase in r.rapport.en_texte()
    anglais = traduire(phrase, "en")
    assert anglais != phrase and anglais in r.rapport.en_texte("en")


def test_ligne_de_commande_dit_pourquoi(tmp_path, capsys):
    archive = tmp_path / "symboles.zip"
    archive.write_bytes(b"PK\x03\x04")
    assert principal([str(archive), "-l", "en"]) == 1
    assert "extract it" in capsys.readouterr().err
