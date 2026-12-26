"""Cartes de chaleur : « heatmapRenderer » de QGIS ⇄ « CIMHeatMapRenderer » d'ArcGIS Pro."""
from __future__ import annotations

import re
# Contrôle de sécurité (B405) : éléments seulement ; la lecture passe par xml_sur.lire
import xml.etree.ElementTree as ET  # nosec B405

from . import rampes
from .modele import Chaleur
from .proprietes import Convertisseur

_SEUIL = 0.001  # position du début réel de la rampe, après la densité nulle
_CHAMP = re.compile(r'\s*(?:"((?:[^"]|"")+)"|([A-Za-z_]\w*))\s*')
# Anciens fichiers QGIS : l'unité est un numéro
_UNITES = {"0": "MM", "1": "MapUnit", "2": "Pixel", "4": "Point", "5": "Inch", "7": "MetersInMapUnits"}
_CALCUL = ("Carte de chaleur : chaque logiciel cale les couleurs sur la plus forte densité à l'écran, avec son propre calcul ; "
           "étendue et force des taches à vérifier.")


def lire_lyrx(conv: Convertisseur, r: dict, ou: str) -> Chaleur:
    conv.rapport.avertir(ou, _CALCUL)
    if r.get("autoAdjustPixelIntensity") is False and r.get("maxPixelIntensity") or r.get("referenceScale"):
        conv.rapport.perte(ou, "Carte de chaleur : densité maximale fixée à la main non reprise, elle est calculée à l'écran.")
    rayon = r.get("radius")
    return Chaleur(float(rayon) if isinstance(rayon, (int, float)) and rayon > 0 else 10.0, r.get("field") or None,
                   rampes.lire_lyrx(conv, r.get("colorScheme"), ou))


def ecrire_lyrx(conv: Convertisseur, c: Chaleur) -> dict:
    r = {"colorScheme": rampes.ecrire_lyrx(conv, c.rampe), "radius": round(c.rayon, 4), "rendererQuality": 7,
         "heading": "", "minLabel": "", "maxLabel": "", "autoAdjustPixelIntensity": True}
    if c.champ:
        r["field"] = c.champ
    return r


def lire_qgis(conv: Convertisseur, r: ET.Element, ou: str) -> Chaleur:
    conv.rapport.avertir(ou, _CALCUL)

    def nombre(cle: str, defaut: float) -> float:
        try:
            return float(r.get(cle) or defaut)
        except ValueError:
            return defaut

    if nombre("max_value", 0) > 0:
        conv.rapport.perte(ou, "Carte de chaleur : densité maximale fixée à la main non reprise, elle est calculée à l'écran.")
    champ, poids = None, (r.get("weight_expression") or "").strip()
    if poids:
        m = _CHAMP.fullmatch(poids)
        if m:
            champ = m.group(1).replace('""', '"') if m.group(1) else m.group(2)
        elif re.fullmatch(r"\d+(\.\d+)?", poids) is None:  # un poids constant ne change rien au dessin
            conv.rapport.perte(ou, "Carte de chaleur : poids calculé par une expression non converti, chaque point compte pour un.",
                               "Calculer le poids dans un champ, puis choisir ce champ dans ArcGIS Pro.")
    unite = r.get("radius_unit")
    rayon = conv.vers_points(nombre("radius", 10), _UNITES.get(unite, unite), ou)
    rampe = rampes.lire_qgis(conv, r.find("colorramp"), ou)
    if len(rampe) > 2 and rampe[0][1][3] == 0 and rampe[1][0] <= _SEUIL and rampe[1][1][:3] == rampe[0][1][:3]:
        rampe = [[0.0, rampe[1][1]]] + rampe[2:]  # écrit par ecrire_qgis
    elif rampe[0][1][3]:
        conv.rapport.avertir(ou, "Carte de chaleur : QGIS peint toute la carte avec la première couleur, ArcGIS Pro ne dessine rien loin des points.")
    return Chaleur(round(rayon, 4), champ, rampe)


def ecrire_qgis(conv: Convertisseur, c: Chaleur) -> ET.Element:
    rayon, unite = conv.depuis_points(c.rayon)
    r = ET.Element("renderer-v2", type="heatmapRenderer", radius=rayon, radius_unit=unite,
                   radius_map_unit_scale="3x:0,0,0,0,0,0", max_value="0", quality="1", forceraster="0", enableorderby="0",
                   weight_expression='"%s"' % c.champ.replace('"', '""') if c.champ else "")
    rampe = c.rampe
    if rampe[0][1][3]:  # ArcGIS ne dessine rien là où la densité est nulle ; QGIS y mettrait la première couleur
        rampe = [[0.0, rampe[0][1][:3] + [0]], [_SEUIL, rampe[0][1]]] + rampe[1:]
    r.append(rampes.ecrire_qgis(conv, rampe))
    return r
