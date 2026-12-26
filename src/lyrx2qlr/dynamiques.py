"""Propriétés calculées pour chaque entité : QGIS (« définies par les données ») ⇄ ArcGIS Pro
(propriétés de symbole reliées à une expression Arcade, « primitiveOverrides »).

Ce qui est converti (catalogue symboles.json, « proprietes_dynamiques ») :
- une longueur (taille, épaisseur) donnée par un champ ou une expression, ou par l'assistant de taille
  de QGIS (échelle linéaire, surface, Flannery, exponentielle) ;
- une couleur donnée par l'assistant de rampe de couleurs de QGIS ;
- une couleur écrite en texte dans un champ ou donnée par une expression. Les deux logiciels ne lisent pas les
  mêmes écritures (« rgb(…) », « cmyk(…) » pour ArcGIS, « R,V,B,A » pour QGIS) : l'expression produite les traduit.

Dans ArcGIS, l'expression Arcade écrite commence par une ligne de commentaire « // lyrx2qlr {…} » qui garde
les réglages de l'assistant : la relecture retrouve ainsi exactement l'assistant de QGIS.
"""
from __future__ import annotations

import json
import re
from dataclasses import replace
# Contrôle de sécurité (B405) : ce module écrit du XML et n'en lit jamais (la lecture passe par xml_sur)
import xml.etree.ElementTree as ET  # nosec B405
from typing import Any, Optional

from . import syntaxe
from .modele import Dynamique
from .proprietes import Convertisseur, _texte_nombre

ENTETE = "// lyrx2qlr "


class NonConvertible(Exception):
    """La propriété ne peut pas être convertie ; le message dit pourquoi."""


def correspondances(cat, pivot: str) -> dict:
    return cat.d["symboles"].get("proprietes_dynamiques", {}).get("couches", {}).get(pivot, {})


def _n(x: float) -> str:
    return _texte_nombre(float(x), 6)


def _arrondi(x: Any) -> float:
    return round(float(x), 6)


def multiplier(dyn: Dynamique, k: float) -> Dynamique:
    """Même longueur calculée, multipliée par k (la taille d'un dessin ne se compte pas pareil des deux côtés)."""
    if k == 1:
        return dyn
    tr = dyn.transformation
    if tr is None:
        return replace(dyn, expression=f"({dyn.expression}) * {_n(k)}")
    if tr.get("sorte") != "taille":
        raise NonConvertible("la propriété n'est pas une longueur")
    return replace(dyn, transformation={**tr, **{cle: _arrondi(tr[cle] * k) for cle in ("min", "max", "nul")}})


# -- QGIS : lecture --------------------------------------------------------------------------------
def _option(el: ET.Element) -> Any:
    """Arbre <Option> de QGIS → valeurs Python (Map → dict, List → list, sinon le texte)."""
    t = el.get("type")
    if t == "Map":
        return {o.get("name"): _option(o) for o in el.findall("Option")}
    if t == "List":
        return [_option(o) for o in el.findall("Option")]
    return el.get("value")


def proprietes_qgis(couche: ET.Element) -> dict[str, dict]:
    """Propriétés définies par les données actives d'une couche de symbole QGIS, angle compris :
    nom → {"expression": texte QGIS, "transformateur": {"t": …, "d": {…}} ou None}."""
    trouvees: dict[str, dict] = {}
    dd = couche.find("data_defined_properties/Option")
    if dd is not None:
        props = (_option(dd) or {}).get("properties") or {}
        for nom, o in props.items() if isinstance(props, dict) else []:
            if not isinstance(o, dict) or str(o.get("active")).lower() != "true":
                continue
            if o.get("type") == "3":
                texte = o.get("expression")
            elif o.get("type") == "2" and o.get("field"):
                texte = '"' + o["field"].replace('"', '""') + '"'
            else:
                continue
            if texte and texte.strip():
                trouvees[nom] = {"expression": " ".join(texte.split()), "transformateur": o.get("transformer") or None}
    p = {x.get("k"): x.get("v") for x in couche.findall("prop")}
    for k, v in p.items():  # QGIS 2 : « nom_dd_active »
        if k.endswith("_dd_active") and v == "1":
            nom = k[:-len("_dd_active")]
            if p.get(f"{nom}_dd_useexpr") == "1":
                texte = p.get(f"{nom}_dd_expression")
            else:
                texte = '"' + p[f"{nom}_dd_field"].replace('"', '""') + '"' if p.get(f"{nom}_dd_field") else None
            if texte and texte.strip():
                trouvees.setdefault(nom, {"expression": " ".join(texte.split()), "transformateur": None})
    return trouvees


def depuis_qgis(conv: Convertisseur, brut: dict, type_prop: str, unite: Optional[str], ou: str) -> Dynamique:
    """Propriété QGIS (voir proprietes_qgis) → Dynamique ; unite = unité QGIS de la propriété dans la couche."""
    expression = brut["expression"]
    tr = brut.get("transformateur") or {}
    t, d = str(tr.get("t", "")), tr.get("d") or {}
    if type_prop == "longueur":
        facteur = conv.cat.unites["vers_points"].get(unite or conv.cat.unites.get("qgis_defaut_si_absente", "MM"))
        if facteur is None:
            raise NonConvertible("taille en unités de carte")
        if not tr:
            autre = _autre_unite(conv, expression, unite)
            return autre or Dynamique(expression=expression, unite=unite or "MM")
        if t not in ("0", "1"):
            raise NonConvertible("assistant de QGIS inconnu")
        try:
            if t == "1":
                echelle = conv.cat.d["symboles"]["proprietes_dynamiques"]["echelles_taille_qgis"].get(str(d.get("scaleType", "0")))
                if echelle is None:
                    raise NonConvertible("type d'échelle de taille inconnu")
                methode = echelle["methode"]
                exposant = echelle["exposant"] if echelle["exposant"] is not None else float(d.get("exponent") or 1)
                mini, maxi, nul = d.get("minSize"), d.get("maxSize"), d.get("nullSize")
            else:
                methode, exposant = "generique", float(d.get("exponent") or 1)
                mini, maxi, nul = d.get("minOutput"), d.get("maxOutput"), d.get("nullOutput")
            transformation = {"sorte": "taille", "methode": methode, "exposant": _arrondi(exposant),
                              "val_min": _arrondi(d.get("minValue") or 0), "val_max": _arrondi(d.get("maxValue") or 0),
                              "min": _arrondi(float(mini or 0) * facteur), "max": _arrondi(float(maxi or 0) * facteur),
                              "nul": _arrondi(float(nul or 0) * facteur)}
        except (TypeError, ValueError) as e:
            raise NonConvertible("assistant de taille illisible") from e
        return Dynamique(expression=expression, transformation=transformation)
    if type_prop == "couleur":
        if not tr:
            m = re.fullmatch(_modele_couleur(conv), expression, re.S)
            if m:
                return Dynamique(expression=m.group("v"), transformation={"sorte": "couleur_arcgis"})
            return Dynamique(expression=expression, transformation={"sorte": "couleur_qgis"})
        if t != "2":
            raise NonConvertible("couleur sans rampe de couleurs")
        rampe = d.get("colorramp") or {}
        props = rampe.get("properties") or {}
        if rampe.get("type") != "gradient" or not isinstance(props, dict):
            raise NonConvertible(f"rampe de couleurs « {rampe.get('type')} »")
        if props.get("spec") not in (None, "", "rgb"):
            conv.rapport.avertir(ou, f"Rampe de couleurs interpolée en « {props.get('spec')} » dans QGIS : interpolée en RVB dans ArcGIS Pro.")
        c1, c2 = conv.couleur_qgis_vers_pivot(props.get("color1")), conv.couleur_qgis_vers_pivot(props.get("color2"))
        if c1 is None or c2 is None:
            raise NonConvertible("rampe de couleurs illisible")
        arrets = [[0.0, c1]]
        for pos, couleur in re.findall(r"([\d.]+);(\d+,\d+,\d+,\d+)", props.get("stops") or ""):
            arrets.append([_arrondi(pos), conv.couleur_qgis_vers_pivot(couleur)])
        arrets.append([1.0, c2])
        try:
            transformation = {"sorte": "rampe", "val_min": _arrondi(d.get("minValue") or 0), "val_max": _arrondi(d.get("maxValue") or 0),
                              "arrets": arrets, "discret": props.get("discrete") == "1",
                              "nul": conv.couleur_qgis_vers_pivot(d.get("nullColor")) if d.get("nullColor") else None}
        except (TypeError, ValueError) as e:
            raise NonConvertible("rampe de couleurs illisible") from e
        return Dynamique(expression=expression, transformation=transformation)
    raise NonConvertible("type de propriété non pris en charge")


def _autre_unite(conv: Convertisseur, expression: str, unite: Optional[str]) -> Optional[Dynamique]:
    """« (valeur) * facteur », écrit par vers_qgis pour une longueur d'une autre unité → la valeur et son unité."""
    m = re.fullmatch(r"\((.*)\) \* ([\d.]+)", expression)
    if m is None or unite != conv.cat.unites["qgis_sortie"]:
        return None
    niveau = 0
    for c in m.group(1):  # « (a) + (b) * 2 » n'est pas de cette forme
        niveau += {"(": 1, ")": -1}.get(c, 0)
        if niveau < 0:
            return None
    vers_points = conv.cat.unites["vers_points"]
    for nom, facteur in vers_points.items():
        if facteur and nom != unite and _n(facteur / vers_points[unite]) == m.group(2):
            return Dynamique(expression=m.group(1), unite=nom)
    return None


def _modele_couleur(conv: Convertisseur) -> str:
    """Motif de l'expression QGIS écrite pour une couleur d'ArcGIS en texte (catalogue symboles.json)."""
    modele = conv.cat.d["symboles"]["proprietes_dynamiques"]["couleur_arcgis_en_qgis"]
    debut, *suite = modele.split("{v}")
    return re.escape(debut) + "(?P<v>.+?)" + "(?P=v)".join([re.escape(suite[0])] + [re.escape(x) for x in suite[1:]])


# -- QGIS : écriture -------------------------------------------------------------------------------
def _sous(parent: ET.Element, nom: Optional[str], type_: str, valeur: Optional[str] = None) -> ET.Element:
    attributs = {"type": type_}
    if nom is not None:
        attributs["name"] = nom
    if valeur is not None:
        attributs["value"] = valeur
    return ET.SubElement(parent, "Option", attributs)


def carte_proprietes_qgis(couche: ET.Element) -> ET.Element:
    """La carte « properties » des propriétés définies par les données de la couche (créée au besoin)."""
    dd = couche.find("data_defined_properties")
    if dd is None:
        dd = ET.SubElement(couche, "data_defined_properties")
        racine = _sous(dd, None, "Map")
        _sous(racine, "name", "QString", "")
        props = _sous(racine, "properties", "Map")
        _sous(racine, "type", "QString", "collection")
        return props
    return next(o for o in dd.iter("Option") if o.get("name") == "properties")


def vers_qgis(conv: Convertisseur, couche: ET.Element, nom_qgis: str, dyn: Dynamique, type_prop: str) -> None:
    """Écrit la propriété définie par les données dans la couche de symbole QGIS."""
    carte = _sous(carte_proprietes_qgis(couche), nom_qgis, "Map")
    _sous(carte, "active", "bool", "true")
    m = re.fullmatch(r'"((?:[^"]|"")+)"', dyn.expression.strip())
    tr = dyn.transformation
    expression = dyn.expression
    if tr and tr["sorte"].startswith("couleur_"):
        if tr["sorte"] == "couleur_arcgis":
            modele = conv.cat.d["symboles"]["proprietes_dynamiques"]["couleur_arcgis_en_qgis"]
            expression, m = modele.replace("{v}", expression), None
        tr = None
    sortie = conv.cat.unites["qgis_sortie"]
    par_point = 1 / conv.cat.unites["vers_points"][sortie]
    if type_prop == "longueur" and tr is None:
        facteur = conv.cat.unites["vers_points"].get(dyn.unite or "Point") or 1
        if abs(facteur * par_point - 1) > 1e-9:
            expression, m = f"({expression}) * {_n(facteur * par_point)}", None
    if m:
        _sous(carte, "field", "QString", m.group(1).replace('""', '"'))
    else:
        _sous(carte, "expression", "QString", expression)
    if tr:
        transfo = _sous(carte, "transformer", "Map")
        d = _sous(transfo, "d", "Map")
        if tr["sorte"] == "taille":
            echelles = conv.cat.d["symboles"]["proprietes_dynamiques"]["echelles_taille_qgis"]
            type_echelle = next((k for k, v in echelles.items() if v["methode"] == tr["methode"]), None)
            mini, maxi, nul = (_texte_nombre(tr[k] * par_point, conv.decimales) for k in ("min", "max", "nul"))
            if type_echelle is None:  # assistant générique
                for cle, val in (("exponent", _n(tr["exposant"])), ("maxOutput", maxi), ("maxValue", _n(tr["val_max"])),
                                 ("minOutput", mini), ("minValue", _n(tr["val_min"])), ("nullOutput", nul)):
                    _sous(d, cle, "double", val)
                _sous(transfo, "t", "int", "0")
            else:
                for cle, val in (("exponent", _n(tr["exposant"])), ("maxSize", maxi), ("maxValue", _n(tr["val_max"])),
                                 ("minSize", mini), ("minValue", _n(tr["val_min"])), ("nullSize", nul)):
                    _sous(d, cle, "double", val)
                _sous(d, "scaleType", "int", type_echelle)
                _sous(transfo, "t", "int", "1")
        else:
            rampe = _sous(d, "colorramp", "Map")
            _sous(rampe, "name", "QString", "[source]")
            props = _sous(rampe, "properties", "Map")
            arrets = tr["arrets"]
            _sous(props, "color1", "QString", conv.couleur_pivot_vers_qgis(arrets[0][1]))
            _sous(props, "color2", "QString", conv.couleur_pivot_vers_qgis(arrets[-1][1]))
            _sous(props, "discrete", "QString", "1" if tr.get("discret") else "0")
            _sous(props, "rampType", "QString", "gradient")
            if len(arrets) > 2:
                _sous(props, "stops", "QString", ":".join(f"{_n(p)};{conv.couleur_pivot_vers_qgis(c)}" for p, c in arrets[1:-1]))
            _sous(rampe, "type", "QString", "gradient")
            _sous(d, "maxValue", "double", _n(tr["val_max"]))
            _sous(d, "minValue", "double", _n(tr["val_min"]))
            _sous(d, "nullColor", "QString", conv.couleur_pivot_vers_qgis(tr["nul"]) if tr.get("nul") else "")
            _sous(d, "rampName", "QString", "")
            _sous(transfo, "t", "int", "2")
    _sous(carte, "type", "int", "2" if m else "3")


# -- ArcGIS : Arcade -------------------------------------------------------------------------------
def _moins(x: float) -> str:
    return f"+ {_n(-x)}" if x < 0 else f"- {_n(x)}"


def _rgba(c: list) -> str:
    return f'"rgba({int(c[0])},{int(c[1])},{int(c[2])},{_n(round(c[3] / 255, 4))})"'


def vers_arcade(conv: Convertisseur, dyn: Dynamique, type_prop: str, statique: Any, ou: str) -> str:
    """Dynamique → expression Arcade de la propriété du symbole (longueurs en points, couleurs « rgba(…) »)."""
    try:
        entree = conv.expr.arcade_depuis_qgis(dyn.expression)
    except syntaxe.ErreurSyntaxe as e:
        raise NonConvertible("expression non traduite en Arcade") from e
    tr = dyn.transformation
    if tr is None:
        if type_prop != "longueur":
            raise NonConvertible("couleur sans rampe de couleurs")
        facteur = conv.cat.unites["vers_points"].get(dyn.unite or "Point") or 1
        corps = entree if facteur == 1 else f"({entree}) * {_n(facteur)}"
        return ENTETE + json.dumps({"unite": dyn.unite or "Point"}, ensure_ascii=False) + "\n" + corps
    if tr["sorte"] == "couleur_arcgis":
        return entree
    lignes = [ENTETE + json.dumps(tr, ensure_ascii=False), f"var v = {entree};"]
    if tr["sorte"] == "couleur_qgis":  # texte de QGIS : « R,V,B », « R,V,B,A », « #AARRVVBB » ou un nom
        lignes += [
            f'if (IsEmpty(v)) {{ return {_rgba(statique or [0, 0, 0, 255])}; }}',
            'var c = Split(v, ",");',
            'var a = 1;',
            'if (Count(c) > 3) { a = Number(c[3]) / 255; }',
            'if (Count(c) > 2) { return "rgba(" + c[0] + "," + c[1] + "," + c[2] + "," + a + ")"; }',
            'if (Left(v, 1) == "#" && Count(v) == 9) { return "#" + Right(v, 6) + Mid(v, 1, 2); }',
            "return v;"]
        return "\n".join(lignes)
    etendue = tr["val_max"] - tr["val_min"]
    t = f"(Min(Max(v, {_n(tr['val_min'])}), {_n(tr['val_max'])}) {_moins(tr['val_min'])}) / {_n(etendue)}"
    if tr["sorte"] == "taille":
        lignes.append(f"if (IsEmpty(v)) {{ return {_n(tr['nul'])}; }}")
        if etendue <= 0:
            lignes.append(f"return {_n(tr['min'])};")
        else:
            puissance = t if tr["exposant"] == 1 else f"Pow({t}, {_n(tr['exposant'])})"
            lignes.append(f"return {_n(tr['min'])} + {_n(tr['max'] - tr['min'])} * {puissance};")
        return "\n".join(lignes)
    nul = tr.get("nul") or statique or tr["arrets"][0][1]
    lignes.append(f"if (IsEmpty(v)) {{ return {_rgba(nul)}; }}")
    lignes.append(f"var t = {t if etendue > 0 else '0'};")
    arrets = ", ".join(f"[{_n(p)}, {int(c[0])}, {int(c[1])}, {int(c[2])}, {_n(round(c[3] / 255, 4))}]" for p, c in tr["arrets"])
    lignes.append(f"var arrets = [{arrets}];")
    k = "IIf(t >= b[0], 1, 0)" if tr.get("discret") else "IIf(b[0] > a[0], (t - a[0]) / (b[0] - a[0]), 0)"
    lignes += [
        "var a = arrets[0];",
        "for (var i = 1; i < Count(arrets); i++) {",
        "  var b = arrets[i];",
        "  if (t <= b[0]) {",
        f"    var k = {k};",
        '    return "rgba(" + Round(a[1] + (b[1] - a[1]) * k) + "," + Round(a[2] + (b[2] - a[2]) * k) + "," + '
        'Round(a[3] + (b[3] - a[3]) * k) + "," + (a[4] + (b[4] - a[4]) * k) + ")";',
        "  }",
        "  a = b;",
        "}",
        'return "rgba(" + a[1] + "," + a[2] + "," + a[3] + "," + a[4] + ")";',
    ]
    return "\n".join(lignes)


def depuis_arcade(conv: Convertisseur, texte: str, type_prop: str, ou: str) -> Dynamique:
    """Expression Arcade d'une propriété de symbole → Dynamique (voir vers_arcade)."""
    lignes = [x for x in (texte or "").strip().splitlines() if x.strip()]
    if not lignes:
        raise NonConvertible("expression vide")
    reglages = None
    if lignes[0].startswith(ENTETE.strip()):
        try:
            reglages = json.loads(lignes[0][len(ENTETE.strip()):].strip())
        except ValueError:
            reglages = None
        lignes = lignes[1:]
    if isinstance(reglages, dict) and reglages.get("sorte") in ("taille", "rampe", "couleur_qgis"):
        m = next((re.fullmatch(r"\s*var v = (.*);\s*", x) for x in lignes if x.strip().startswith("var v =")), None)
        if m is None:
            raise NonConvertible("expression modifiée depuis sa conversion")
        if (reglages["sorte"] == "taille") != (type_prop == "longueur"):
            raise NonConvertible("réglages d'une autre sorte de propriété")
        return Dynamique(expression=_qgis(conv, m.group(1), ou), transformation=reglages)
    corps = " ".join(x for x in lignes if not x.strip().startswith("//")).strip()
    if re.search(r"\b(var|return|if|for)\b|;", corps):
        raise NonConvertible("expression Arcade de plusieurs instructions")
    if type_prop == "couleur":
        return Dynamique(expression=_qgis(conv, corps, ou), transformation={"sorte": "couleur_arcgis"})
    if type_prop != "longueur":
        raise NonConvertible("type de propriété non pris en charge")
    unite = reglages.get("unite") if isinstance(reglages, dict) else None
    facteur = conv.cat.unites["vers_points"].get(unite) if unite else None
    if facteur and facteur != 1:
        m = re.fullmatch(r"\((.*)\) \* ([\d.]+)", corps)
        if m and abs(float(m.group(2)) - facteur) < 1e-5:
            return Dynamique(expression=_qgis(conv, m.group(1), ou), unite=unite)
    return Dynamique(expression=_qgis(conv, corps, ou), unite="Point")


def _qgis(conv: Convertisseur, arcade: str, ou: str) -> str:
    expression = conv.expr.vers_qgis(arcade, "Arcade", ou)
    if not expression:
        raise NonConvertible("expression Arcade non traduite")
    return expression
