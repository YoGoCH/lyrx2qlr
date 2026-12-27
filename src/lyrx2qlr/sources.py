"""Sources de données : lecture et écriture des deux côtés, d'après catalogues/sources.json.

Fichiers (shapefile, géodatabase fichier, GeoPackage) : un dossier et un nom de jeu.
Bases de données (Oracle, PostgreSQL, SQL Server, derrière une connexion ArcGIS « SDE ») : la
chaîne de connexion ArcGIS et l'adresse QGIS passent par des clés neutres (Source.connexion).

Le mot de passe n'est jamais recopié, dans aucun sens (règle du projet, CLAUDE.md).
"""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import quote, unquote

from . import adresses, requetes
from .catalogue import Catalogue
from .modele import Couche, Source
from .rapport import Rapport


# == outils =====================================================================
def lire_chaine_arcgis(texte: str) -> dict[str, str]:
    """« CLE=valeur;CLE2=valeur2 » → dictionnaire (clés en majuscules)."""
    d: dict[str, str] = {}
    for morceau in (texte or "").split(";"):
        if "=" in morceau:
            cle, valeur = morceau.split("=", 1)
            d[cle.strip().upper()] = valeur.strip()
    return d


def ecrire_chaine_arcgis(d: dict[str, str]) -> str:
    return ";".join(f"{k}={d[k]}" for k in sorted(d) if d[k] not in (None, ""))


_JETON = re.compile(r"""\s*([A-Za-z_]+)\s*=\s*(?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)"|(\S*))""")
_TABLE = re.compile(r"""\s*table\s*=\s*(?:"((?:[^"]|"")*)"\s*\.\s*)?"((?:[^"]|"")*)"(?:\s*\(\s*([^)]*?)\s*\))?""")


def lire_adresse_qgis(texte: str) -> tuple[dict[str, str], Optional[str], Optional[str], Optional[str], Optional[str]]:
    """Adresse QGIS d'une base (« dbname='x' host=h … table="schéma"."table" (géométrie) sql=… »).
    Renvoie (clés, schéma, table, colonne géométrique, filtre sql)."""
    sql = None
    m = re.search(r"\ssql=(.*)$", " " + texte, re.S)
    if m:
        sql = m.group(1).strip() or None
        texte = (" " + texte)[: m.start()]
    schema = table = geom = None
    t = _TABLE.search(texte)
    if t:
        schema = t.group(1).replace('""', '"') if t.group(1) is not None else None
        table = t.group(2).replace('""', '"')
        geom = t.group(3) or None
        texte = texte[: t.start()] + " " + texte[t.end():]
    cles: dict[str, str] = {}
    for j in _JETON.finditer(texte):
        valeur = next((v for v in j.groups()[1:] if v is not None), "")
        cles[j.group(1)] = re.sub(r"\\(.)", r"\1", valeur)
    return cles, schema, table, geom, sql


class _Valeurs(dict):
    """Pour str.format_map : une clé absente vaut une chaîne vide."""
    def __init__(self, c: dict, **autres):
        super().__init__(c, **autres)

    def __missing__(self, cle):
        return ""


def _guillemets(valeur: str) -> str:
    return "'" + str(valeur).replace("\\", "\\\\").replace("'", "\\'") + "'"


def _entree(cat: Catalogue, pivot: str) -> Optional[dict]:
    return next((e for e in cat.sources["sources"] if e["pivot"] == pivot), None)


def _fichier_entree(cat: Catalogue, base: str) -> Optional[dict]:
    """Entrée d'un fichier de base (GeoPackage, SQLite) d'après son extension."""
    return next((e for e in cat.sources["sources"]
                 if e.get("extensions_base") and (base or "").lower().endswith(tuple(e["extensions_base"]))), None)


def _srid_defaut(cat: Catalogue) -> Optional[str]:
    m = re.search(r"(\d+)$", cat.formats["qgis"].get("srs_defaut") or "")
    return m.group(1) if m else None


# == serveur (DB_CONNECTION_PROPERTIES d'ArcGIS) ================================
def _serveur_vers_neutre(forme: str, texte: str) -> dict[str, str]:
    texte = (texte or "").strip().rpartition("@")[2]  # « moi/x@serveur » : jamais les identifiants
    if forme == "oracle":
        # alias TNS (« ma_base ») ou connexion directe (« hote:port/service », « //hote/service »)
        m = re.fullmatch(r"/*([^/:]+)(?::(\d+))?/(.+)", texte)
        if m:
            return {k: v for k, v in (("hote", m.group(1)), ("port", m.group(2)), ("base", m.group(3))) if v}
        return {"base": texte} if texte else {}
    m = re.fullmatch(r"([^,]*?)(?:,(\d+))?", texte)  # « hote », « hote,port » ou « ,port » (serveur local)
    return {k: v for k, v in (("hote", m.group(1)), ("port", m.group(2))) if v} if m else {}


def _serveur_depuis_neutre(forme: str, c: dict) -> str:
    if forme == "oracle":
        if c.get("hote"):
            return c["hote"] + (f":{c['port']}" if c.get("port") else "") + "/" + (c.get("base") or "")
        return c.get("base") or ""
    return (c.get("hote") or "") + (f",{c['port']}" if c.get("port") else "")


def _decouper_jeu(forme: str, jeu: str) -> dict[str, str]:
    """« {schema}.{table} » ou « {base}.{schema}.{table} » : le nom du jeu ArcGIS en clés neutres."""
    noms = re.findall(r"\{(\w+)\}", forme)
    parties = jeu.split(".", len(noms) - 1)
    return dict(zip(noms[len(noms) - len(parties):], parties))


_MESSAGE_ADRESSE = "Identifiant, clé ou jeton placé dans l'adresse de la source : jamais recopié, source à reconnecter."


# == lecture ====================================================================
def _completer_ancienne_chaine(cat: Catalogue, chaine: dict[str, str]) -> dict[str, str]:
    """Anciens .lyrx : pas de DBCLIENT ni de DB_CONNECTION_PROPERTIES, le moteur et le serveur sont dans
    INSTANCE (« sde:sqlserver:serveur », « sde:oracle11g:alias », « sde:oracle$alias »)."""
    instance = chaine.get("INSTANCE", "")
    if chaine.get("DBCLIENT") or not instance:
        return chaine
    moteurs = {k: v for k, v in cat.sources.get("moteurs_instance", {}).items() if not k.startswith("_")}
    moteur = next((v for k, v in moteurs.items() if instance.lower().startswith(k)), None)
    if moteur is None:
        return chaine
    chaine = dict(chaine, DBCLIENT=moteur)
    if not chaine.get("DB_CONNECTION_PROPERTIES"):
        m = re.match(r"sde:[^:$]*[:$](.+)", instance, re.I)
        serveur = m.group(1) if m else chaine.get("SERVER", "")
        if serveur:
            chaine["DB_CONNECTION_PROPERTIES"] = serveur
    return chaine


def _source_a_secret(cat: Catalogue, rapport: Rapport, dc: dict, source: Source, ou: str) -> bool:
    """Fichier désigné par une adresse avec identifiants ou jeton : source abandonnée, sans rien en recopier."""
    base = lire_chaine_arcgis(dc.get("workspaceConnectionString") or "").get("DATABASE", "")
    jeu = str(source.jeu or "")
    if all(adresses.nettoyer_adresse(cat, x) == x.strip() for x in (base, jeu)):
        return False
    source.jeu = re.split(r"[?;]", adresses.nettoyer_adresse(cat, jeu))[0].replace("\\", "/").rpartition("/")[2] or None
    source.a_reconnecter = True
    rapport.perte(ou + " > source", _MESSAGE_ADRESSE)
    return True


def lire_lyrx(cat: Catalogue, rapport: Rapport, dc: dict, ou: str) -> tuple[Source, Optional[str]]:
    """Source d'une couche .lyrx et, pour une couche de requête, la condition WHERE à reprendre en filtre
    (texte SQL, à traduire comme une requête de définition)."""
    genre = dc.get("type")
    if genre == "CIMSqlQueryDataConnection":
        return _lire_requete_lyrx(cat, rapport, dc, ou)
    if genre == "CIMXYEventDataConnection":
        return _lire_xy_lyrx(cat, rapport, dc, ou), None
    if genre == "CIMRelQueryTableDataConnection" and dc.get("sourceTable"):
        autre = adresses.nettoyer_adresse(cat, str((dc.get("destinationTable") or {}).get("dataset", "?")))
        rapport.perte(ou + " > source", f"Jointure avec la table « {autre} » non convertie : la couche lit la table principale seule. "
                                        "Refaire la jointure dans QGIS (propriétés de la couche, « Jointures ») ; une symbologie "
                                        "sur un champ joint ne s'affiche qu'après.")
        return lire_lyrx(cat, rapport, dc["sourceTable"], ou)
    source = Source()
    fabrique = dc.get("workspaceFactory")
    if genre not in (None, "CIMStandardDataConnection", "CIMFeatureDatasetDataConnection"):
        rapport.perte(ou + " > source", f"Connexion de données « {genre} » non prise en charge : source à reconnecter dans QGIS.")
        source.a_reconnecter = True
        return source, None
    source.jeu = dc.get("dataset")
    if _source_a_secret(cat, rapport, dc, source, ou):
        return source, None
    chaine = _completer_ancienne_chaine(cat, lire_chaine_arcgis(dc.get("workspaceConnectionString") or ""))
    candidates = [s for s in cat.sources["sources"] if s["lyrx"].get("workspaceFactory") == fabrique]
    entree = next((s for s in candidates if all(chaine.get(k, "").lower() == v.lower()
                                                for k, v in (s.get("base") or {}).get("si", {}).items())), None)
    if fabrique in cat.sources.get("fabriques_fichier_base", []):
        # « Sql » sans extension connue : GeoPackage, comme ArcGIS l'écrit.
        entree = _fichier_entree(cat, chaine.get("DATABASE", "")) or (entree if fabrique == "Sql" else None)
        if entree is None:
            source.a_reconnecter = True
            rapport.perte(ou + " > source", f"Base de fichier que QGIS ne lit pas (géodatabase mobile…) : source à reconnecter. "
                                            f"Jeu de données : « {source.jeu} ».")
            return source, None
    if entree is None:
        rapport.perte(ou + " > source", f"Type de source ArcGIS « {fabrique} » inconnu : source à reconnecter.",
                      "Ajouter la source dans catalogues/sources.json.")
        source.a_reconnecter = True
        return source, None
    source.type = entree["pivot"]
    if entree.get("memoire"):
        source.a_reconnecter = True
        rapport.perte(ou + " > source", f"Données en mémoire d'ArcGIS Pro (couche temporaire) : rien à relier. Exporter « {source.jeu} » "
                                        "dans un fichier avec ArcGIS Pro, puis convertir de nouveau.")
        return source, None
    if entree.get("service"):
        return _lire_service_lyrx(cat, rapport, chaine, source, ou), None
    if entree.get("secrete"):
        source.a_reconnecter = True
        rapport.perte(ou + " > source", f"Base de données « {chaine.get('DBCLIENT', '?')} » non prise en charge : "
                                        f"source à reconnecter dans le logiciel cible. Jeu de données : « {source.jeu} ».",
                      "Ajouter le moteur dans catalogues/sources.json (« base »).")
        return source, None
    if entree.get("base"):
        return _lire_base_lyrx(cat, rapport, entree, chaine, source, ou), None
    dossier = (chaine.get("DATABASE") or cat.sources.get("dossier_defaut", ".")).replace("\\", "/").rstrip("/")
    source.dossier = re.sub(r"^\./(?=\.\./)", "", dossier or ".")
    if source.jeu and entree.get("extension_jeu") and source.jeu.lower().endswith(entree["extension_jeu"]):
        source.jeu = source.jeu[: -len(entree["extension_jeu"])]
    prefixe = entree.get("prefixe_jeu_lyrx")
    if source.jeu and prefixe and source.jeu.lower().startswith(prefixe.lower()):
        source.jeu = source.jeu[len(prefixe):]
    return source, None


def _adresse_service(cat: Catalogue, url: str) -> str:
    """Adresse d'un service réduite à « protocole://serveur/chemin »."""
    return re.split(r"[?;#]", adresses.nettoyer_adresse(cat, url))[0].rstrip("/")


def _lire_service_lyrx(cat: Catalogue, rapport: Rapport, chaine: dict, source: Source, ou: str) -> Source:
    url = _adresse_service(cat, chaine.get("URL", ""))
    couche = str(source.jeu or "").strip()
    if not url.lower().startswith(("http://", "https://")) or not couche.isdigit():
        source.a_reconnecter = True
        rapport.perte(ou + " > source", "Service d'entités sans adresse ou sans numéro de couche lisible : source à reconnecter.")
        return source
    source.connexion = {"url": url, "couche": couche}
    rapport.info(ou + " > source", "Service d'entités gardé ; identifiants et jeton ne sont pas recopiés : "
                                   "QGIS les demandera si le service est protégé.")
    return source


def _lire_xy_lyrx(cat: Catalogue, rapport: Rapport, dc: dict, ou: str) -> Source:
    table = dc.get("xYEventTableDataConnection") or dc.get("xyEventTableDataConnection") or {}
    source = Source(jeu=table.get("dataset"))
    if _source_a_secret(cat, rapport, table, source, ou):
        return source
    x, y = dc.get("xFieldName"), dc.get("yFieldName")
    if table.get("workspaceFactory") != "DelimitedTextFile" or not (x and y and source.jeu):
        source.a_reconnecter = True
        rapport.perte(ou + " > source", f"Couche de points XY sur une table que l'outil ne relie pas : à recréer dans QGIS. Jeu : « {source.jeu} ».")
        return source
    chaine = lire_chaine_arcgis(table.get("workspaceConnectionString") or "")
    source.type = "texte"
    source.dossier = (chaine.get("DATABASE") or cat.sources.get("dossier_defaut", ".")).replace("\\", "/").rstrip("/") or "."
    srs = dc.get("spatialReference") or {}
    wkid = srs.get("latestWkid") or srs.get("wkid")
    source.connexion = {"x": x, "y": y, **({"srid": str(wkid)} if wkid else {})}
    if not wkid:
        rapport.avertir(ou + " > source", "Système de coordonnées des points XY sans code connu : à choisir dans QGIS.")
    return source


def _lire_requete_lyrx(cat: Catalogue, rapport: Rapport, dc: dict, ou: str) -> tuple[Source, Optional[str]]:
    requete = (dc.get("sqlQuery") or "").strip()
    chaine = _completer_ancienne_chaine(cat, lire_chaine_arcgis(dc.get("workspaceConnectionString") or ""))
    lecture = requetes.simple(requete)
    if dc.get("workspaceFactory") == "SDE":
        entree = next((s for s in cat.sources["sources"] if s.get("base") and
                       chaine.get("DBCLIENT", "").lower() == s["base"]["si"].get("DBCLIENT")), None)
    else:
        entree = _fichier_entree(cat, chaine.get("DATABASE", ""))
    jeu = requetes.premiere_table(requete)
    # Une requête n'est jamais modifiée : si elle porte un secret de connexion, elle n'est pas gardée.
    if not requete or adresses.requete_secrete(cat, requete) or entree is None or (
            lecture is None and entree.get("base") and not entree["base"].get("requetes_qgis")):
        rapport.perte(ou + " > source", f"Couche de requête SQL que l'outil ne relie pas : à refaire dans QGIS (« Gestionnaire "
                                        f"de bases de données », « Fenêtre SQL »). Table lue : « {jeu} ».")
        return Source(jeu=jeu, a_reconnecter=True), None
    if entree.get("base"):
        source = _lire_base_lyrx(cat, rapport, entree, chaine, Source(type=entree["pivot"], jeu=dc.get("dataset")), ou)
        source.connexion.pop("schema", None)
        source.connexion.pop("table", None)
    else:
        source = Source(type=entree["pivot"], dossier=chaine.get("DATABASE", "").replace("\\", "/"))
    filtre = None
    if lecture:
        parties, filtre = lecture
        source.jeu = parties[-1]
        if entree.get("base"):
            source.connexion["table"] = parties[-1]
            if len(parties) > 1:
                source.connexion["schema"] = parties[-2]
            source.jeu = ".".join(parties[-2:])
    else:
        source.requete, source.jeu = requete, jeu
        rapport.info(ou + " > source", "Couche de requête SQL gardée telle quelle : la vérifier à l'ouverture dans QGIS.")
    geometrie = next((f.get("name") for f in dc.get("queryFields") or [] if f.get("type") == "esriFieldTypeGeometry"), None)
    cle = str(dc.get("oIDFields") or "").split(",")[0].strip()
    srid = str(dc.get("srid") or "")
    for k, v in (("colonne_geometrie", geometrie), ("cle", cle), ("srid", srid if srid.isdigit() and srid != "0" else "")):
        if v and (entree.get("base") or source.requete):
            source.connexion[k] = v
    return source, filtre


def _lire_base_lyrx(cat: Catalogue, rapport: Rapport, entree: dict, chaine: dict, source: Source, ou: str) -> Source:
    b = entree["base"]
    c: dict[str, str] = dict(b.get("defauts", {}))
    if _srid_defaut(cat):
        c["srid"] = _srid_defaut(cat)
    c.update(_serveur_vers_neutre(b["serveur"], chaine.get("DB_CONNECTION_PROPERTIES", "")))
    for cle_arcgis, cle in b.get("cles_lyrx", {}).items():
        if chaine.get(cle_arcgis):
            c[cle] = chaine[cle_arcgis]
    c["authentification"] = cat.sources.get("authentification", {}).get(c.get("authentification", "DBMS").upper(), "base")
    if c["authentification"] == "systeme":
        c.pop("utilisateur", None)
    version = c.pop("version", None)
    if version and version.lower() not in ("sde.default", "dbo.default", "default"):
        rapport.avertir(ou + " > source", f"Version de géodatabase « {version} » : QGIS lit la version par défaut.")
    c.update(_decouper_jeu(b["jeu_lyrx"], source.jeu or ""))
    source.connexion = {k: v for k, v in c.items() if v not in (None, "")}
    source.jeu = ".".join(x for x in (c.get("schema"), c.get("table")) if x)
    return source  # ENCRYPTED_PASSWORD n'est jamais lu


def lire_qgis(cat: Catalogue, rapport: Rapport, datasource: str, fournisseur: str, ou: str) -> tuple[Source, Optional[str]]:
    # Mot de passe, jeton et identifiants d'adresse web ne restent ni dans le modèle ni dans les messages.
    brute = (datasource or "").strip()
    datasource, sqls = adresses.nettoyer_source(cat, brute, fournisseur)
    if any(adresses.requete_secrete(cat, x) for x in sqls):
        rapport.perte(ou + " > source", "Filtre ou requête SQL qui contient un mot de passe ou un jeton de connexion : "
                                        "jamais recopié, source à reconnecter.")
        return Source(a_reconnecter=True), None
    source = Source(fournisseur_qgis=fournisseur, chemin_qgis=datasource)
    for entree in cat.sources["sources"]:
        q = entree.get("qgis")
        if q and q["fournisseur"] == fournisseur and entree.get("base"):
            return _lire_base_qgis(cat, rapport, entree, datasource, source, ou)
    lecteur = {"arcgisfeatureserver": _lire_service_qgis, "delimitedtext": _lire_texte_qgis,
               "spatialite": _lire_spatialite_qgis}.get(fournisseur)
    if lecteur:
        resultat = lecteur(cat, rapport, datasource, source, ou)
        if resultat is not None:
            return resultat
    filtre = None
    datasource_nettoyee = datasource != brute
    m = re.search(r"\|subset=(.*)$", datasource, re.S)
    if m:
        filtre = m.group(1)
        datasource = datasource[: m.start()]
    adresse = _sans_options_ogr(datasource.replace("\\", "/")) if fournisseur == "ogr" else datasource
    # Fichier en ligne ou dans une archive : ArcGIS Pro ne l'ouvre pas à cette adresse.
    for entree in cat.sources["sources"] if not re.match(r"(?i)\s*(?:/vsi|[a-z]{2,}://)", adresse) else []:
        q = entree.get("qgis")
        if not q or q["fournisseur"] != fournisseur or not q.get("motif"):
            continue
        motif = re.escape(q["motif"]).replace(r"\{dossier\}", r"(?P<dossier>[^|]*?)").replace(r"\{jeu\}", r"(?P<jeu>[^|/\\]+?)")
        m = re.fullmatch(motif, adresse)
        if m and (not entree.get("si_dossier") or m.group("dossier").lower().endswith(tuple(entree["si_dossier"]))):
            requete = filtre if filtre and re.match(r"(?i)\s*select\b", filtre) else None
            if requete and not entree.get("extensions_base"):
                break
            if datasource_nettoyee:
                source.a_reconnecter, source.jeu = True, m.group("jeu").partition("?")[0]
                rapport.perte(ou + " > source", _MESSAGE_ADRESSE)
                return source, filtre
            source.type = entree["pivot"]
            source.dossier = re.sub(r"^\./(?=\.\./)", "", m.group("dossier") or ".")  # « ./../x » et « ../x » : le même dossier
            source.jeu = m.group("jeu")
            if requete:
                lecture = requetes.simple(requete)
                if lecture:
                    source.jeu, filtre = lecture[0][-1], lecture[1]
                else:
                    source.requete, filtre = requete, None
                    source.connexion = _champs_requete(cat, entree, requete)
            return source, filtre
    source.a_reconnecter = True
    cas = next((c for c in cat.sources.get("non_reliables", [])
                if c["fournisseur"] == fournisseur and re.search(c.get("motif", ""), adresse, re.I)), None)
    if cas:
        rapport.perte(ou + " > source", cas["message"])
    else:
        rapport.perte(ou + " > source", f"Source QGIS « {fournisseur} » non reconnue ({adresses.montrer(cat, datasource)[:60]}) : "
                                        "à reconnecter dans ArcGIS Pro.",
                      "Ajouter le cas dans catalogues/sources.json.")
    return source, filtre


def _champs_requete(cat: Catalogue, entree: dict, requete: str) -> dict[str, str]:
    """Une adresse « |subset=SELECT … » ne dit ni la clé ni la géométrie : celles que la requête nomme,
    sinon les noms habituels du format."""
    d = entree["requete"]
    liste = re.split(r"(?i)\bfrom\b", requete, maxsplit=1)[0]
    colonnes = {requetes.nom_nu(c).lower(): requetes.nom_nu(c) for c in re.sub(r"(?i)^\s*select\s", "", liste).split(",")}
    geometrie = next((colonnes[n] for n in cat.sources["colonnes_geometrie_usuelles"] if n in colonnes), d["geometrie"])
    return {"cle": colonnes.get(d["cle"].lower(), d["cle"]), "colonne_geometrie": geometrie}


def _sans_options_ogr(adresse: str) -> str:
    """Retire les réglages de lecture d'une adresse « ogr » qui ne changent pas le jeu lu."""
    adresse = re.sub(r"\|(?:geometrytype|uniqueGeometryType|option:\w+)(?:=[^|]*)?(?=\||$)", "", adresse)
    m = re.fullmatch(r"(.*?([^/|]+)\.shp)(?:\|layerid=0|\|layername=([^|]+))?", adresse, re.I)
    if m and (m.group(3) is None or m.group(3).lower() == m.group(2).lower()):
        return m.group(1)
    return adresse


def _lire_service_qgis(cat: Catalogue, rapport: Rapport, datasource: str, source: Source, ou: str):
    m = re.search(r"\burl='([^']*)'", datasource)
    u = re.fullmatch(r"(https?://.+)/(\d+)", _adresse_service(cat, m.group(1)) if m else "", re.I)
    if not u:
        return None
    source.type = "service_entites"
    source.connexion = {"url": u.group(1), "couche": u.group(2)}
    source.jeu = u.group(2)
    f = re.search(r"\bfilter='((?:[^'\\]|\\.)*)'", datasource) or re.search(r"\ssql=(.+)$", datasource, re.S)
    filtre = re.sub(r"\\(.)", r"\1", f.group(1)).strip() if f else None
    return source, filtre or None


def _lire_spatialite_qgis(cat: Catalogue, rapport: Rapport, datasource: str, source: Source, ou: str):
    cles, _, table, _, sql = lire_adresse_qgis(datasource)
    base = cles.get("dbname", "").replace("\\", "/")
    entree = _fichier_entree(cat, base)
    if not table or entree is None or table.lstrip().startswith("("):
        return None
    source.type, source.dossier, source.jeu = entree["pivot"], base, table
    return source, sql


def _lire_texte_qgis(cat: Catalogue, rapport: Rapport, datasource: str, source: Source, ou: str):
    """« file:chemin.csv?type=csv&xField=…&yField=…&crs=EPSG:2056&subset=… »."""
    adresse, _, reglages = datasource.partition("?")
    p = {k: unquote(v) for k, _, v in (r.partition("=") for r in reglages.split("&"))}
    chemin = unquote(re.sub(r"(?i)^file:(?://(?:/(?=[a-z]:))?)?", "", adresse)).replace("\\", "/")
    dossier, _, nom = re.sub(r"^\./(?=\.\./)", "", chemin).rpartition("/")
    separateur = p.get("delimiter", ",")
    tabulation = separateur in ("\t", "\\t") and nom.lower().endswith((".txt", ".tsv", ".tab"))
    lisible = (p.get("type", "csv") in ("csv", "delimiter", "plain") and (separateur == "," or tabulation)
               and p.get("useHeader", "yes") != "no" and p.get("skipLines", "0") == "0" and p.get("decimalPoint", ".") == ".")
    if not (lisible and p.get("xField") and p.get("yField") and nom.lower().endswith((".csv", ".txt", ".tsv", ".tab"))):
        source.a_reconnecter = True
        source.jeu = nom or None
        rapport.perte(ou + " > source", "Table de texte sans colonnes X et Y, ou avec un séparateur ou des réglages "
                                        "qu'ArcGIS Pro ne lit pas : à ajouter dans ArcGIS Pro (« Table XY vers points »).")
        return source, p.get("subset") or None
    source.type, source.dossier, source.jeu = "texte", dossier or ".", nom
    m = re.fullmatch(r"(?i)epsg:(\d+)", p.get("crs", ""))
    source.connexion = {"x": p["xField"], "y": p["yField"], **({"srid": m.group(1)} if m else {})}
    return source, p.get("subset") or None


def _lire_base_qgis(cat: Catalogue, rapport: Rapport, entree: dict, datasource: str, source: Source, ou: str):
    b = entree["base"]
    requete = None
    decoupe = requetes.decouper_table_requete(datasource)
    if decoupe:
        requete, geom_requete, datasource = decoupe
    cles, schema, table, geom, sql = lire_adresse_qgis(datasource)
    source.type = entree["pivot"]
    if decoupe:
        geom, schema, table = geom_requete or geom, None, None
        lecture = requetes.simple(requete)
        if lecture:
            parties, condition = lecture
            table, schema = parties[-1], parties[-2] if len(parties) > 1 else None
            if condition:
                sql = f"({condition}) AND ({sql})" if sql else condition
            requete = None
    if not (table or requete):
        source.a_reconnecter = True
        rapport.perte(ou + " > source", f"Adresse QGIS « {entree['qgis']['fournisseur']} » sans table : à reconnecter dans ArcGIS Pro.")
        return source, sql
    source.requete = requete
    c: dict[str, str] = {}
    for cle_qgis, cle in b.get("cles_qgis", {}).items():
        if cles.get(cle_qgis):
            c[cle] = cles[cle_qgis]
    c.update({k: v for k, v in (("schema", schema), ("table", table), ("colonne_geometrie", geom)) if v})
    # « user='' » : authentification par la base sans utilisateur enregistré (ArcGIS le demandera).
    utilisateur = next((q for q, n in b.get("cles_qgis", {}).items() if n == "utilisateur"), "user")
    c["authentification"] = "base" if c.get("utilisateur") or utilisateur in cles else "systeme"
    source.connexion = c
    source.jeu = requetes.premiere_table(requete) if requete else ".".join(x for x in (schema, table) if x)
    if cles.get("authcfg") or "authcfg=" in source.chemin_qgis:
        rapport.info(ou + " > source", "Configuration d'authentification QGIS (« authcfg ») propre à ce poste : "
                                       "ArcGIS demandera l'utilisateur et le mot de passe.")
    return source, sql


# == écriture ===================================================================
def ecrire_lyrx(cat: Catalogue, rapport: Rapport, couche: Couche, ou: str) -> dict:
    s = couche.source
    entree = _entree(cat, s.type)
    if entree is None or entree.get("secrete") or s.a_reconnecter or not s.jeu:
        rapport.avertir(ou + " > source", f"Source de données à reconnecter dans ArcGIS Pro (« Définir la source de données »). Jeu : « {s.jeu or couche.nom} ».")
        return {"type": "CIMStandardDataConnection", "workspaceConnectionString": "DATABASE=.",
                "workspaceFactory": "Shapefile", "dataset": f"{s.jeu or couche.nom}.shp", "datasetType": "esriDTFeatureClass"}
    if entree.get("service"):
        return {"type": "CIMStandardDataConnection", "workspaceConnectionString": f"URL={s.connexion['url']}",
                "workspaceFactory": entree["lyrx"]["workspaceFactory"], "dataset": s.connexion["couche"],
                "datasetType": "esriDTFeatureClass"}
    if entree.get("texte"):
        srid = s.connexion.get("srid")
        return {"type": "CIMXYEventDataConnection", "xFieldName": s.connexion["x"], "yFieldName": s.connexion["y"],
                **({"spatialReference": {"wkid": int(srid)}} if srid else {}),
                "xYEventTableDataConnection": {"type": "CIMStandardDataConnection",
                                               "workspaceConnectionString": "DATABASE=" + (s.dossier or ".").replace("/", "\\"),
                                               "workspaceFactory": entree["lyrx"]["workspaceFactory"], "dataset": s.jeu,
                                               "datasetType": "esriDTTable"}}
    if entree.get("base"):
        b = entree["base"]
        c = dict(s.connexion)
        serveur = _serveur_depuis_neutre(b["serveur"], c)
        valeurs = _Valeurs(c, serveur=serveur)
        chaine = {k: v.format_map(valeurs) for k, v in b.get("fixe_lyrx", {}).items()}
        chaine["DB_CONNECTION_PROPERTIES"] = serveur
        for cle_arcgis, cle in b.get("cles_lyrx", {}).items():
            if cle == "authentification":
                inverse = {v: k for k, v in cat.sources.get("authentification", {}).items() if not k.startswith("_")}
                chaine[cle_arcgis] = inverse.get(c.get("authentification", "base"), "DBMS")
            elif c.get(cle):
                chaine[cle_arcgis] = c[cle]
        if not s.requete and any(c.get(k) for k in ("colonne_geometrie", "cle", "srid")):
            rapport.info(ou + " > source", "Colonne de géométrie, clé et système de coordonnées de la table : non écrits "
                                           "dans le .lyrx, ArcGIS Pro les retrouve lui-même.")
        if c.get("authentification") == "base":
            rapport.info(ou + " > source", f"Connexion gardée ({entree['pivot']}, « {serveur} », table « {s.jeu} ») ; "
                                           "le mot de passe n'est pas recopié : ArcGIS Pro le demandera.")
        jeu = b["jeu_lyrx"].format(**{k: c.get(k, "") for k in ("base", "schema", "table")}).strip(".")
        if s.requete:
            jeu = b["jeu_lyrx"].format(base=c.get("base", ""), schema=c.get("utilisateur", ""),
                                       table="%" + s.jeu).replace("..", ".").strip(".")
            return _requete_lyrx(rapport, couche, ou, chaine, entree, jeu, c)
        return {"type": "CIMStandardDataConnection", "workspaceConnectionString": ecrire_chaine_arcgis(chaine),
                "workspaceFactory": entree["lyrx"]["workspaceFactory"], "dataset": jeu, "datasetType": "esriDTFeatureClass"}
    dossier = (s.dossier or ".").replace("/", "\\")
    if s.requete:
        return _requete_lyrx(rapport, couche, ou, {"AUTHENTICATION_MODE": "OSA", "DATABASE": dossier},
                             entree, "main.%" + s.jeu, s.connexion)
    jeu = (entree.get("prefixe_ecrit") or "") + s.jeu + (entree.get("extension_jeu") or "")
    return {"type": "CIMStandardDataConnection", "workspaceConnectionString": f"DATABASE={dossier}",
            "workspaceFactory": entree["lyrx"]["workspaceFactory"], "dataset": jeu, "datasetType": "esriDTFeatureClass"}


def _requete_lyrx(rapport: Rapport, couche: Couche, ou: str, chaine: dict, entree: dict, jeu: str, c: dict) -> dict:
    """Couche de requête ArcGIS. ArcGIS Pro ne l'ouvre qu'avec la liste des champs de la clé et de la
    géométrie (et, pour un fichier, le type de stockage spatial)."""
    fichier = entree.get("requete") or {}
    base = entree.get("base", {}).get("defauts", {})
    cle = c.get("cle") or fichier.get("cle") or base.get("cle", "OBJECTID")
    geom = c.get("colonne_geometrie") or fichier.get("geometrie") or base.get("colonne_geometrie", "SHAPE")
    srid = c.get("srid") or ""
    genre = {"point": "esriGeometryPoint", "ligne": "esriGeometryPolyline", "surface": "esriGeometryPolygon"}.get(couche.geometrie)
    champ_geometrie = {"name": geom, "type": "esriFieldTypeGeometry"}
    reference = {"wkid": int(srid)} if srid.isdigit() else None
    if reference is None:
        rapport.avertir(ou + " > source", "Couche de requête sans système de coordonnées connu : ArcGIS Pro peut demander de redéfinir la source.")
    rapport.info(ou + " > source", f"Requête SQL écrite en couche de requête (clé « {cle} », géométrie « {geom} ») : la vérifier dans ArcGIS Pro.")
    return {"type": "CIMSqlQueryDataConnection", "workspaceConnectionString": ecrire_chaine_arcgis(chaine),
            "workspaceFactory": entree["lyrx"]["workspaceFactory"], "dataset": jeu, "datasetType": "esriDTFeatureClass",
            "sqlQuery": couche.source.requete, "oIDFields": cle,
            "queryFields": [{"name": cle, "type": "esriFieldTypeOID"}, champ_geometrie],
            **({"geometryType": genre} if genre else {}),
            **({"spatialStorageType": fichier["stockage"]} if fichier else {}),
            **({"srid": srid, "spatialReference": reference} if reference else {})}


def ecrire_qgis(cat: Catalogue, rapport: Rapport, couche: Couche, ou: str) -> tuple[str, str]:
    s = couche.source
    if s.chemin_qgis and s.fournisseur_qgis:
        chemin, fournisseur = s.chemin_qgis, s.fournisseur_qgis
        entree = next((e for e in cat.sources["sources"] if (e.get("qgis") or {}).get("fournisseur") == fournisseur and e.get("base")), None)
        if entree is None and couche.filtre:
            chemin += "|subset=" + couche.filtre
        return fournisseur, chemin  # adresse QGIS d'origine, filtre « sql= » compris pour une base
    entree = _entree(cat, s.type)
    if entree is None or not entree.get("qgis") or s.a_reconnecter or not s.jeu:
        rapport.avertir(ou + " > source", f"Source de données à reconnecter dans QGIS (clic droit sur la couche, « Changer la source de données… »). Jeu : « {s.jeu or '?'} ».")
        chemin, fournisseur = (s.jeu or couche.nom), "ogr"
    elif entree.get("base"):
        return entree["qgis"]["fournisseur"], _adresse_base(cat, rapport, entree, couche, ou)
    else:
        fournisseur = entree["qgis"]["fournisseur"]
        if entree.get("service"):
            adresse = f"url='{s.connexion['url']}/{s.connexion['couche']}'"
            return fournisseur, adresse + (f" sql={couche.filtre}" if couche.filtre else "")
        if entree.get("texte"):
            return fournisseur, _adresse_texte(couche)
        chemin = entree["qgis"]["motif"].format(dossier=s.dossier or ".", jeu=s.jeu)
        if s.requete:
            requete = requetes.enveloppe(s.requete, couche.filtre) if couche.filtre else s.requete
            return fournisseur, chemin + "|subset=" + requete
    if couche.filtre:
        chemin += "|subset=" + couche.filtre
    return fournisseur, chemin


def _adresse_texte(couche: Couche) -> str:
    s, c = couche.source, couche.source.connexion
    chemin = s.jeu if s.dossier in (None, "", ".") else f"{s.dossier}/{s.jeu}"
    absolu = re.match(r"(?i)[a-z]:|/", chemin)
    chemin = quote(chemin[2:] if chemin.startswith("./") else chemin, safe="/:.")
    debut = "file:" + (("//" if chemin.startswith("//") else "///") if absolu else "./")
    reglages = {"type": "csv", **({"delimiter": "\\t"} if s.jeu.lower().endswith((".txt", ".tsv", ".tab")) else {}),
                "detectTypes": "yes", "xField": c["x"], "yField": c["y"], **({"crs": "EPSG:" + c["srid"]} if c.get("srid") else {}),
                **({"subset": couche.filtre} if couche.filtre else {})}
    return debut + chemin.lstrip("/") + "?" + "&".join(f"{k}={quote(v, safe=':')}" for k, v in reglages.items())


def _adresse_base(cat: Catalogue, rapport: Rapport, entree: dict, couche: Couche, ou: str) -> str:
    b = entree["base"]
    c = {**b.get("defauts", {}), **couche.source.connexion}
    morceaux = []
    for cle_qgis, cle in b.get("cles_qgis", {}).items():
        if c.get(cle):
            morceaux.append(f"{cle_qgis}={_guillemets(c[cle])}" if cle_qgis in ("dbname", "user", "key") else f"{cle_qgis}={c[cle]}")
        elif cle == "utilisateur" and c.get("authentification") == "base":
            morceaux.append(f"{cle_qgis}=''")  # sans utilisateur enregistré : QGIS le demandera
    morceaux += [f"{k}={v}" for k, v in b.get("fixe_qgis", {}).items()]
    if couche.source.requete:
        table = '"(%s)"' % couche.source.requete.strip().rstrip(";").replace("\\", "\\\\").replace('"', '\\"')
        if not c.get("cle"):
            rapport.avertir(ou + " > source", "Requête SQL sans clé connue : choisir la colonne clé dans QGIS.")
    else:
        table = '"%s"' % c["table"].replace('"', '""')
        if c.get("schema"):
            table = '"%s".' % c["schema"].replace('"', '""') + table
    if c.get("colonne_geometrie"):
        table += f" ({c['colonne_geometrie']})"
    morceaux.append(f"table={table}")
    morceaux.append("sql=" + (couche.filtre or ""))
    if c.get("authentification") == "base":
        rapport.info(ou + " > source", f"Connexion gardée ({entree['pivot']}, base « {c.get('base', '?')} », table « {couche.source.jeu} ») ; "
                                       "le mot de passe n'est pas recopié : QGIS le demandera."
                     + (" " + b["remarque_qgis"] if b.get("remarque_qgis") else ""))
    return " ".join(morceaux)


# == coche « Garder la source de données » =====================================
def anonymiser(couche: Couche) -> None:
    """Coche décochée : la source se réduit au nom du jeu de données, à reconnecter."""
    s = couche.source
    jeu = s.jeu or couche.nom
    couche.source = Source(jeu=jeu, a_reconnecter=True)
    if couche.service is not None:
        couche.service.adresse = ""
