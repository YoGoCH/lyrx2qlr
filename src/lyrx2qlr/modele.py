"""Modèle neutre (« pivot ») d'une couche et de sa symbologie.

Les lecteurs (.lyrx, .qlr) remplissent ce modèle ; les écrivains le relisent.
Ainsi, chaque format n'a qu'un lecteur et qu'un écrivain, et les deux sens de
conversion partagent la même représentation.

Unités neutres :
- longueurs en points typographiques (pt), comme ArcGIS Pro ;
- couleurs [R, V, B, A] entières de 0 à 255 ;
- angles en degrés, sens antihoraire ;
- échelles en dénominateur (50000 pour 1:50 000), None = pas de limite.
"""
from __future__ import annotations

import copy
import re
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Optional


@dataclass
class Placement:
    """Placement d'un marqueur dans une ligne ou une surface (grille, le long de la ligne…)."""
    type: str
    props: dict[str, Any] = field(default_factory=dict)


@dataclass
class Dynamique:
    """Propriété calculée pour chaque entité (« définie par les données » dans QGIS, propriété reliée à une
    expression Arcade dans ArcGIS Pro).

    - expression : valeur d'entrée, en langage QGIS (un champ s'écrit "NOM") ;
    - transformation : None (l'expression donne directement la valeur) ou l'assistant de QGIS :
      {"sorte": "taille", "methode", "exposant", "val_min", "val_max", "min", "max", "nul"} (tailles en points)
      ou {"sorte": "rampe", "val_min", "val_max", "arrets": [[position, couleur], …], "discret", "nul"} ;
      ou {"sorte": "couleur_arcgis"} / {"sorte": "couleur_qgis"} : l'expression donne une couleur en texte, comme
      l'écrit ArcGIS (« #RRVVBB », « rgb(…) », « cmyk(…) ») ou QGIS (« R,V,B,A », « #RRVVBB ») ;
    - unite : sans transformation, unité QGIS de la longueur donnée par l'expression (« MM », « Point »…).
    """
    expression: str
    transformation: Optional[dict] = None
    unite: Optional[str] = None


@dataclass
class CoucheSymbole:
    """Une couche de symbole (aplat, trait, hachure, marqueur…)."""
    type: str
    props: dict[str, Any] = field(default_factory=dict)
    actif: bool = True
    sous_symbole: Optional["Symbole"] = None
    placement: Optional[Placement] = None
    # Niveau de dessin (« niveaux de symboles ») : 0 = dessiné en premier, sous les autres niveaux.
    # None quand le rendu ne dessine pas par niveaux ; seulement sur les couches du haut d'un symbole.
    niveau: Optional[int] = None
    # Propriétés calculées pour chaque entité : nom de la propriété neutre → Dynamique.
    dynamiques: dict[str, Dynamique] = field(default_factory=dict)


@dataclass
class Symbole:
    """Un symbole : une pile de couches, de la plus basse (dessinée en premier) à la plus haute."""
    genre: str  # surface, ligne, point
    couches: list[CoucheSymbole] = field(default_factory=list)
    opacite: float = 1.0
    # Échelles propres au symbole (symbole d'une classe seulement), comme celles d'une couche.
    echelle_min: Optional[float] = None
    echelle_max: Optional[float] = None


@dataclass
class Classe:
    """Une classe de rendu : une catégorie (valeurs) ou une classe de valeurs (bornes)."""
    symbole: Optional[Symbole]
    etiquette: str = ""
    valeurs: list[list[Optional[str]]] = field(default_factory=list)
    min: Optional[float] = None
    max: Optional[float] = None
    visible: bool = True
    # Autres symboles de la classe, chacun à ses échelles (ArcGIS : « autres symboles » ; QGIS : une règle chacun).
    variantes: list[Symbole] = field(default_factory=list)


def plages_sans_recouvrement(symboles: list[Symbole]) -> list[Symbole]:
    """Symboles d'une même classe, chacun à ses échelles, sans recouvrement et du plus zoomé au plus dézoomé.

    Là où deux plages se recouvrent, ArcGIS Pro dessine celui qui s'arrête le plus tôt en dézoomant ; un symbole
    sans aucune limite ne sert que là où aucun autre ne convient (vérifié par le dessin, ArcGIS Pro 3.7)."""
    infini = float("inf")
    if len(symboles) < 2:
        return symboles
    bornes = sorted({0.0, infini} | {float(b) for s in symboles for b in (s.echelle_min, s.echelle_max) if b})
    limites = sorted((s for s in symboles if s.echelle_min or s.echelle_max), key=lambda s: s.echelle_min or infini)
    libres = [s for s in symboles if not (s.echelle_min or s.echelle_max)]
    sortie: list[list] = []
    for bas, haut in zip(bornes, bornes[1:]):
        s = next((s for s in limites if (s.echelle_max or 0) <= bas and haut <= (s.echelle_min or infini)), libres[0] if libres else None)
        if s is not None and sortie and sortie[-1][2] is s and sortie[-1][1] == bas:
            sortie[-1][1] = haut
        elif s is not None:
            sortie.append([bas, haut, s])
    return [replace(copy.deepcopy(s), echelle_max=bas or None, echelle_min=haut if haut < infini else None) for bas, haut, s in sortie]


@dataclass
class Chaleur:
    """Carte de chaleur : rayon en points, champ de poids, rampe d'arrêts [[position, couleur], …] (rampes.py)."""
    rayon: float = 10.0
    champ: Optional[str] = None
    rampe: list = field(default_factory=list)


@dataclass
class Rendu:
    """Méthode de rendu : unique, categories, classes ou chaleur."""
    type: str
    champs: list[str] = field(default_factory=list)
    expression: Optional[str] = None
    classes: list[Classe] = field(default_factory=list)
    symbole_defaut: Optional[Symbole] = None
    etiquette_defaut: str = ""
    methode: Optional[str] = None
    # Dessin par niveaux de symboles (QGIS « Niveaux de symboles », ArcGIS « Dessin des couches de
    # symboles ») : chaque couche de symbole porte son niveau (CoucheSymbole.niveau).
    niveaux: bool = False
    # Rotation des symboles ponctuels selon un champ : expression (syntaxe QGIS) de la valeur d'angle,
    # lue comme ArcGIS la lit : « geographique » (sens horaire, 0 au nord) ou « arithmetique »
    # (sens antihoraire, 0 à l'est). QGIS tourne toujours en sens horaire.
    rotation_expression: Optional[str] = None
    rotation_type: str = "geographique"
    chaleur: Optional[Chaleur] = None

    def symboles(self) -> list["Symbole"]:
        """Les symboles du rendu (classes, puis « autres valeurs »), sans les absents."""
        return [s for s in [x for k in self.classes for x in [k.symbole] + k.variantes] + [self.symbole_defaut] if s is not None]

    def a_des_echelles(self) -> bool:
        """Vrai si un symbole du rendu a ses propres échelles (QGIS : seul un ensemble de règles le permet)."""
        return any(s.echelle_min or s.echelle_max for s in self.symboles())


_ARITHMETIQUE = re.compile(r"\s*90\s*-\s*(?:\((?P<p>.*)\)|(?P<s>[^()+\-]+?))\s*")


def rotation_vers_qgis(rendu: Optional[Rendu]) -> Optional[str]:
    """Angle QGIS (sens horaire) de la rotation selon un champ du rendu, ou None."""
    if rendu is None or not rendu.rotation_expression:
        return None
    if rendu.rotation_type == "arithmetique":
        return f"90 - ({rendu.rotation_expression})"
    return rendu.rotation_expression


def _equilibree(texte: str) -> bool:
    """Vrai si aucune parenthèse de « texte » ne se ferme avant d'avoir été ouverte (hors textes entre guillemets)."""
    ouvertes = 0
    for morceau in re.split(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"", texte):
        for c in morceau:
            ouvertes += {"(": 1, ")": -1}.get(c, 0)
            if ouvertes < 0:
                return False
    return ouvertes == 0


def rotation_depuis_qgis(expression: str) -> tuple[str, str]:
    """Angle QGIS (sens horaire) → (expression, type de rotation). « 90 - (X) » redevient X en
    sens antihoraire (arithmétique), pour que l'aller-retour garde l'expression d'origine."""
    m = _ARITHMETIQUE.fullmatch(expression)
    if m and m.group("p") is not None and not _equilibree(m.group("p")):
        m = None  # « 90 - (a) + (b) » : les parenthèses n'entourent pas tout le reste
    if m:
        return (m.group("p") or m.group("s")).strip(), "arithmetique"
    return expression.strip(), "geographique"


def regler_niveaux(rendu: Optional[Rendu]) -> None:
    """Garde les niveaux de dessin seulement là où ils ont un sens : sur les couches du haut des
    symboles d'un rendu dessiné par niveaux. Partout ailleurs, niveau = None."""
    def effacer(symbole: Optional[Symbole]) -> None:
        for cs in symbole.couches if symbole else []:
            cs.niveau = None
            effacer(cs.sous_symbole)
    if rendu is None:
        return
    if not any(s.couches for s in rendu.symboles()):
        rendu.niveaux = False  # aucune couche de symbole (toutes perdues) : rien à dessiner par niveaux
    for s in rendu.symboles():
        for cs in s.couches:
            effacer(cs.sous_symbole)
            if rendu.niveaux:
                cs.niveau = cs.niveau or 0
            else:
                cs.niveau = None
    # Seul l'ordre des niveaux compte : 3 et 4 (QGIS) ou Level_5 et Level_7 (ArcGIS) deviennent 0 et 1.
    niveaux = {cs.niveau for s in rendu.symboles() for cs in s.couches if cs.niveau is not None}
    rangs = {n: i for i, n in enumerate(sorted(niveaux))}
    for s in rendu.symboles():
        for cs in s.couches:
            if cs.niveau is not None:
                cs.niveau = rangs[cs.niveau]


def vide_en_aucun(rendu: Optional[Rendu]) -> Optional[Rendu]:
    """Un symbole unique sans aucune couche convertie ne dessine rien : c'est « Aucun symbole »
    (sinon il le deviendrait à la relecture, ArcGIS et QGIS ne gardant pas un symbole vide)."""
    if rendu is not None and rendu.type == "unique" and len(rendu.classes) == 1 and rendu.symbole_defaut is None:
        s = rendu.classes[0].symbole
        if s is not None and not s.couches and not rendu.classes[0].variantes:
            return Rendu("aucun")
    return rendu


@dataclass
class ClasseEtiquette:
    """Une classe d'étiquettes (texte, police, halo, placement, filtre, échelles)."""
    nom: str = ""
    filtre: Optional[str] = None
    props: dict[str, Any] = field(default_factory=dict)


@dataclass
class Source:
    """Source de données. Ne contient jamais de mot de passe (sources.py le retire à la lecture)."""
    type: str = "inconnu"
    dossier: Optional[str] = None
    jeu: Optional[str] = None
    chemin_qgis: Optional[str] = None
    fournisseur_qgis: Optional[str] = None
    a_reconnecter: bool = False
    # Base de données : clés neutres de catalogues/sources.json (hote, port, base, utilisateur,
    # authentification, schema, table, colonne_geometrie, cle, srid).
    connexion: dict[str, str] = field(default_factory=dict)
    # Couche de requête : le texte SQL, quand il fait plus que lire une table (requetes.py).
    requete: Optional[str] = None


@dataclass
class ClasseRaster:
    """Une couleur : pour une valeur de pixel, ou jusqu'à une borne haute comprise (None : sans limite)."""
    couleur: list[int]
    etiquette: str = ""
    valeur: Optional[float] = None


@dataclass
class RenduRaster:
    """Couleurs d'une image : valeurs (une couleur par valeur), classes (paliers), etirement (une bande et une
    rampe) ou rvb (trois bandes)."""
    type: str
    bandes: list[Optional[int]] = field(default_factory=lambda: [1])  # à partir de 1 ; None : bande éteinte
    bande_alpha: Optional[int] = None
    classes: list[ClasseRaster] = field(default_factory=list)
    min: Optional[float] = None  # classes : début de la première
    rampe: list = field(default_factory=list)
    # Étirement : « aucun » (valeurs telles quelles), « fixe » (bornes [min, max] par bande) ou « vue » (bornes
    # calculées à l'écran : « limites » dit comment, « parametres » les deux coupures en % ou le nombre d'écarts types).
    etirement: str = "aucun"
    bornes: list = field(default_factory=list)
    limites: str = "minmax"
    parametres: list[float] = field(default_factory=list)
    gamma: float = 1.0
    luminosite: int = 0
    contraste: int = 0
    reechantillonnage: str = "voisin"
    sans_donnee: Optional[list[int]] = None  # couleur des pixels sans donnée ; None : transparents
    transparent: Optional[list[float]] = None  # valeur (une par bande) rendue transparente


@dataclass
class Service:
    """Service de cartes : wms, wmts ou tuiles (« {z} », « {x} », « {y} » dans l'adresse). Jamais d'identifiant."""
    type: str
    adresse: str = ""
    couches: list[str] = field(default_factory=list)  # la première est dessinée au-dessus
    styles: list[str] = field(default_factory=list)
    format: str = "image/png"
    matrice: Optional[str] = None  # WMTS : jeu de matrices de tuiles


@dataclass
class Groupe:
    """Groupe de couches ; « rang » le distingue d'un autre groupe de même nom (groupes.numeroter)."""
    nom: str
    visible: bool = True
    deplie: bool = True
    rang: int = 0


@dataclass
class Couche:
    """Une couche (vectorielle, raster ou service de cartes) et tout ce qui la rend lisible."""
    nom: str
    geometrie: str = "inconnu"  # point, ligne, surface, inconnu
    source: Source = field(default_factory=Source)
    visible: bool = True
    opacite: float = 1.0
    echelle_min: Optional[float] = None  # au-delà (plus dézoomé), la couche est masquée
    echelle_max: Optional[float] = None  # en deçà (plus zoomé), la couche est masquée
    # QGIS « échelle de référence de la symbologie » : les symboles grandissent quand on zoome au-delà
    # et rétrécissent quand on dézoome. ArcGIS : « scaleSymbols » + échelle de référence de la carte.
    echelle_symboles: Optional[float] = None
    filtre: Optional[str] = None  # requête de définition, en langage QGIS
    alias: dict[str, str] = field(default_factory=dict)
    champ_affichage: Optional[str] = None
    rendu: Optional[Rendu] = None
    etiquettes_actives: bool = False
    etiquettes: list[ClasseEtiquette] = field(default_factory=list)
    groupes: list[Groupe] = field(default_factory=list)  # du plus grand au plus petit
    raster: Optional[RenduRaster] = None  # couche raster
    service: Optional[Service] = None  # service de cartes
    fusion: str = "Alpha"  # mode de fusion (raster et services), nom ArcGIS

    def echelle_de_reference(self) -> Optional[float]:
        """Échelle (dénominateur) au milieu de la plage de visibilité, ou None sans plage.

        Sert à traduire en points les tailles QGIS en unités de carte. Une limite « la plus zoomée »
        de 50 ou moins (QGIS écrit souvent 1) compte comme absente."""
        zoome = self.echelle_max if self.echelle_max and self.echelle_max > 50 else None
        dezoome = self.echelle_min
        if zoome and dezoome:
            return (zoome * dezoome) ** 0.5
        if dezoome:
            return dezoome / 2
        if zoome:
            return zoome * 2
        return None


@dataclass
class Document:
    """Un fichier : une ou plusieurs couches."""
    couches: list[Couche] = field(default_factory=list)
    format_source: str = ""
    version_source: str = ""


def en_dict(objet: Any) -> Any:
    """Transforme le modèle en dictionnaire (pour les tests, le débogage, les exports JSON)."""
    return asdict(objet)
