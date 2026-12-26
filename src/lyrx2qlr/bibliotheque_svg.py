"""Symboles SVG nommés, sans leur contenu, par un fichier QGIS.

La conversion elle-même n'ouvre aucun fichier : l'appelant (ligne de commande, extension, page web) lui
passe un « résolveur », une fonction qui reçoit le nom écrit dans le fichier QGIS et renvoie le contenu
du SVG, ou None s'il est introuvable. Ce module fournit les résolveurs usuels.

Le nom vient d'un fichier qui n'est pas forcément sûr : une adresse web ou un chemin réseau
(« \\\\serveur\\... », qui enverrait les identifiants Windows) n'est jamais ouvert, et un résolveur de
dossiers ne lit que des .svg placés sous un dossier que l'utilisateur a désigné.
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterable, Optional

Resolveur = Callable[[str], Optional[bytes]]

TAILLE_MAX = 1_000_000  # octets d'un SVG
_INTROUVABLE = re.compile(r"Symbole SVG « (.*?) » introuvable")  # message de lecture_qlr


def est_distant(nom: str) -> bool:
    """Adresse (« http:// », « file:// », « data: ») ou chemin réseau : jamais ouvert."""
    texte = nom.strip().replace("\\", "/")
    return "://" in texte or texte.startswith("//") or texte.lower().startswith("data:")


def est_reseau(nom: str) -> bool:
    """Chemin réseau (« \\\\serveur\\partage\\… »). Le chemin n'est jamais ouvert ni transmis à un résolveur."""
    texte = nom.strip().replace("\\", "/")
    return texte.startswith("//") and "://" not in texte


def noms_manquants(rapport) -> list[str]:
    """Noms des SVG qu'un rapport de conversion dit introuvables (la page les redemande)."""
    return sorted({m.group(1) for m in (_INTROUVABLE.match(e.message) for e in rapport.entrees) if m})


def nom_court(nom: str) -> str:
    """Dernier morceau d'un chemin ou d'une adresse : le seul qu'on montre dans le rapport."""
    texte = nom.strip().replace("\\", "/")
    if "://" in texte:
        texte = re.split(r"[?#]", texte)[0]
    return texte.rstrip("/").rsplit("/", 1)[-1]


def dans_les_dossiers(dossiers: Iterable[str | Path]) -> Resolveur:
    """Cherche dans ces dossiers, dans l'ordre : le chemin écrit (relatif, ou absolu s'il est sous le
    dossier), puis le seul nom du fichier."""
    bases = [os.path.abspath(d) for d in dossiers if str(d)]

    def chercher(nom: str) -> Optional[bytes]:
        texte = nom.strip().replace("\\", "/")
        court = texte.rsplit("/", 1)[-1]
        if est_distant(texte) or not court.lower().endswith(".svg") or ":" in court or "\0" in texte:
            return None
        absolu = texte.startswith("/") or re.match(r"[A-Za-z]:", texte) is not None
        for base in bases:
            if absolu:
                # Comparaison des textes d'abord : un chemin hors du dossier n'est même pas regardé
                prefixe = os.path.normcase(os.path.join(base, ""))
                essais = [texte] if os.path.normcase(os.path.normpath(texte)).startswith(prefixe) else []
            else:
                essais = [] if ":" in texte else [texte]
            for essai in [*essais, court]:
                contenu = _lire(Path(base), essai)
                if contenu is not None:
                    return contenu
        return None

    return chercher


@lru_cache(maxsize=64)
def _resolu(dossier: Path) -> Path:
    """Dossier de symboles résolu une seule fois (chaque fichier demandé l'est toujours à part)."""
    return dossier.resolve()


def _lire(base: Path, essai: str) -> Optional[bytes]:
    """Contenu du fichier s'il est bien sous « base » une fois le chemin résolu (liens et « .. »)."""
    try:
        racine = _resolu(base)
        chemin = (racine / essai).resolve()
        if not chemin.is_relative_to(racine) or chemin.suffix.lower() != ".svg" or not chemin.is_file():
            return None
        with open(chemin, "rb") as f:
            return f.read(TAILLE_MAX + 1)  # un octet de trop : l'appelant le refuse et le dit
    except (OSError, ValueError, RuntimeError):
        return None


def en_memoire(fichiers: dict[str, bytes]) -> Resolveur:
    """Fichiers déjà lus (ceux déposés dans la page web) : retrouvés par leur nom, sans les dossiers."""
    par_nom = {nom_court(nom).lower(): contenu for nom, contenu in fichiers.items()}

    def chercher(nom: str) -> Optional[bytes]:
        return None if est_distant(nom) else par_nom.get(nom_court(nom).lower())

    return chercher


def a_la_suite(*resolveurs: Optional[Resolveur]) -> Optional[Resolveur]:
    """Plusieurs résolveurs essayés dans l'ordre ; None s'il n'y en a aucun."""
    choisis = [r for r in resolveurs if r is not None]
    if not choisis:
        return None

    def chercher(nom: str) -> Optional[bytes]:
        for r in choisis:
            contenu = r(nom)
            if contenu is not None:
                return contenu
        return None

    return chercher
