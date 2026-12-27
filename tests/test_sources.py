"""Sources : couches de requête, services d'entités, bases de fichier, points XY, secrets (données inventées)."""
import json

import pytest

from lyrx2qlr import adresses, api, json_indente, sources
from lyrx2qlr.modele import Couche, Source
from lyrx2qlr.rapport import Rapport

PG = ("SERVER=serveur.exemple;INSTANCE=sde:postgresql:serveur.exemple;DBCLIENT=postgresql;"
      "DB_CONNECTION_PROPERTIES=serveur.exemple;DATABASE=base;USER=lecteur;ENCRYPTED_PASSWORD=00ff;AUTHENTICATION_MODE=DBMS")
COMPLEXE = "select a.gid, a.geom, count(*) as n from sig.bornes a join sig.releves r on r.id = a.gid group by a.gid, a.geom"


def _requete(sql, fabrique="SDE", chaine=PG, **autres):
    return {"type": "CIMSqlQueryDataConnection", "workspaceFactory": fabrique, "workspaceConnectionString": chaine,
            "dataset": "base.lecteur.%couche", "sqlQuery": sql, "oIDFields": "gid", "srid": "2056",
            "queryFields": [{"name": "geom", "type": "esriFieldTypeGeometry"}], **autres}


def _standard(fabrique, chaine, jeu):
    return {"type": "CIMStandardDataConnection", "workspaceFactory": fabrique, "workspaceConnectionString": chaine, "dataset": jeu}


def _aller(catalogue, dc):
    """Source lue d'un .lyrx, écrite pour QGIS, relue, réécrite pour ArcGIS et relue encore."""
    rapport = Rapport()
    source, filtre = sources.lire_lyrx(catalogue, rapport, dc, "c")
    couche = Couche(nom="c", geometrie="point", source=source, filtre=filtre)
    fournisseur, adresse = sources.ecrire_qgis(catalogue, Rapport(), couche, "c")
    relue, filtre2 = sources.lire_qgis(catalogue, Rapport(), adresse, fournisseur, "c")
    couche2 = Couche(nom="c", geometrie="point", source=relue, filtre=filtre2)
    dc2 = sources.ecrire_lyrx(catalogue, Rapport(), couche2, "c")
    retour, filtre3 = sources.lire_lyrx(catalogue, Rapport(), dc2, "c")
    return source, filtre, adresse, relue, filtre2, retour, filtre3, rapport


def test_requete_simple_devient_table_et_filtre(catalogue):
    s, filtre, adresse, relue, filtre2, retour, _, _ = _aller(catalogue, _requete("select gid,geom from sig.bornes where etat = 'posé'"))
    assert s.requete is None and s.jeu == "sig.bornes" and filtre == "etat = 'posé'"
    assert 'table="sig"."bornes" (geom)' in adresse and "key='gid'" in adresse and "srid=2056" in adresse
    assert "password" not in adresse.lower() and "00ff" not in adresse
    assert relue.jeu == s.jeu and filtre2 == filtre and retour.jeu == s.jeu


def test_requete_complexe_gardee_des_deux_cotes(catalogue):
    s, filtre, adresse, relue, _, retour, filtre3, _ = _aller(catalogue, _requete(COMPLEXE))
    assert s.requete == COMPLEXE and filtre is None
    assert relue.requete == COMPLEXE and retour.requete == COMPLEXE and filtre3 is None
    for x in (relue, retour):
        assert (x.connexion["cle"], x.connexion["colonne_geometrie"], x.connexion["srid"]) == ("gid", "geom", "2056")


@pytest.mark.parametrize("fichier,pivot", [("donnees.gpkg", "geopackage"), ("donnees.sqlite", "sqlite")])
def test_requete_sur_un_fichier(catalogue, fichier, pivot):
    dc = _requete("select * from main.bornes union select * from main.anciennes", "Sql", f"DATABASE=..\\d\\{fichier};AUTHENTICATION_MODE=OSA")
    s, _, adresse, relue, _, retour, _, _ = _aller(catalogue, dc)
    assert s.type == pivot and adresse == f"../d/{fichier}|layername=bornes|subset=" + dc["sqlQuery"]
    assert relue.requete == retour.requete == dc["sqlQuery"]


def test_requete_sql_server_complexe_reste_une_perte(catalogue):
    rapport = Rapport()
    chaine = PG.replace("postgresql", "sqlserver")
    s, _ = sources.lire_lyrx(catalogue, rapport, _requete(COMPLEXE, chaine=chaine), "c")
    assert s.a_reconnecter and rapport.compter("perte") == 1


def test_requete_avec_mot_de_passe_non_gardee(catalogue):
    rapport = Rapport()
    sql = "select * from dblink('host=x password=secret123', 'select 1') as t(a int)"
    s, _ = sources.lire_lyrx(catalogue, rapport, _requete(sql), "c")
    assert s.a_reconnecter and s.requete is None and "secret123" not in rapport.en_texte()


def test_service_entites_sans_jeton(catalogue):
    dc = _standard("FeatureService", "URL=https://moi:secret123@serveur-exemple/rest/services/x/FeatureServer?token=abc999", "3")
    s, _, adresse, relue, _, retour, _, rapport = _aller(catalogue, dc)
    assert adresse == "url='https://serveur-exemple/rest/services/x/FeatureServer/3'"
    assert relue.connexion == retour.connexion == s.connexion
    assert "secret123" not in rapport.en_texte() and "abc999" not in rapport.en_texte()


def test_service_qgis_identifiants_retires_et_filtre(catalogue):
    adresse = ("authcfg=a1b2c3d crs='EPSG:2056' filter='etat = \\'pose\\'' password='secret123' username='moi' "
               "url='https://serveur-exemple/x/FeatureServer/0?token=abc999&f=json'")
    s, filtre = sources.lire_qgis(catalogue, Rapport(), adresse, "arcgisfeatureserver", "c")
    assert s.connexion == {"url": "https://serveur-exemple/x/FeatureServer", "couche": "0"} and filtre == "etat = 'pose'"
    assert "secret123" not in s.chemin_qgis and "abc999" not in s.chemin_qgis


def test_points_xy(catalogue):
    dc = {"type": "CIMXYEventDataConnection", "xFieldName": "est", "yFieldName": "nord", "spatialReference": {"wkid": 2056},
          "xYEventTableDataConnection": _standard("DelimitedTextFile", "DATABASE=C:\\données d'essai", "points.csv")}
    s, _, adresse, relue, _, retour, _, _ = _aller(catalogue, dc)
    assert adresse.startswith("file:///C:/donn%C3%A9es%20d%27essai/points.csv?type=csv&")
    assert "xField=est&yField=nord&crs=EPSG:2056" in adresse
    for x in (relue, retour):
        assert (x.type, x.dossier, x.jeu, x.connexion) == ("texte", "C:/données d'essai", "points.csv", s.connexion)


def test_texte_delimite_au_point_virgule_annonce(catalogue):
    rapport = Rapport()
    s, _ = sources.lire_qgis(catalogue, rapport, "file:./p.csv?type=csv&delimiter=;&xField=x&yField=y", "delimitedtext", "c")
    assert s.a_reconnecter and rapport.compter("perte") == 1


def test_sqlite_en_memoire_et_base_mobile(catalogue):
    r = Rapport()
    assert sources.lire_lyrx(catalogue, r, _standard("SQLite", "DATABASE=a.gpkg", "bornes"), "c")[0].type == "geopackage"
    assert sources.lire_lyrx(catalogue, r, _standard("SQLite", "DATABASE=a.sqlite", "main.bornes"), "c")[0].jeu == "bornes"
    assert r.compter("perte") == 0
    for dc in (_standard("InMemoryDB", "INSTANCE_ID=GPProMemoryWorkspace", "tmp"), _standard("SQLite", "DATABASE=a.geodatabase", "b")):
        r = Rapport()
        assert sources.lire_lyrx(catalogue, r, dc, "c")[0].a_reconnecter and r.compter("perte") == 1


def test_jointure_lit_la_table_principale_et_annonce_la_perte(catalogue):
    r = Rapport()
    dc = {"type": "CIMRelQueryTableDataConnection", "sourceTable": _standard("Shapefile", "DATABASE=..\\d", "bornes.shp"),
          "destinationTable": _standard("Shapefile", "DATABASE=..\\e", "autre.shp")}
    s, _ = sources.lire_lyrx(catalogue, r, dc, "c")
    assert (s.type, s.dossier, s.jeu) == ("shapefile", "../d", "bornes") and r.compter("perte") == 1


@pytest.mark.parametrize("adresse,type_,jeu", [
    ("./a/bornes.shp|layerid=0", "shapefile", "bornes"),
    ("./a/bornes.shp|layername=bornes", "shapefile", "bornes"),
    ("./a.gpkg|layername=b|geometrytype=Point|uniqueGeometryType=yes", "geopackage", "b"),
    ("./a.sqlite|layername=b", "sqlite", "b"),
])
def test_adresses_ogr_reconnues(catalogue, adresse, type_, jeu):
    s, _ = sources.lire_qgis(catalogue, Rapport(), adresse, "ogr", "c")
    assert (s.type, s.jeu, s.a_reconnecter) == (type_, jeu, False)


@pytest.mark.parametrize("adresse,fournisseur", [
    ("/vsizip/./x.zip/bornes.shp", "ogr"), ("./x.geojson", "ogr"), ("memory?geometry=Point", "memory"),
    ("https://moi:secret123@serveur-exemple/a.shp", "ogr"), ("PG:host=h password=secret123", "ogr"),
])
def test_sources_non_reliables_annoncees(catalogue, adresse, fournisseur):
    r = Rapport()
    s, _ = sources.lire_qgis(catalogue, r, adresse, fournisseur, "c")
    assert s.a_reconnecter and r.compter("perte") == 1 and "secret123" not in r.en_texte() + s.chemin_qgis


def test_spatialite(catalogue):
    s, filtre = sources.lire_qgis(catalogue, Rapport(), "dbname='./db/a.sqlite' table=\"communes\" (geom) sql=code='16'", "spatialite", "c")
    assert (s.type, s.dossier, s.jeu, filtre) == ("sqlite", "./db/a.sqlite", "communes", "code='16'")


def test_secret_d_une_adresse_gdal(catalogue):
    assert adresses.nettoyer_source(catalogue, "OCI:moi/secret@base", "ogr") == ("OCI:base", [])
    assert adresses.nettoyer_source(catalogue, "MSSQL:server=h;uid=u;pwd=x;database=b", "ogr")[0] == "MSSQL:server=h;uid=u;database=b"


def test_dossier_relatif_stable(catalogue):
    for adresse in ("./../d/bornes.shp", "../d/bornes.shp|layerid=0"):
        assert sources.lire_qgis(catalogue, Rapport(), adresse, "ogr", "c")[0].dossier == "../d"


def test_json_indente_identique_a_json():
    objet = {"a": [], "b": {}, "é \"x\"\n": [1, 2.5, -0.0, 1e-07, True, False, None, float("nan"), float("inf")],
             "c": [{"d": {"e": [[1, [2, "t\\u"]], {}]}}, "\u2028\x00"], 3: {1.5: [None], True: "x", None: []}, "f": (1, (2,))}
    assert json_indente.ecrire(objet) == json.dumps(objet, ensure_ascii=False, indent=2)
    for simple in (1, "a", [], {}, None):
        assert json_indente.ecrire(simple) == json.dumps(simple, indent=2)
