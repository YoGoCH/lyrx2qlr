"""Groupes de couches : ordre et imbrication, des deux côtés.

Le modèle neutre garde une liste plate de couches (la première est dessinée au-dessus) ; chacune porte le
chemin de ses groupes, du plus grand au plus petit (Couche.groupes)."""
from __future__ import annotations

import re
from typing import Any, Callable, Iterator, Optional

from .modele import Document, Groupe
from .rapport import Rapport


def numeroter(doc: Document) -> None:
    """Numéro de chaque groupe, dans l'ordre : deux groupes de même nom restent distincts."""
    rangs: dict[int, int] = {}
    for couche in doc.couches:
        for g in couche.groupes:
            g.rang = rangs.setdefault(id(g), len(rangs) + 1)


def parcourir(doc: Document, racine: Any, creer: Callable[[Any, Groupe], Any]) -> Iterator[tuple[Any, Any]]:
    """Pour l'écriture : (couche, conteneur où la ranger). « creer(conteneur, groupe) » ouvre un sous-groupe."""
    ouverts: list[tuple[Groupe, Any]] = []
    for couche in doc.couches:
        commun = 0
        while commun < min(len(ouverts), len(couche.groupes)) and ouverts[commun][0] == couche.groupes[commun]:
            commun += 1
        del ouverts[commun:]
        for g in couche.groupes[commun:]:
            ouverts.append((g, creer(ouverts[-1][1] if ouverts else racine, g)))
        yield couche, (ouverts[-1][1] if ouverts else racine)


def ordre_lyrx(document: dict, definitions: list, rapport: Rapport) -> Iterator[tuple[dict, list[Groupe], list[dict]]]:
    """Couches d'un .lyrx dans l'ordre du panneau « Contenu » : (définition, groupes, définitions de ces groupes)."""
    definitions = [d for d in definitions if isinstance(d, dict)]
    par_uri = {d["uRI"]: d for d in definitions if isinstance(d.get("uRI"), str)}
    vues: set[int] = set()

    def descendre(d: Optional[dict], chemin: list, parents: list, profondeur: int):
        if d is None or id(d) in vues or profondeur > 50:
            return
        vues.add(id(d))
        enfants = d.get("layers") if d.get("type") != "CIMFeatureLayer" else None
        if d.get("type") != "CIMGroupLayer":
            yield d, chemin, parents
        if isinstance(enfants, list):
            g = Groupe(re.sub(r"[\x00-\x1f]+", " ", d.get("name") or "") or "groupe", bool(d.get("visibility", True)), bool(d.get("expanded", False)))
            for uri in enfants:
                yield from descendre(par_uri.get(uri) if isinstance(uri, str) else None, chemin + [g], parents + [d], profondeur + 1)

    racines = document.get("layers")
    for uri in racines if isinstance(racines, list) else []:
        yield from descendre(par_uri.get(uri) if isinstance(uri, str) else None, [], [], 0)
    # Fichier dont l'arbre est absent ou incomplet : les couches restantes, dans l'ordre du fichier.
    enfants = {u for d in definitions if isinstance(d.get("layers"), list) for u in d["layers"] if isinstance(u, str)}
    for d in [x for x in definitions if x.get("uRI") not in enfants] + definitions:
        yield from descendre(d, [], [], 0)


def heriter(couche, parents: list[dict], rapport: Rapport, ou: str) -> None:
    """Plage d'échelles et transparence des groupes ArcGIS : QGIS ne les a pas sur un groupe, la couche les reçoit."""
    opacite = 1.0
    for g in parents:
        if 0 < float(g.get("minScale") or 0) < 1e8:  # au-delà : sans limite pour QGIS
            couche.echelle_min = min(couche.echelle_min or float("inf"), float(g["minScale"]))
        if g.get("maxScale"):
            couche.echelle_max = max(couche.echelle_max or 0.0, float(g["maxScale"]))
        opacite *= 1 - float(g.get("transparency") or 0) / 100
    if opacite < 1:
        couche.opacite = round(couche.opacite * opacite, 4)
        rapport.avertir(ou, "Transparence du groupe reportée sur chaque couche : là où elles se recouvrent, celles du dessous se voient à travers.")


def ordre_qgis(racine) -> dict[str, tuple[int, list[Groupe]]]:
    """Arbre des couches d'un .qlr : identifiant → (rang dans l'arbre, groupes)."""
    resultat: dict[str, tuple[int, list[Groupe]]] = {}

    def descendre(noeud, chemin: list[Groupe], profondeur: int) -> None:
        for n in noeud:
            if n.tag == "layer-tree-layer":
                resultat.setdefault(n.get("id"), (len(resultat), chemin))
            elif n.tag == "layer-tree-group" and profondeur < 50:
                nom = n.get("name") or ""
                g = [Groupe(nom, n.get("checked", "Qt::Checked") != "Qt::Unchecked", n.get("expanded", "1") == "1")] if nom else []
                descendre(n, chemin + g, profondeur + 1)

    descendre(racine, [], 0)
    return resultat
