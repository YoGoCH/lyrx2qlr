"""Analyse des expressions QGIS et Arcade en arbre, pour traduire les conditions.

Les règles de texte d'expressions.json suffisent pour une étiquette (« "NOM" || ' ' || "NUM" »),
pas pour une condition : en Arcade, « = » devient « == », « AND » devient « && », « x IN (…) »
devient « Includes([…], x) », « CASE WHEN … END » devient « When(…) ». Ce module lit un
sous-ensemble des deux langages en arbre et l'écrit dans l'autre langage, dans les deux sens, de
façon qu'un aller-retour redonne la même expression (aux espaces et aux majuscules près).

Ce qui n'est pas compris lève ErreurSyntaxe : l'appelant garde alors l'ancienne traduction et le dit
dans le rapport. Les correspondances de fonctions sont dans expressions.json (« fonctions_arcade »).

Arbre : tuples.
  ("txt", valeur) ("num", "1.5") ("bool", True) ("nul",) ("champ", nom)
  ("appel", nom_qgis, [args]) ("par", n) ("non", n) ("moins", n)
  ("bin", op, a, b)          op : OR AND = <> != < <= > >= + - * / %
  ("concat", [morceaux])     a || b || c
  ("dans", x, [valeurs], nie) ("estnul", x, nie) ("comme", x, motif, nie)
  ("cas", [(condition, valeur)], sinon ou None)
"""
from __future__ import annotations

import re
from typing import Optional


class ErreurSyntaxe(ValueError):
    pass


MOTS_QGIS = {"AND", "OR", "NOT", "IN", "IS", "NULL", "LIKE", "CASE", "WHEN", "THEN", "ELSE", "END", "TRUE", "FALSE"}
_OPS = ("<>", "!=", "<=", ">=", "==", "||", "&&", "=", "<", ">", "+", "-", "*", "/", "%", "!")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NOMBRE = re.compile(r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+")


# == découpage en jetons ==========================================================
def _jetons(texte: str, langue: str) -> list[tuple[str, str]]:
    j: list[tuple[str, str]] = []
    i, n = 0, len(texte)
    while i < n:
        c = texte[i]
        if c.isspace():
            i += 1
            continue
        if texte.startswith("--", i) or texte.startswith("//", i) or texte.startswith("/*", i):
            raise ErreurSyntaxe("commentaire")
        if c == "'" or (c == '"' and langue == "arcade"):
            fin, valeur = _lire_chaine(texte, i, c)
            j.append(("txt", valeur))
            i = fin
            continue
        if c == '"':  # QGIS : nom de champ
            k, morceaux = i + 1, []
            while True:
                if k >= n:
                    raise ErreurSyntaxe("guillemet non fermé")
                if texte[k] == '"':
                    if k + 1 < n and texte[k + 1] == '"':
                        morceaux.append('"')
                        k += 2
                        continue
                    break
                morceaux.append(texte[k])
                k += 1
            j.append(("champ", "".join(morceaux)))
            i = k + 1
            continue
        if langue == "arcade" and texte.startswith("$feature", i):
            k = i + len("$feature")
            m = re.compile(r"\.([A-Za-z_][A-Za-z0-9_]*)").match(texte, k)
            if m:
                j.append(("champ", m.group(1)))
                i = m.end()
                continue
            m = re.compile(r"\[\s*").match(texte, k)
            if m and m.end() < n and texte[m.end()] in "\"'":
                fin, valeur = _lire_chaine(texte, m.end(), texte[m.end()])
                m2 = re.compile(r"\s*\]").match(texte, fin)
                if m2:
                    j.append(("champ", valeur))
                    i = m2.end()
                    continue
            raise ErreurSyntaxe("$feature")
        m = _NOMBRE.match(texte, i)
        if m and (c.isdigit() or c == "."):
            j.append(("num", m.group()))
            i = m.end()
            continue
        m = _IDENT.match(texte, i)
        if m:
            j.append(("id", m.group()))
            i = m.end()
            continue
        if c in "()[],":
            j.append((c, c))
            i += 1
            continue
        op = next((o for o in _OPS if texte.startswith(o, i)), None)
        if op is None:
            raise ErreurSyntaxe(f"caractère « {c} »")
        j.append(("op", op))
        i += len(op)
    return j


def _lire_chaine(texte: str, i: int, q: str) -> tuple[int, str]:
    """Chaîne entre q, à partir de texte[i] == q. Barre oblique inverse et guillemet doublé échappent."""
    k, morceaux, n = i + 1, [], len(texte)
    while True:
        if k >= n:
            raise ErreurSyntaxe("chaîne non fermée")
        c = texte[k]
        if c == "\\" and k + 1 < n:
            s = texte[k + 1]
            morceaux.append({"n": "\n", "t": "\t"}.get(s, s))
            k += 2
            continue
        if c == q:
            if k + 1 < n and texte[k + 1] == q:
                morceaux.append(q)
                k += 2
                continue
            return k + 1, "".join(morceaux)
        morceaux.append(c)
        k += 1


class _Lecteur:
    def __init__(self, jetons: list[tuple[str, str]]):
        self.j = jetons
        self.i = 0

    def voir(self, decalage: int = 0) -> tuple[str, str]:
        k = self.i + decalage
        return self.j[k] if k < len(self.j) else ("fin", "")

    def prendre(self) -> tuple[str, str]:
        t = self.voir()
        self.i += 1
        return t

    def attendre(self, sorte: str, valeur: Optional[str] = None) -> tuple[str, str]:
        t = self.prendre()
        if t[0] != sorte or (valeur is not None and t[1].upper() != valeur):
            raise ErreurSyntaxe(f"attendu {valeur or sorte}, trouvé {t[1] or t[0]}")
        return t

    def mot(self, *mots: str) -> bool:
        t = self.voir()
        return t[0] == "id" and t[1].upper() in mots

    def op(self, *ops: str) -> bool:
        t = self.voir()
        return t[0] == "op" and t[1] in ops

    def finir(self, n):
        if self.voir()[0] != "fin":
            raise ErreurSyntaxe(f"reste « {self.voir()[1]} »")
        return n


# == lecture QGIS =================================================================
class _QGIS(_Lecteur):
    """Priorités de QGIS : OR < AND < NOT < comparaisons < + - < * / % < || < moins unaire."""

    def expr(self):
        a = self.et()
        while self.mot("OR"):
            self.prendre()
            a = ("bin", "OR", a, self.et())
        return a

    def et(self):
        a = self.non()
        while self.mot("AND"):
            self.prendre()
            a = ("bin", "AND", a, self.non())
        return a

    def non(self):
        if self.mot("NOT"):
            self.prendre()
            return ("non", self.non())
        return self.comparaison()

    def comparaison(self):
        a = self.somme()
        if self.op("=", "<>", "!=", "<", "<=", ">", ">="):
            op = self.prendre()[1]
            return ("bin", op, a, self.somme())
        nie = False
        if self.mot("NOT") and self.voir(1)[0] == "id" and self.voir(1)[1].upper() in ("IN", "LIKE"):
            self.prendre()
            nie = True
        if self.mot("IN"):
            self.prendre()
            self.attendre("(")
            valeurs = [self.expr()]
            while self.voir()[0] == ",":
                self.prendre()
                valeurs.append(self.expr())
            self.attendre(")")
            return ("dans", a, valeurs, nie)
        if self.mot("LIKE"):
            self.prendre()
            t = self.attendre("txt")
            return ("comme", a, t[1], nie)
        if self.mot("IS"):
            self.prendre()
            nie = self.mot("NOT")
            if nie:
                self.prendre()
            self.attendre("id", "NULL")
            return ("estnul", a, nie)
        return a

    def somme(self):
        a = self.produit()
        while self.op("+", "-"):
            op = self.prendre()[1]
            a = ("bin", op, a, self.produit())
        return a

    def produit(self):
        a = self.concat()
        while self.op("*", "/", "%"):
            op = self.prendre()[1]
            a = ("bin", op, a, self.concat())
        return a

    def concat(self):
        a = self.unaire()
        if not self.op("||"):
            return a
        morceaux = [a]
        while self.op("||"):
            self.prendre()
            morceaux.append(self.unaire())
        return ("concat", morceaux)

    def unaire(self):
        if self.op("-"):
            self.prendre()
            return ("moins", self.unaire())
        return self.primaire()

    def primaire(self):
        t = self.prendre()
        if t[0] in ("txt", "champ", "num"):
            return t
        if t[0] == "(":
            n = self.expr()
            self.attendre(")")
            return ("par", n)
        if t[0] == "id":
            mot = t[1].upper()
            if mot == "NULL":
                return ("nul",)
            if mot in ("TRUE", "FALSE"):
                return ("bool", mot == "TRUE")
            if mot == "CASE":
                return self.cas()
            if mot in MOTS_QGIS:
                raise ErreurSyntaxe(f"mot « {t[1]} » inattendu")
            if self.voir()[0] == "(":
                self.prendre()
                args = []
                if self.voir()[0] != ")":
                    args.append(self.expr())
                    while self.voir()[0] == ",":
                        self.prendre()
                        args.append(self.expr())
                self.attendre(")")
                return ("appel", t[1].lower(), args)
            return ("champ", t[1])  # QGIS accepte un nom de champ sans guillemets
        raise ErreurSyntaxe(f"« {t[1] or t[0]} » inattendu")

    def cas(self):
        paires = []
        while self.mot("WHEN"):
            self.prendre()
            c = self.expr()
            self.attendre("id", "THEN")
            paires.append((c, self.expr()))
        if not paires:
            raise ErreurSyntaxe("CASE sans WHEN")
        sinon = None
        if self.mot("ELSE"):
            self.prendre()
            sinon = self.expr()
        self.attendre("id", "END")
        return ("cas", paires, sinon)


def lire_qgis(texte: str):
    return _lire(_QGIS, texte, "qgis")


def _lire(classe, texte: str, langue: str):
    lecteur = classe(_jetons(texte, langue))
    return lecteur.finir(lecteur.expr())


# == lecture Arcade ===============================================================
class _Arcade(_Lecteur):
    """Priorités d'Arcade : || < && < comparaisons < + - < * / % < ! et moins unaire."""

    def expr(self):
        a = self.et()
        while self.op("||"):
            self.prendre()
            a = ("bin", "OR", a, self.et())
        return a

    def et(self):
        a = self.comparaison()
        while self.op("&&"):
            self.prendre()
            a = ("bin", "AND", a, self.comparaison())
        return a

    def comparaison(self):
        a = self.somme()
        if self.op("==", "!=", "<", "<=", ">", ">="):
            op = self.prendre()[1]
            return ("bin", {"==": "=", "!=": "<>"}.get(op, op), a, self.somme())
        return a

    def somme(self):
        a = self.produit()
        while self.op("+", "-"):
            op = self.prendre()[1]
            a = ("bin", op, a, self.produit())
        return a

    def produit(self):
        a = self.unaire()
        while self.op("*", "/", "%"):
            op = self.prendre()[1]
            a = ("bin", op, a, self.unaire())
        return a

    def unaire(self):
        if self.op("!"):
            self.prendre()
            return ("non", self.unaire())
        if self.op("-"):
            self.prendre()
            return ("moins", self.unaire())
        return self.primaire()

    def primaire(self):
        t = self.prendre()
        if t[0] in ("txt", "champ", "num"):
            return t
        if t[0] == "(":
            n = self.expr()
            self.attendre(")")
            return ("par", n)
        if t[0] == "[":
            elements = []
            if self.voir()[0] != "]":
                elements.append(self.expr())
                while self.voir()[0] == ",":
                    self.prendre()
                    elements.append(self.expr())
            self.attendre("]")
            return ("liste", elements)
        if t[0] == "id":
            if t[1] == "null":
                return ("nul",)
            if t[1] in ("true", "false"):
                return ("bool", t[1] == "true")
            if self.voir()[0] == "(":
                self.prendre()
                args = []
                if self.voir()[0] != ")":
                    args.append(self.expr())
                    while self.voir()[0] == ",":
                        self.prendre()
                        args.append(self.expr())
                self.attendre(")")
                return ("arcade", t[1], args)
        raise ErreurSyntaxe(f"« {t[1] or t[0]} » inattendu")


# == écriture =====================================================================
def _txt_qgis(v: str) -> str:
    return "'" + v.replace("\\", "\\\\").replace("'", "''").replace("\n", "\\n") + "'"


def _txt_arcade(v: str) -> str:
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


_NOMBRE_ENTIER_OU_DECIMAL = re.compile(r"-?\d{1,30}(?:\.\d{1,30})?")


def _nombre_simple(texte: str) -> str:
    """« 007 » → « 7 », « 7.50 » → « 7.5 »."""
    entier, _, decimales = texte.lstrip("-").partition(".")
    decimales = decimales.rstrip("0")
    corps = (entier.lstrip("0") or "0") + ("." + decimales if decimales else "")
    return "-" + corps if texte.startswith("-") and corps != "0" else corps


def _valeur_nombre(n) -> Optional[str]:
    """Nombre écrit tel quel (7, -7) ou en texte ('7', '007') → sa forme simple ; sinon None."""
    texte = n[1] if n[0] in ("txt", "num") else "-" + n[1][1] if n[0] == "moins" and n[1][0] == "num" else None
    return _nombre_simple(texte) if texte is not None and _NOMBRE_ENTIER_OU_DECIMAL.fullmatch(texte) else None


def _jumeau(n):
    """Le même nombre dans l'autre type : '7' → 7 et 7 → '7' ; None si la valeur n'est pas un nombre.

    QGIS convertit quand il compare un champ à une valeur ; Arcade non : « 7 == "7" » y est faux. Le type
    du champ n'étant pas dans le fichier, on compare aux deux : une seule des comparaisons peut être vraie."""
    valeur = _valeur_nombre(n)
    if valeur is None:
        return None
    if n[0] != "txt":
        return ("txt", valeur)
    return ("moins", ("num", valeur[1:])) if valeur.startswith("-") else ("num", valeur)


def _champ_arcade(nom: str) -> str:
    return f"$feature.{nom}" if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", nom) else "$feature[" + _txt_arcade(nom) + "]"


def ecrire_qgis(n) -> str:
    s = n[0]
    if s == "txt":
        return _txt_qgis(n[1])
    if s == "num":
        return n[1]
    if s == "bool":
        return "TRUE" if n[1] else "FALSE"
    if s == "nul":
        return "NULL"
    if s == "champ":
        return '"' + n[1].replace('"', '""') + '"'
    if s == "par":
        return "(" + ecrire_qgis(n[1]) + ")"
    if s == "non":
        return "NOT " + ecrire_qgis(n[1])
    if s == "moins":
        return "-" + ecrire_qgis(n[1])
    if s == "bin":
        return f"{ecrire_qgis(n[2])} {n[1]} {ecrire_qgis(n[3])}"
    if s == "concat":
        return " || ".join(ecrire_qgis(x) for x in n[1])
    if s == "dans":
        return f"{ecrire_qgis(n[1])} {'NOT ' if n[3] else ''}IN ({', '.join(ecrire_qgis(x) for x in n[2])})"
    if s == "estnul":
        return f"{ecrire_qgis(n[1])} IS {'NOT ' if n[2] else ''}NULL"
    if s == "comme":
        return f"{ecrire_qgis(n[1])} {'NOT ' if n[3] else ''}LIKE {_txt_qgis(n[2])}"
    if s == "appel":
        return f"{n[1]}({', '.join(ecrire_qgis(x) for x in n[2])})"
    if s == "cas":
        corps = " ".join(f"WHEN {ecrire_qgis(c)} THEN {ecrire_qgis(v)}" for c, v in n[1])
        return f"CASE {corps}" + (f" ELSE {ecrire_qgis(n[2])}" if n[2] is not None else "") + " END"
    raise ErreurSyntaxe(f"nœud « {s} »")


# -- valeurs NULL --------------------------------------------------------------------
# QGIS : une comparaison avec NULL n'est ni vraie ni fausse. Arcade (mesuré dans ArcGIS Pro 3.7) : NULL vaut 0
# devant un nombre et n'est égal qu'à NULL ; « NULL < 5 » et « NULL <> 1 » y sont vrais. Quand les réponses
# diffèrent, la comparaison est écrite « ($feature.a != null && $feature.a < 5) », ou, sous une négation,
# « ($feature.a == null || $feature.a > 5) » ; la lecture retire ces gardes.
_COMPARAISONS = {"=", "<>", "!=", "<", "<=", ">", ">="}
_IGNORENT_NULL = {"coalesce", "concat", "if", "max", "min"}
_FONCTIONS_TEXTE = {"lower", "upper", "trim", "left", "right", "substr", "replace"}
_RETOURNE = {"<": ">", ">": "<", "<=": ">=", ">=": "<="}


def _champs_nuls(n) -> list[str]:
    """Champs dont le NULL rend toute l'expression NULL dans QGIS."""
    s = n[0]
    if s == "champ":
        return [n[1]]
    if s in ("par", "moins"):
        return _champs_nuls(n[1])
    morceaux = (n[1] if s == "concat" else n[2:] if s == "bin" and n[1] in "+-*/%"
                else n[2] if s == "appel" and n[1] not in _IGNORENT_NULL else [])
    return list(dict.fromkeys(c for x in morceaux for c in _champs_nuls(x)))


def _reponse_nulle(n) -> Optional[bool]:
    """Réponse d'Arcade à une comparaison dont le champ est NULL ; None si elle n'est pas sûre."""
    s = n[0]
    sujet = n[1]
    if s == "bin":
        op, sujet, valeur = {"!=": "<>"}.get(n[1], n[1]), n[2], n[3]
        if valeur[0] not in ("txt", "num", "bool", "moins"):
            op, sujet, valeur = _RETOURNE.get(op, op), valeur, sujet
        valeurs = [valeur]
    else:
        op, valeurs = "=", n[2] if s == "dans" else [("txt", n[2])]
    nombres = [_valeur_nombre(v) if v[0] != "txt" else None for v in valeurs]
    if any(v[0] not in ("txt", "bool") and x is None for v, x in zip(valeurs, nombres)):
        return None
    if sujet[0] == "appel" and sujet[1] in _FONCTIONS_TEXTE and sujet[2] and sujet[2][0][0] == "champ":  # Upper(NULL) : ""
        if op not in ("=", "<>") or ("txt", "") in valeurs:
            return None
    elif sujet[0] != "champ":
        return None
    if op in ("=", "<>"):
        return (op == "<>") != (s != "bin" and n[3])
    if nombres[0] is None:
        return None
    v = float(nombres[0])
    return {"<": 0 < v, "<=": 0 <= v, ">": 0 > v, ">=": 0 >= v}[op]


def _atome(n) -> bool:
    return n[0] in ("dans", "comme") or (n[0] == "bin" and n[1] in _COMPARAISONS)


def _gardes(n, vrai: bool) -> list[str]:
    """Champs à garder du NULL pour que la comparaison soit fausse (vrai) ou, sous une négation, vraie."""
    if not _atome(n):
        return []
    champs = _champs_nuls(n[2]) + _champs_nuls(n[3]) if n[0] == "bin" else _champs_nuls(n[1])
    return list(dict.fromkeys(champs)) if champs and _reponse_nulle(n) is not (not vrai) else []


def _vide(n) -> Optional[tuple]:
    """« "x" IS NULL OR "x" = '' » → (x, True) ; « "x" IS NOT NULL AND "x" <> '' » → (x, False) : IsEmpty()."""
    if n[0] == "bin" and n[1] in ("OR", "AND") and n[2][0] == "estnul" and n[2][1][0] == "champ":
        ou = n[1] == "OR"
        if n[2][2] != ou and n[3] == ("bin", "=" if ou else "<>", n[2][1], ("txt", "")):
            return n[2][1], ou
    return None


class Arcade:
    """Écriture Arcade d'un arbre QGIS, et lecture d'Arcade vers un arbre QGIS."""

    def __init__(self, fonctions: dict[str, str]):
        self.vers_arcade = {k.lower(): v for k, v in fonctions.items() if not k.startswith("_")}
        self.vers_qgis = {v: k for k, v in self.vers_arcade.items()}

    # -- QGIS → Arcade
    def ecrire(self, n, vrai: bool = True) -> str:
        """vrai : l'entité est retenue si le résultat est vrai ; faux sous une négation (voir _gardes)."""
        if _atome(n):
            if n[0] == "bin" and ("nul",) in n[2:]:  # jamais vrai ni faux dans QGIS
                return "false" if vrai else "true"
            champs = _gardes(n, vrai)
            if champs:
                op, lien = ("!=", " && ") if vrai else ("==", " || ")
                return "(" + lien.join([f"{_champ_arcade(c)} {op} null" for c in champs] + [self._noeud(n, vrai)]) + ")"
        return self._noeud(n, vrai)

    def _noeud(self, n, vrai: bool) -> str:
        s = n[0]
        if s == "txt":
            return _txt_arcade(n[1])
        if s == "num":
            return n[1]
        if s == "bool":
            return "true" if n[1] else "false"
        if s == "nul":
            return "null"
        if s == "champ":
            return _champ_arcade(n[1])
        if s == "par":
            vide = _vide(n[1])
            if vide:
                return ("" if vide[1] else "!") + f"IsEmpty({self.ecrire(vide[0])})"
            return "(" + self.ecrire(n[1], vrai) + ")"
        if s == "non":
            x = n[1][1] if n[1][0] == "par" and _atome(n[1][1]) else n[1]
            corps = self.ecrire(x, not vrai)
            return "!" + (corps if x[0] in ("par", "non", "appel", "champ", "bool") or _gardes(x, not vrai) else "(" + corps + ")")
        if s == "moins":
            return "-" + self.ecrire(n[1])
        if s == "bin":
            op = {"AND": "&&", "OR": "||", "=": "==", "<>": "!="}.get(n[1].upper(), n[1])
            if op in ("==", "!="):
                return self._egalite(op, n[2], n[3])
            if op in ("&&", "||"):
                return f"{self.ecrire(n[2], vrai)} {op} {self.ecrire(n[3], vrai)}"
            return f"{self.ecrire(n[2])} {op} {self.ecrire(n[3])}"
        if s == "concat":
            return "Concatenate([" + ", ".join(self.ecrire(x) for x in n[1]) + "])"
        if s == "dans":
            valeurs = [y for x in n[2] for y in (x, _jumeau(x) if n[1][0] == "champ" else None) if y is not None]
            corps = f"Includes([{', '.join(self.ecrire(x) for x in valeurs)}], {self.ecrire(n[1])})"
            return ("!" if n[3] else "") + corps
        if s == "estnul" and n[1][0] == "champ":  # IsEmpty("") est vrai, alors qu'un texte vide n'est pas NULL
            return f"{self.ecrire(n[1])} {'!=' if n[2] else '=='} null"
        if s == "estnul":
            return ("!" if n[2] else "") + f"IsEmpty({self.ecrire(n[1])})"
        if s == "comme":
            corps = self._comme(n[1], n[2])
            return f"!({corps})" if n[3] else corps
        if s == "appel":
            return self._appel(n[1], n[2])
        if s == "cas":
            args = [x for c, v in n[1] for x in (self.ecrire(c), self.ecrire(v))]
            args.append(self.ecrire(n[2]) if n[2] is not None else "null")
            return "When(" + ", ".join(args) + ")"
        raise ErreurSyntaxe(f"nœud « {s} »")

    def _egalite(self, op: str, a, b) -> str:
        """Égalité ; un champ comparé à un nombre l'est aussi à ce nombre écrit dans l'autre type (voir _jumeau)."""
        simple = f"{self.ecrire(a)} {op} {self.ecrire(b)}"
        autre = _jumeau(b) if a[0] == "champ" else _jumeau(a) if b[0] == "champ" else None
        if autre is None:
            return simple
        double = f"{self.ecrire(a)} {op} {self.ecrire(autre)}" if a[0] == "champ" else f"{self.ecrire(autre)} {op} {self.ecrire(b)}"
        return f"({simple} {'||' if op == '==' else '&&'} {double})"

    def _comme(self, x, motif: str) -> str:
        coeur = motif.strip("%")
        if "%" in coeur or "_" in coeur or not coeur:
            raise ErreurSyntaxe(f"motif LIKE « {motif} »")
        debut, fin = motif.startswith("%"), motif.endswith("%")
        if debut and fin:
            return f"Find({_txt_arcade(coeur)}, {self.ecrire(x)}) > -1"
        if fin:
            return f"Find({_txt_arcade(coeur)}, {self.ecrire(x)}) == 0"
        if debut:
            return f"Right({self.ecrire(x)}, {len(coeur)}) == {_txt_arcade(coeur)}"
        return self._egalite("==", x, ("txt", coeur))

    def _appel(self, nom: str, args: list) -> str:
        if nom == "substr" and len(args) in (2, 3):
            depart = args[1]
            debut = str(int(depart[1]) - 1) if depart[0] == "num" and depart[1].isdigit() else f"{self.ecrire(depart)} - 1"
            reste = [self.ecrire(args[0]), debut] + ([self.ecrire(args[2])] if len(args) == 3 else [])
            return "Mid(" + ", ".join(reste) + ")"
        if nom == "concat":  # concat() de QGIS : séparateur vide explicite, pour le distinguer de « || » au retour
            return "Concatenate([" + ", ".join(self.ecrire(x) for x in args) + '], "")'
        if nom == "if" and len(args) == 3:
            return "IIf(" + ", ".join(self.ecrire(x) for x in args) + ")"
        if nom not in self.vers_arcade:
            raise ErreurSyntaxe(f"fonction QGIS « {nom} »")
        return f"{self.vers_arcade[nom]}({', '.join(self.ecrire(x) for x in args)})"

    # -- Arcade → arbre QGIS
    def lire(self, texte: str):
        return self._qgis(_lire(_Arcade, texte, "arcade"))

    def _garde_lue(self, n, vrai: bool):
        """Comparaison sans sa garde contre NULL, si c'est celle que `ecrire` aurait mise ; sinon None."""
        if n[0] != "par":
            return None
        op, lien = ("<>", "AND") if vrai else ("=", "OR")
        termes, x = [], n[1]
        while x[0] == "bin" and x[1] == lien:
            termes.append(x[3])
            x = x[2]
        if not termes:
            return None
        atome, gardes = termes[0], [x] + termes[:0:-1]
        if any(g[0] != "bin" or g[1] != op or g[2][0] != "champ" or g[3] != ("nul",) for g in gardes) or (
                atome[0] == "par" and _egalite_double(atome[1]) is None):
            return None
        q = self._qgis(atome, vrai)
        return q if _gardes(q, vrai) == [g[2][1] for g in gardes] else None

    def _qgis(self, n, vrai: bool = True):
        s = n[0]
        if s in ("txt", "num", "bool", "nul", "champ"):
            return n
        if s == "par":
            sans_garde = self._garde_lue(n, vrai)
            if sans_garde is not None:
                return sans_garde
            egalite = _egalite_double(n[1])
            return self._qgis(egalite) if egalite is not None else ("par", self._qgis(n[1], vrai))
        if s == "moins":
            return ("moins", self._qgis(n[1]))
        if s == "liste":
            raise ErreurSyntaxe("liste")
        if s == "non":
            x = n[1]
            sans_garde = self._garde_lue(x, not vrai)
            if sans_garde is not None:
                return ("non", sans_garde)
            interieur = x[1] if x[0] == "par" and _egalite_double(x) is None else x
            q = self._qgis(interieur, not vrai)
            vide = _vide(q[1]) if q[0] == "par" and x[0] == "arcade" else None
            if vide:
                return ("par", ("bin", "AND", ("estnul", vide[0], True), ("bin", "<>", vide[0], ("txt", ""))))
            if q[0] == "dans" and x[0] != "par":
                return ("dans", q[1], q[2], not q[3])
            if q[0] == "estnul" and x[0] != "par":
                return ("estnul", q[1], not q[2])
            if q[0] == "comme" and x[0] == "par":
                return ("comme", q[1], q[2], not q[3])
            if x[0] == "par" and q[0] == "bin" and q[1] in ("=", "<>", "!=", "<", "<=", ">", ">="):
                return ("non", q)  # en QGIS, NOT porte déjà sur toute la comparaison : pas de parenthèses
            return ("non", self._qgis(x, not vrai))
        if s == "bin":
            a, b = n[2], n[3]
            comme = self._comme_retour(n[1], a, b)
            if comme is not None:
                return comme
            if n[1] in ("=", "<>") and ("nul",) in (a, b):
                return ("estnul", self._qgis(b if a == ("nul",) else a), n[1] == "<>")
            if n[1] in ("AND", "OR"):
                return ("bin", n[1], self._qgis(a, vrai), self._qgis(b, vrai))
            return ("bin", n[1], self._qgis(a), self._qgis(b))
        if s == "arcade":
            return self._fonction(n[1], n[2])
        raise ErreurSyntaxe(f"nœud « {s} »")

    def _comme_retour(self, op: str, a, b):
        """Formes écrites par _comme (LIKE) reconnues au retour."""
        def entier(x) -> Optional[int]:
            if x[0] == "num" and x[1].isdigit():
                return int(x[1])
            if x[0] == "moins" and x[1][0] == "num" and x[1][1].isdigit():
                return -int(x[1][1])
            return None
        if a[0] == "arcade" and a[1] == "Find" and len(a[2]) == 2 and a[2][0][0] == "txt" and _simple(a[2][0][1]):
            coeur, x = a[2][0][1], a[2][1]
            if op == ">" and entier(b) == -1:
                return ("comme", self._qgis(x), f"%{coeur}%", False)
            if op == "=" and entier(b) == 0:
                return ("comme", self._qgis(x), f"{coeur}%", False)
        if (op == "=" and a[0] == "arcade" and a[1] == "Right" and len(a[2]) == 2 and b[0] == "txt"
                and _simple(b[1]) and entier(a[2][1]) == len(b[1])):
            return ("comme", self._qgis(a[2][0]), f"%{b[1]}", False)
        return None

    def _fonction(self, nom: str, args: list):
        if nom == "When" and len(args) >= 3 and len(args) % 2 == 1:
            paires = [(self._qgis(args[i]), self._qgis(args[i + 1])) for i in range(0, len(args) - 1, 2)]
            sinon = None if args[-1][0] == "nul" else self._qgis(args[-1])
            return ("cas", paires, sinon)
        if nom == "Includes" and len(args) == 2 and args[0][0] == "liste":
            valeurs = args[0][1]
            if args[1][0] == "champ":  # le jumeau écrit à côté de chaque nombre
                valeurs = _sans_jumeaux(valeurs)
            return ("dans", self._qgis(args[1]), [self._qgis(x) for x in valeurs], False)
        if nom == "IIf" and len(args) == 3:
            return ("appel", "if", [self._qgis(x) for x in args])
        if nom == "IsEmpty" and len(args) == 1:
            if args[0][0] == "champ":  # vrai aussi pour un texte vide
                return ("par", ("bin", "OR", ("estnul", args[0], False), ("bin", "=", args[0], ("txt", ""))))
            return ("estnul", self._qgis(args[0]), False)
        if nom == "Concatenate" and len(args) == 1 and args[0][0] == "liste" and len(args[0][1]) >= 2:
            return ("concat", [self._qgis(x) for x in args[0][1]])
        if nom == "Concatenate" and len(args) == 2 and args[0][0] == "liste" and args[1] == ("txt", ""):
            return ("appel", "concat", [self._qgis(x) for x in args[0][1]])
        if nom == "Mid" and len(args) in (2, 3):
            depart = args[1]
            if depart[0] == "num" and depart[1].isdigit():
                debut = ("num", str(int(depart[1]) + 1))
            else:
                debut = ("bin", "+", self._qgis(depart), ("num", "1"))
            return ("appel", "substr", [self._qgis(args[0]), debut] + ([self._qgis(args[2])] if len(args) == 3 else []))
        if nom in self.vers_qgis:
            return ("appel", self.vers_qgis[nom], [self._qgis(x) for x in args])
        raise ErreurSyntaxe(f"fonction Arcade « {nom} »")


def _egalite_double(n):
    """« f == "7" || f == 7 » → « f = '7' » (et « f != "7" && f != 7 »), écrits par _egalite ; sinon None."""
    if n[0] != "bin" or n[1] not in ("OR", "AND") or n[2][0] != "bin" or n[3][0] != "bin":
        return None
    a, b, op = n[2], n[3], "=" if n[1] == "OR" else "<>"
    if a[1] != op or b[1] != op:
        return None
    for champ, valeur in ((2, 3), (3, 2)):
        if a[champ][0] == "champ" and a[champ] == b[champ] and _jumeau(a[valeur]) == b[valeur]:
            return a
    return None


def _sans_jumeaux(valeurs: list) -> list:
    sortie, i = [], 0
    while i < len(valeurs):
        sortie.append(valeurs[i])
        i += 2 if i + 1 < len(valeurs) and _jumeau(valeurs[i]) == valeurs[i + 1] else 1
    return sortie


def _simple(texte: str) -> bool:
    return bool(texte) and "%" not in texte and "_" not in texte


# == aides pour les règles QGIS ===================================================
def entre_parentheses_si_ou(n):
    """Pour combiner deux conditions par AND sans changer leur sens."""
    return ("par", n) if n[0] == "bin" and n[1].upper() == "OR" else n


def et(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return ("bin", "AND", entre_parentheses_si_ou(a), entre_parentheses_si_ou(b))
