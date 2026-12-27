"""Requêtes SQL (couches de requête), services web et texte délimité : de quoi les reconnaître dans les
deux formats. Les adresses et les secrets sont dans adresses.py.

- Couche de requête ArcGIS (CIMSqlQueryDataConnection) ⇄ « table=(SELECT …) » d'une base QGIS, ou
  « |subset=SELECT … » d'un fichier GeoPackage / SQLite. Une requête « simple » (des colonnes d'une
  seule table, avec ou sans WHERE) devient la table elle-même et un filtre.
"""
from __future__ import annotations

import re
from typing import Optional

# == requêtes SQL ===============================================================
_NOM = r'(?:"[^"]+"|\[[^\]]+\]|`[^`]+`|[\w$#]+)'
_SIMPLE = re.compile(rf"\s*select\s+(?:\*|{_NOM}(?:\s*,\s*{_NOM})*)\s+from\s+({_NOM}(?:\s*\.\s*{_NOM}){{0,2}})"
                     r"(?:\s+where\s+(.+?))?\s*;?\s*", re.I | re.S)
_COMPLEXE = re.compile(r"\b(?:select|union|intersect|except|group\s+by|order\s+by|having|limit|join|offset|fetch)\b|;", re.I)
_CHAINES = re.compile(r"'(?:[^']|'')*'")


def nom_nu(nom: str) -> str:
    nom = nom.strip()
    return nom[1:-1] if nom[:1] in '"[`' else nom


def parties_table(nom: str) -> list[str]:
    """« base.schéma.table » → ["base", "schéma", "table"], guillemets retirés."""
    return [nom_nu(p) for p in re.findall(_NOM, nom)]


def simple(requete: str) -> Optional[tuple[list[str], Optional[str]]]:
    """(parties du nom de table, clause WHERE) si la requête ne fait que lire une table ; sinon None."""
    m = _SIMPLE.fullmatch(requete or "")
    if not m:
        return None
    ou = m.group(2)
    if ou and _COMPLEXE.search(_CHAINES.sub("''", ou)):
        return None
    return parties_table(m.group(1)), ou.strip() if ou else None


def premiere_table(requete: str) -> str:
    """Nom de la première table lue : sert à nommer le jeu de données."""
    noms = re.findall(rf"\bfrom\s+({_NOM}(?:\s*\.\s*{_NOM}){{0,2}})", requete or "", re.I)
    return parties_table(noms[0])[-1] if noms else "requete_sql"


def enveloppe(requete: str, filtre: str) -> str:
    """Requête et filtre réunis (fichier QGIS : « |subset= » ne prend qu'un des deux)."""
    # Texte écrit dans le fichier converti, avec la requête et le filtre du fichier lu : rien n'est exécuté ici.
    return f"SELECT * FROM ({requete.strip().rstrip(';')}) AS requete WHERE {filtre}"  # nosec B608


def decouper_table_requete(adresse: str) -> Optional[tuple[str, Optional[str], str]]:
    """« … table="(SELECT …)" (géométrie) … » ou « table=(SELECT …) » → (requête, géométrie, reste)."""
    m = re.search(r'\btable\s*=\s*("?)\s*\(', adresse)
    if not m:
        return None
    cite = m.group(1)
    debut = m.end()
    niveau, i, apostrophe = 1, debut, False
    while i < len(adresse) and niveau:
        c = adresse[i]
        if c == "'":
            apostrophe = not apostrophe
        elif not apostrophe:
            niveau += 1 if c == "(" else -1 if c == ")" else 0
        i += 1
    if niveau:
        return None
    requete = adresse[debut: i - 1].strip()
    if cite:
        if adresse[i: i + 1] != '"':
            return None
        requete = re.sub(r'\\(["\\])', r"\1", requete).replace('""', '"')
        i += 1
    geometrie = None
    g = re.match(r"\s*\(\s*([^()]*?)\s*\)", adresse[i:])
    if g:
        geometrie = g.group(1) or None
        i += g.end()
    return requete, geometrie, adresse[: m.start()] + " " + adresse[i:]
