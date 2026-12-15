"""Lot 2 : essai à plusieurs échelles (du plan cadastral au canton entier).

Une symbologie peut être juste au 1:5 000 et casser en dézoomant : marqueurs plus grands que les
surfaces, traits trop fins, seuils de visibilité, simplification des formes… Chaque dessin croisé est
donc refait à une série d'échelles fixes, centrées :

- sur la zone la plus dessinée de l'image principale, pour les échelles plus grandes qu'elle (1:500…) ;
- sur l'étendue des données, pour les échelles plus petites (canton entier).

Les images s'appellent `<nom>@<échelle>.avant.png` / `.apres.png`, avec leur `<nom>@<échelle>.emprise.json` ;
`comparer.py` les traite comme les autres. À ces échelles, les seuils de visibilité des couches sont
respectés (ils font partie de ce qu'on vérifie).

Module en bibliothèque standard : importé par `dessin_qgis.py` et `dessin_arcgis.py`.
"""
from __future__ import annotations

import json
from pathlib import Path

# 1:500 (plan de quartier) → 1:500 000 (canton de Vaud entier, ~100 km sur 800 pixels à 96 dpi)
PAR_DEFAUT = (500, 5000, 25000, 100000, 500000)
METRES_PAR_DEGRE = 111320.0


def lire(texte: str | None) -> tuple[int, ...]:
    """« defaut » ou « 500,5000,… » ; vide = pas d'essai à plusieurs échelles."""
    if not texte:
        return ()
    if texte.strip().lower() in ("defaut", "défaut", "oui"):
        return PAR_DEFAUT
    return tuple(int(float(x)) for x in texte.replace(" ", "").split(",") if x)


def nom_echelle(nom: str, echelle: int) -> str:
    return f"{nom}@{echelle}"


def emprise(echelle: int, principale: dict, donnees: tuple[float, float, float, float],
            geographique: bool = False) -> dict:
    """Emprise de même taille d'image que `principale`, à l'échelle 1:`echelle`."""
    l_img, h_img, dpi = principale["largeur"], principale["hauteur"], principale["dpi"]
    unite = METRES_PAR_DEGRE if geographique else 1.0
    largeur = l_img / dpi * 0.0254 * echelle / unite
    hauteur = h_img / dpi * 0.0254 * echelle / unite
    actuelle = principale.get("echelle") or (principale["xmax"] - principale["xmin"]) * unite / (l_img / dpi * 0.0254)
    if echelle < actuelle and "zoom" in principale:
        z = principale["zoom"]
        cx, cy = (z["xmin"] + z["xmax"]) / 2, (z["ymin"] + z["ymax"]) / 2
    else:
        cx, cy = (donnees[0] + donnees[2]) / 2, (donnees[1] + donnees[3]) / 2
    e = {k: principale[k] for k in ("wkt", "largeur", "hauteur", "dpi") if k in principale}
    e.update(xmin=cx - largeur / 2, ymin=cy - hauteur / 2, xmax=cx + largeur / 2, ymax=cy + hauteur / 2,
             echelle=echelle, essai_echelle=True)
    return e


def emprises_notees(sortie: Path, nom: str) -> list[tuple[int, dict]]:
    """Emprises déjà notées par le dessin « avant » (pour le dessin « après »)."""
    res = []
    for f in sortie.glob(f"{nom}@*.emprise.json"):
        try:
            res.append((int(f.name[len(nom) + 1:].split(".")[0]), json.loads(f.read_text(encoding="utf-8"))))
        except ValueError:
            continue
    return sorted(res)
