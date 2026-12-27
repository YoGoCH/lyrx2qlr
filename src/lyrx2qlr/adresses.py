"""Adresses et chaînes de connexion sans secret : une seule façon de les nettoyer, pour toutes les sources.

- `nettoyer_adresse` : adresse web ou chemin de fichier avec des paramètres (« https://moi:x@h/w?token=y »).
- `nettoyer_connexion` : clés et valeurs (« dbname='b' password='x' table="t" sql=… »).
- `nettoyer_source` : adresse complète d'une couche QGIS, selon son fournisseur.

Un filtre ou une requête SQL n'est jamais modifié : un champ peut s'appeler « token » ou « password ». S'il contient
un vrai secret de connexion (`requete_secrete`), l'appelant abandonne la source. Les noms des paramètres secrets
sont dans catalogues/raster.json (« parametres_secrets » et « morceaux_secrets »).
"""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import quote, unquote

_WEB = re.compile(r"\b(?!file:)[a-z][a-z0-9+.-]{0,30}://", re.I)
_IDENTIFIANTS = re.compile(r"(\b[a-z][a-z0-9+.-]{0,30}://)[^/?#|]*@", re.I)
# mot de passe avec un « / », « ? » ou « # » non codé ; « serveur:8080/a@b » n'en est pas un
_IDENTIFIANTS_MAL_CODES = re.compile(r"(\b[a-z][a-z0-9+.-]{0,30}://)[^/?#@]*:(?!\d+(?:[/?#]|$))[^|]{0,2000}@", re.I)
_CLE = re.compile(r"([A-Za-z_][\w:.-]*)\s*=\s*")
_CLE_SUIVANTE = re.compile(r"(?<=\s)[A-Za-z_][\w:.-]*\s*=")
_MOT = re.compile(r"\S+")
_APOSTROPHES = re.compile(r"'(?:[^'\\]|\\.)*(?:'|$)", re.S)
_GUILLEMETS = re.compile(r'"(?:[^"\\]|\\.|"")*(?:"|$)', re.S)
_NU = re.compile(r"(?:\\.|[^\s\\])*", re.S)
_COLONNE = re.compile(r"\s*\([^()]*\)")
_PREFIXE = re.compile(r"\s*(PG|MSSQL|MYSQL|OCI|ODBC|PGEO|MONGODB(?:V3)?):(?!//)", re.I)
_TEXTES = re.compile(r"""'(?:[^']|'')*'|"(?:[^"]|"")*"|(\$\w*\$).*?\1""", re.S)
_SECRET_DANS_TEXTE = re.compile(r"""(?:^|[\s;?&,'"$(])(?:password|passwd|pwd|token|access_token|secret)\s*=\s*[^\s%'";]"""
                                r"""|://[^/\s:@]*:[^/\s@]+@|\bOCI:[^/@\s]*/[^@\s]*@""", re.I)
SQL = ("sql", "table", "filter", "subset")


def est_secret(cat, nom: str, connexion: bool = False) -> bool:
    """Nom de paramètre dont la valeur n'est jamais recopiée. Dans une connexion, l'utilisateur et la clé
    primaire (« user », « key ») restent."""
    nom = re.sub(r"[-_.\s]", "", unquote(nom)).lower()
    return any(m in nom for m in cat.raster["morceaux_secrets"]) or (
        not connexion and nom in {re.sub(r"[-_.]", "", p) for p in cat.raster["parametres_secrets"]})


def nettoyer_adresse(cat, texte: str, _niveau: int = 0) -> str:
    """Adresse sans identifiants, sans partie après « # » (adresse web) ni paramètre secret."""
    texte = _IDENTIFIANTS.sub(r"\1", _IDENTIFIANTS_MAL_CODES.sub(r"\1", (texte or "").strip()))
    base, diese, fragment = texte.partition("#")
    if diese and (_WEB.search(base) or any(est_secret(cat, m.partition("=")[0]) for m in re.split("[&;?]", fragment) if "=" in m)):
        texte = base
    morceaux = re.split(r"([?&;])", texte)
    sortie, debut = [morceaux[0]], False  # debut : « ? » écrit, premier paramètre à venir
    for separateur, p in zip(morceaux[1::2], morceaux[2::2]):
        nom, egal, valeur = p.partition("=")
        garde = not (egal and est_secret(cat, nom))
        if garde and re.search(r"://|%3A%2F%2F", valeur, re.I) and nom.lower() not in SQL:
            clair = unquote(valeur)
            propre = nettoyer_adresse(cat, clair, _niveau + 1) if _niveau < 5 else ""
            if propre != clair:
                p = f"{nom}={quote(propre, safe='')}"
        if garde:
            sortie.append(("" if debut else separateur) + p)
            debut = False
        elif separateur == "?":
            sortie.append("?")
            debut = True
    return "".join(sortie)


def _fin_table(texte: str, i: int) -> int:
    """Fin de « "schéma"."table" (géométrie) », « "(SELECT …)" (géométrie) » ou « (SELECT …) »."""
    if texte[i:i + 1] == "(":
        niveau = 0
        apostrophe = False
        while i < len(texte):
            c = texte[i]
            i += 1
            if c == "'":
                apostrophe = not apostrophe
            elif not apostrophe:
                niveau += 1 if c == "(" else -1 if c == ")" else 0
                if not niveau:
                    break
    else:
        while True:
            i = (_GUILLEMETS if texte[i:i + 1] == '"' else _NU).match(texte, i).end()
            suite = re.compile(r'\s*\.\s*(?=")').match(texte, i)
            if not suite:
                break
            i = suite.end()
    colonne = _COLONNE.match(texte, i)
    return colonne.end() if colonne else i


def nettoyer_connexion(cat, texte: str) -> tuple[str, list[str]]:
    """(connexion sans secret, morceaux SQL qu'elle contient, inchangés)."""
    texte = texte or ""
    sortie: list[str] = []
    sql: list[str] = []
    i, n = 0, len(texte)
    while i < n:
        debut = i
        while i < n and texte[i].isspace():
            i += 1
        m = _CLE.match(texte, i)
        if not m:
            mot = _MOT.match(texte, i)
            i = mot.end() if mot else n
            sortie.append(texte[debut:i])
            continue
        nom, i = m.group(1), m.end()
        if nom.lower() == "sql":
            sql.append(texte[i:])
            sortie.append(texte[debut:])
            break
        if nom.lower() == "table":
            fin = _fin_table(texte, i)
            sql.append(texte[i:fin])
            sortie.append(texte[debut:fin])
            i = fin
            continue
        q = texte[i:i + 1]
        fin = (_APOSTROPHES if q == "'" else _GUILLEMETS if q == '"' else _NU).match(texte, i).end()
        if est_secret(cat, nom, connexion=True):  # et tout ce qui traîne jusqu'à la clé suivante
            suivante = _CLE_SUIVANTE.search(texte, fin)
            i = suivante.start() if suivante else n
            sortie.append(" " if sortie and suivante else "")
            continue
        valeur = texte[i:fin]
        if nom.lower() in SQL:
            sql.append(re.sub(r"\\(.)", r"\1", valeur.strip("'\"")))
        elif "://" in valeur or _SECRET_DANS_TEXTE.search(valeur) or "%3a%2f%2f" in valeur.lower():
            cite = q if q in ("'", '"') and q else ""
            interieur = valeur[1:-1] if cite and len(valeur) > 1 and valeur.endswith(q) else valeur.strip(q) if cite else valeur
            propre = nettoyer_adresse(cat, interieur)
            valeur = cite + ("" if _SECRET_DANS_TEXTE.search(propre) else propre) + cite
        sortie.append(texte[debut:i] + valeur)
        i = fin
    return "".join(sortie).rstrip(" ") if not sql else "".join(sortie), sql


def nettoyer_source(cat, texte: str, fournisseur: str) -> tuple[str, list[str]]:
    """Adresse d'une couche QGIS → (adresse sans secret, filtres et requêtes qu'elle contient, inchangés)."""
    texte = texte or ""
    if fournisseur == "delimitedtext":
        m = re.search(r"[?&]subset=([^&]*)", texte)
        if not m:
            return nettoyer_adresse(cat, texte), []
        suite = nettoyer_adresse(cat, "?" + texte[m.end():].lstrip("&"))[1:]
        return nettoyer_adresse(cat, texte[:m.start()]) + m.group() + ("&" + suite if suite else ""), [unquote(m.group(1))]
    if fournisseur != "ogr" and _CLE.match(texte.lstrip()):
        return nettoyer_connexion(cat, texte)
    tete, filtre, sql = texte.partition("|subset=")
    morceaux = tete.split("|")
    prefixe = _PREFIXE.match(morceaux[0])
    if prefixe:
        morceaux[0] = _nettoyer_prefixe(cat, prefixe, morceaux[0])
    else:
        morceaux[0] = nettoyer_adresse(cat, morceaux[0])
    options = [m for m in morceaux[1:] if not m.lower().startswith("credential:")
               and not est_secret(cat, re.sub(r"(?i)^option:", "", m).partition("=")[0] if "=" in m else "", connexion=True)]
    return "|".join(morceaux[:1] + options) + filtre + sql, [sql] if filtre else []


def _nettoyer_prefixe(cat, prefixe: re.Match, texte: str) -> str:
    """Bases lues par GDAL : « PG:dbname=… », « MSSQL:server=…;pwd=… », « MYSQL:base,password=… », « OCI:moi/x@base »."""
    genre, reste = prefixe.group(1).upper(), texte[prefixe.end():]
    if genre == "OCI":
        return prefixe.group() + reste.rpartition("@")[2]
    if genre == "PG":
        return prefixe.group() + nettoyer_connexion(cat, reste)[0]
    separateur = "," if genre == "MYSQL" else ";"
    return prefixe.group() + separateur.join(
        nettoyer_adresse(cat, m) for m in reste.split(separateur) if not est_secret(cat, m.partition("=")[0], connexion=True))


def requete_secrete(cat, sql: Optional[str]) -> bool:
    """Vrai si un texte de la requête porte un secret de connexion (« dblink('… password=x', …) »)."""
    return any(_SECRET_DANS_TEXTE.search(m.group()) for m in _TEXTES.finditer(sql or ""))


def montrer(cat, texte: str) -> str:
    """Adresse nettoyée, à montrer dans le rapport : sans configuration d'authentification ni utilisateur."""
    return re.sub(r"\s?\b(?:authcfg|username|user|uid)\s*=\s*(?:'[^']*'|[^\s;&|]*)", "", texte[:500], flags=re.I).strip()
