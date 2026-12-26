"""Quand rien n'est produit : une phrase qui dit ce qui s'est passé et quoi faire."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

_ARCHIVES = (b"PK\x03\x04", b"PK\x05\x06", b"7z\xbc\xaf", b"Rar!", b"\x1f\x8b")

ARCHIVE = ("Ce fichier est une archive (ZIP ou autre) : l'extraire, puis déposer les fichiers .lyrx, .qlr ou .qml "
           "qu'elle contient.")
LYR = ("Fichier .lyr d'ArcMap, que l'outil ne lit pas : l'ouvrir dans ArcGIS Pro, puis l'enregistrer en fichier de "
       "couche (.lyrx).")
FORMAT = ("Format non reconnu : seuls les fichiers .lyrx (ArcGIS Pro), .qlr et .qml (QGIS) sont convertis. "
          "Exporter la symbologie dans l'un de ces formats.")
VIDE = "Le fichier est vide : l'exporter de nouveau depuis le logiciel d'origine."
ILLISIBLE_LYRX = ("Fichier .lyrx illisible (abîmé ou incomplet) : l'enregistrer de nouveau depuis ArcGIS Pro "
                  "(clic droit sur la couche, « Partager » > « Enregistrer en tant que fichier de couche »).")
ILLISIBLE_QGIS = ("Fichier QGIS illisible (abîmé ou incomplet) : l'exporter de nouveau depuis QGIS (clic droit sur la "
                  "couche, « Exporter » > « Enregistrer comme fichier de définition de couche »).")
SANS_COUCHE_LYRX = ("Aucune couche d'entités vectorielles dans ce .lyrx (raster, annotation ou autre) : rien n'est "
                    "produit. Dans ArcGIS Pro, enregistrer en fichier de couche une couche d'entités (points, lignes "
                    "ou surfaces).")
SANS_COUCHE_QGIS = ("Aucune couche vectorielle dans ce fichier QGIS : rien n'est produit. Dans QGIS, exporter la "
                    "définition d'une couche vectorielle (points, lignes ou surfaces).")


def avant_lecture(donnees: bytes, nom_fichier: str) -> Optional[str]:
    """Ce qui empêche de lire le fichier, visible à son nom ou à ses premiers octets ; None s'il faut le lire."""
    ext = Path(nom_fichier).suffix.lower()
    if donnees[:4].startswith(_ARCHIVES) or ext in (".zip", ".7z", ".rar", ".gz", ".lpkx", ".qgz"):
        return ARCHIVE
    if ext == ".lyr":
        return LYR
    if ext not in (".lyrx", ".qlr", ".qml"):
        return FORMAT
    if not donnees.strip():
        return VIDE
    return None


def illisible(erreur: Exception, nom_fichier: str) -> Optional[str]:
    """Phrase pour un fichier mal formé ; None pour une autre erreur (son propre message est gardé)."""
    if type(erreur).__name__ not in ("JSONDecodeError", "ParseError", "UnicodeDecodeError"):
        return None
    return ILLISIBLE_LYRX if nom_fichier.lower().endswith(".lyrx") else ILLISIBLE_QGIS


def sans_couche(nom_fichier: str) -> str:
    return SANS_COUCHE_LYRX if nom_fichier.lower().endswith(".lyrx") else SANS_COUCHE_QGIS
