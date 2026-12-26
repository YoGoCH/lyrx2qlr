"""Écriture JSON indentée de deux espaces, rapide et identique à « json.dumps(…, ensure_ascii=False, indent=2) ».

Avec « indent », Python n'emploie pas son encodeur écrit en C. Or un objet ou une liste qui ne contient que
des valeurs simples s'écrit avec lui, le retour à la ligne et le retrait passés en séparateur : seuls les
niveaux qui en contiennent d'autres sont assemblés ici.
"""
from __future__ import annotations

from functools import lru_cache
from json import JSONEncoder
from json.encoder import encode_basestring  # écrit en C
from typing import Any

_simple = JSONEncoder(ensure_ascii=False).encode
_COMPOSES = frozenset((dict, list, tuple))  # types exacts : un document n'en emploie pas d'autres


@lru_cache(maxsize=None)
def _niveau(retrait: str):
    return JSONEncoder(ensure_ascii=False, separators=(",\n" + retrait, ": ")).encode


def _ecrire(o: Any, retrait: str) -> str:
    genre = type(o)
    if genre is str:
        return encode_basestring(o)
    if genre is not dict and genre is not list and genre is not tuple:
        return _simple(o)
    if not o:
        return "{}" if genre is dict else "[]"
    interieur = retrait + "  "
    if _COMPOSES.isdisjoint(map(type, o.values() if genre is dict else o)):
        corps = _niveau(interieur)(o)[1:-1]
    elif genre is dict:
        # « {clé: 0} » donne la clé écrite comme le ferait json (clés non textuelles comprises)
        corps = (",\n" + interieur).join([
            (encode_basestring(k) if type(k) is str else _simple({k: 0})[1:-4]) + ": "
            + (encode_basestring(v) if type(v) is str else _ecrire(v, interieur)) for k, v in o.items()])
    else:
        corps = (",\n" + interieur).join([_ecrire(v, interieur) for v in o])
    debut, fin = "{}" if genre is dict else "[]"
    return debut + "\n" + interieur + corps + "\n" + retrait + fin


def ecrire(objet: Any) -> str:
    return _ecrire(objet, "")
