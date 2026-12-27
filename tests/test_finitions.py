"""Finitions de la v1.15 : filtres et secrets, valeurs NULL, règles ELSE, durées (données inventées)."""
import json
import time

import pytest

from lyrx2qlr import adresses, api, regles, requetes, sources, syntaxe
from lyrx2qlr.expressions import Traducteur
from lyrx2qlr.proprietes import Convertisseur
from lyrx2qlr.rapport import Rapport
from lyrx2qlr import raster, services

S = "SECRET9"


# == filtres et requêtes jamais modifiés ========================================
@pytest.mark.parametrize("adresse,fournisseur,filtre", [
    ("./x.shp|subset=token = 5 AND x = 1", "ogr", "token = 5 AND x = 1"),
    ("./x.shp|subset=secret = 'oui' AND x = 1", "ogr", "secret = 'oui' AND x = 1"),
    ("dbname='b' host=h user='u' password='SECRET9' table=\"s\".\"t\" (geom) sql=pwd = 5 AND x = 1", "postgres", "pwd = 5 AND x = 1"),
    ("dbname='./a.sqlite' table=\"t\" (geom) sql=password='a'", "spatialite", "password='a'"),
    ("file:./p.csv?type=csv&xField=x&yField=y&subset=%22token%22%20%3D%205", "delimitedtext", '"token" = 5'),
])
def test_filtre_jamais_modifie(catalogue, adresse, fournisseur, filtre):
    r = Rapport()
    s, lu = sources.lire_qgis(catalogue, r, adresse, fournisseur, "c")
    assert lu == filtre and not s.a_reconnecter and r.compter("perte") == 0
    assert S not in s.chemin_qgis


def test_requete_sur_un_champ_password_gardee(catalogue):
    sql = "select id, geom from t where password = 'a' union select id, geom from u"
    s, _ = sources.lire_qgis(catalogue, Rapport(), f"dbname='b' host=h password=SEC\\ RET9 table=\"({sql})\" (geom) key='id' sql=", "postgres", "c")
    assert s.requete == sql and "RET9" not in s.chemin_qgis and "SEC" not in s.chemin_qgis
    dc = {"type": "CIMSqlQueryDataConnection", "workspaceConnectionString": "DATABASE=a.gpkg", "workspaceFactory": "Sql", "sqlQuery": sql}
    assert sources.lire_lyrx(catalogue, Rapport(), dc, "c")[0].requete == sql


@pytest.mark.parametrize("adresse,fournisseur", [
    ("dbname='b' host=h table=\"(select * from dblink('host=h password=SECRET9','select 1') as t)\" (geom) key='id' sql=", "postgres"),
    ("dbname='b' host=h table=\"s\".\"t\" (geom) sql=id in (select id from dblink('host=h password=SECRET9','x') as t(id int))", "postgres"),
    ("./a.gpkg|subset=select * from t where x = 'https://u:SECRET9@h/'", "ogr"),
])
def test_requete_avec_un_vrai_secret_est_une_perte(catalogue, adresse, fournisseur):
    r = Rapport()
    s, filtre = sources.lire_qgis(catalogue, r, adresse, fournisseur, "c")
    assert s.a_reconnecter and filtre is None and not s.requete and r.compter("perte") == 1
    assert S not in repr(s) + r.en_texte()


# == adresses ====================================================================
@pytest.mark.parametrize("brute,propre", [
    ("https://u:SECRET9@h/w?map=a&client_secret=SECRET9&b=1", "https://h/w?map=a&b=1"),
    ("https://h/w?appid=SECRET9&map=a", "https://h/w?map=a"),
    ("https://h/w?map=a;token=SECRET9;b=1", "https://h/w?map=a;b=1"),
    ("https://h/w;token=SECRET9", "https://h/w"),
    ("https://h/w#token=SECRET9", "https://h/w"),
    ("https://h/w?ticket=SECRET9", "https://h/w?"),
    ("https://h/w?u=https%3A%2F%2Fx%2F%3Fapikey2%3DSECRET9", "https://h/w?u=https%3A%2F%2Fx%2F%3F"),
    ("https://u:a/SECRET9@h/w", "https://h/w"),
    ("https://h:8080/a@b/w?map=c", "https://h:8080/a@b/w?map=c"),
    ("./a.tif?token=SECRET9", "./a.tif?"),
    ("C:/a#b/x.shp", "C:/a#b/x.shp"),
])
def test_adresse_nettoyee(catalogue, brute, propre):
    assert adresses.nettoyer_adresse(catalogue, brute) == propre


@pytest.mark.parametrize("brute,propre", [
    ("dbname='b' key='id' user='u' password='p w' table=\"t\"", "dbname='b' key='id' user='u' table=\"t\""),
    ("host=h password=p w user='u'", "host=h user='u'"),
    ("url='https://h/w?appid=SECRET9' typename='a'", "url='https://h/w?' typename='a'"),
])
def test_connexion_nettoyee(catalogue, brute, propre):
    assert adresses.nettoyer_connexion(catalogue, brute)[0] == propre


def test_raster_sans_secret(catalogue):
    r = Rapport()
    conv = Convertisseur(catalogue, r)
    lus = [raster._source_qgis(conv, "./a.tif?token=SECRET9", "gdal", "c1"), raster._source_qgis(conv, "https://h/a.tif", "gdal", "c2")]
    for base, jeu in (("DATABASE=", "https://u:SECRET9@h/x.tif"), ("DATABASE=C:\\d", "x.tif?token=SECRET9"), ("DATABASE=https://u:SECRET9@h", "x.tif")):
        lus.append(raster._source_lyrx(conv, {"type": "CIMStandardDataConnection", "workspaceFactory": "Raster",
                                              "workspaceConnectionString": base, "dataset": jeu}, f"l{len(lus)}"))
    assert all(s.a_reconnecter for s in lus) and r.compter("perte") == 2 and S not in repr(lus) + r.en_texte()


def test_service_et_source_inconnue_sans_secret(catalogue):
    r = Rapport()
    propre = services.adresse_propre(Convertisseur(catalogue, r), "https://h/w?map=a&client_secret=SECRET9;ticket=SECRET9#token=SECRET9", "c")
    assert propre == "https://h/w?map=a" and r.compter("perte") == 1
    for adresse in ("https://h/wfs?apikey2=SECRET9&appid=SECRET9", "authcfg=SECRET9 url='https://h/w?appid=SECRET9' typename='a'"):
        r = Rapport()
        s, _ = sources.lire_qgis(catalogue, r, adresse, "WFS", "c")
        assert s.a_reconnecter and r.compter("perte") == 1 and S not in r.en_texte()


def test_nettoyage_lineaire(catalogue):
    debut = time.perf_counter()
    for texte in ("a" + " " * 200000 + "x", "https://h/w?" + "a" * 200000, "password" + " " * 200000 + "x", "x=1 " * 50000, "'" * 100001):
        adresses.nettoyer_adresse(catalogue, texte)
        adresses.nettoyer_connexion(catalogue, texte)
        adresses.requete_secrete(catalogue, texte)
        sources.lire_qgis(catalogue, Rapport(), texte, "WFS", "c")
    assert time.perf_counter() - debut < 5


# == valeurs NULL (réponses d'Arcade mesurées dans ArcGIS Pro 3.7) =================
def _arcade(n, ligne):
    """Petit moteur Arcade : NULL vaut 0 devant un nombre ; IsEmpty("") est vrai ; NULL == NULL aussi."""
    s = n[0]
    if s == "txt":
        return n[1]
    if s == "num":
        return float(n[1])
    if s == "bool":
        return n[1]
    if s == "nul":
        return None
    if s == "champ":
        return ligne[n[1]]
    if s == "par":
        return _arcade(n[1], ligne)
    if s == "non":
        return not _arcade(n[1], ligne)
    if s == "arcade":
        if n[1] == "Includes":
            return any(type(_arcade(x, ligne)) is type(_arcade(n[2][1], ligne)) and _arcade(x, ligne) == _arcade(n[2][1], ligne) for x in n[2][0][1])
        if n[1] == "Find":
            return float((_arcade(n[2][1], ligne) or "").find(_arcade(n[2][0], ligne)))
        if n[1] == "IsEmpty":
            return _arcade(n[2][0], ligne) in (None, "")
        if n[1] == "Upper":
            return (_arcade(n[2][0], ligne) or "").upper()
    if s == "moins":
        return -_arcade(n[1], ligne)
    op, a, b = n[1], _arcade(n[2], ligne), _arcade(n[3], ligne)
    if op == "AND":
        return a and b
    if op == "OR":
        return a or b
    if op == "+":
        return (a or 0) + (b or 0)
    if op in ("=", "<>"):
        return (type(a) is type(b) and a == b) == (op == "=")
    a, b = (0.0 if isinstance(b, float) and a is None else a), (0.0 if isinstance(a, float) and b is None else b)
    if a is None or b is None or type(a) is not type(b):
        a, b = 0.0, 0.0
        return op in ("<=", ">=")
    return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]


_CONDITIONS = [  # condition, lignes (n, m, s) retenues par QGIS
    ('"n" < 5', lambda n, m, s: n is not None and n < 5),
    ('"n" > -5', lambda n, m, s: n is not None and n > -5),
    ('"n" > 5', lambda n, m, s: n is not None and n > 5),
    ('"n" <> 1', lambda n, m, s: n is not None and n != 1),
    ('NOT "n" = 1', lambda n, m, s: n is not None and n != 1),
    ('NOT "n" < 5', lambda n, m, s: n is not None and n >= 5),
    ('NOT "n" > 5', lambda n, m, s: n is not None and n <= 5),
    ('"n" = "m"', lambda n, m, s: None not in (n, m) and n == m),
    ('"n" < "m"', lambda n, m, s: None not in (n, m) and n < m),
    ('"n" + 1 < 5', lambda n, m, s: n is not None and n < 4),
    ('"n" NOT IN (1, 2)', lambda n, m, s: n is not None and n not in (1, 2)),
    ('NOT ("n" IN (1, 2) OR "m" = 1)', lambda n, m, s: None not in (n, m) and n not in (1, 2) and m != 1),
    ('NOT ("n" <> 1 AND "m" <> 1)', lambda n, m, s: n == 1 or m == 1),
    ('"s" <> \'a\'', lambda n, m, s: s is not None and s != "a"),
    ('"s" NOT LIKE \'a%\'', lambda n, m, s: s is not None and not s.startswith("a")),
    ('NOT "s" LIKE \'%a%\'', lambda n, m, s: s is not None and "a" not in s),
    ('"s" IS NULL', lambda n, m, s: s is None),
    ('"s" IS NOT NULL', lambda n, m, s: s is not None),
    ('"s" = \'\'', lambda n, m, s: s == ""),
    ('upper("s") <> \'A\'', lambda n, m, s: s is not None and s != "a"),
    ('"s" IS NULL OR "n" < 5', lambda n, m, s: s is None or (n is not None and n < 5)),
    ('"n" = NULL', lambda n, m, s: False),
    ('NOT "n" <> NULL', lambda n, m, s: False),
]


@pytest.mark.parametrize("condition,attendu", _CONDITIONS)
def test_null_classe_comme_qgis(catalogue, condition, attendu):
    t = Traducteur(catalogue, Rapport())
    arcade = t.arcade_depuis_qgis(condition)
    arbre = syntaxe._lire(syntaxe._Arcade, arcade, "arcade")
    for n in (None, -9.0, 0.0, 1.0, 9.0):
        for m in (None, 1.0, 9.0):
            for s in (None, "", "a", "z"):
                assert _arcade(arbre, {"n": n, "m": m, "s": s}) == attendu(n, m, s), (arcade, n, m, s)
    if "NULL" not in condition or "IS" in condition:
        assert syntaxe.ecrire_qgis(t.arcade.lire(arcade)) == condition


@pytest.mark.parametrize("condition", [
    '"a" IS NOT NULL AND "a" < 5', '("a" IS NOT NULL AND "a" < 5)', 'NOT ("a" IS NULL OR "a" < 5)', '("a" < 5)', 'NOT (("a" < 5) AND "b" = \'x\')',
    'NOT NOT "a" = 1', '("s" IS NULL OR "s" = \'\')', 'NOT ("s" IS NOT NULL AND "s" <> \'\')', 'CASE WHEN NOT ("a" <> 5 OR "b" = "a") THEN \'x\' END',
])
def test_null_aller_retour_stable(catalogue, condition):
    t = Traducteur(catalogue, Rapport())
    arcade = t.arcade_depuis_qgis(condition)
    retour = syntaxe.ecrire_qgis(t.arcade.lire(arcade))
    assert retour == condition and t.arcade_depuis_qgis(retour) == arcade


def test_arcade_ecrit_a_la_main_signale(catalogue):
    """ArcGIS tient NULL < 5 pour vrai : QGIS non, le rapport le dit."""
    r = Rapport()
    t = Traducteur(catalogue, r)
    assert t.vers_qgis('When($feature.a < 5 && $feature.b != 1, "x", "y")', "Arcade", "x")
    assert r.compter("avertissement") == 1
    t.vers_qgis(t.arcade_depuis_qgis('CASE WHEN "a" < 5 THEN \'x\' END'), "Arcade", "x")
    assert r.compter("avertissement") == 1
    assert t.vers_qgis("IsEmpty($feature.a)", "Arcade", "x") == '("a" IS NULL OR "a" = \'\')'


# == règles =======================================================================
def _regle(filtre=None, **k):
    enfants = k.pop("enfants", [])
    r = regles.Regle(filtre=syntaxe.lire_qgis(filtre) if filtre else None, **k)
    r.enfants = enfants
    for e in enfants:
        e.parent = r
    return r


@pytest.mark.parametrize("enfant", [dict(active=False), dict(bas=10000.0)])
def test_else_ne_dessine_pas_si_le_groupe_retient_l_entite(enfant):
    groupe = _regle('"a" = 1', enfants=[_regle('"b" = 1', symbole=0, **enfant)])
    sinon = _regle(sinon=True, symbole=1)
    vrais = frozenset(['"a" = 1', '"b" = 1'])
    assert regles.dessinees([groupe, sinon], vrais, 1000) == []
    assert regles.dessinees([groupe, sinon], frozenset(['"a" = 1']), 1000) == [sinon]


def _qlr_regles(liste):
    corps = "".join(f'<rule key="{i}" symbol="0" {r}/>' for i, r in enumerate(liste))
    return (f'<qlr><maplayers><maplayer type="vector" geometry="Point"><id>c</id><datasource>./x.shp</datasource><layername>c</layername>'
            f'<provider>ogr</provider><renderer-v2 type="RuleRenderer"><rules key="r">{corps}</rules><symbols><symbol type="marker" name="0">'
            f'<layer class="SimpleMarker"/></symbol></symbols></renderer-v2></maplayer></maplayers></qlr>').encode()


def test_else_decochee_non_dessinee():
    r = api.convertir(_qlr_regles(['filter="&quot;a&quot; = 1"', 'filter="ELSE" checkstate="0"']), "a.qlr")
    rendu = json.loads(r.donnees)["layerDefinitions"][0]["renderer"]
    assert not rendu.get("useDefaultSymbol") and "décochée" in r.rapport.en_texte()


@pytest.mark.parametrize("n", [150, 400])
def test_regles_nombreuses_a_echelles_propres(n):
    debut = time.perf_counter()
    r = api.convertir(_qlr_regles([f'filter="&quot;a{i}&quot; = 1" scalemindenom="{100 + i}" scalemaxdenom="{5000 + i}"' for i in range(n)]), "a.qlr")
    assert r.donnees and time.perf_counter() - debut < 5
    assert r.rapport.compter("avertissement") >= 1  # trop de recouvrements : repli annoncé


def test_filtre_arcgis_avec_un_vrai_secret(catalogue):
    couche = {"type": "CIMFeatureLayer", "name": "c", "uRI": "c", "featureTable": {
        "dataConnection": {"type": "CIMStandardDataConnection", "workspaceFactory": "Shapefile", "workspaceConnectionString": "DATABASE=.", "dataset": "x.shp"},
        "definitionExpression": "id in (select id from dblink('host=h password=SECRET9', 'x') as t(id int))"}}
    r = Rapport()
    lue = api.lire(json.dumps({"type": "CIMLayerDocument", "layers": ["c"], "layerDefinitions": [couche]}).encode(), "c.lyrx", catalogue, r).couches[0]
    assert lue.source.a_reconnecter and lue.filtre is None and S not in repr(lue) + r.en_texte()


def test_filtre_repete_a_deux_niveaux():
    """« t <> 'x' » sous « a < b » et sous une autre règle : la combinaison avec « a < b » n'est pas oubliée."""
    un = _regle("\"t\" = 1", enfants=[_regle('"a" < "b"', symbole=0, enfants=[_regle("\"t\" <> 'x'", symbole=1)])])
    deux = _regle("\"t\" = 'x'", enfants=[_regle("\"t\" <> 'x'", symbole=2)])
    combinaisons, _, exact = regles.combiner([un, deux])
    assert exact and any([r.symbole for r in p] == [0, 1] for k in combinaisons for _, _, p in k.plages)
