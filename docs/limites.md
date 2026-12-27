# Limites connues (version 1)

Tout ce qui n'est pas converti est **écrit dans le rapport** de chaque fichier, rubrique
« NON CONVERTI », avec l'endroit concerné. Cette page résume les cas connus.

## Pris en charge

- Couches d'entités vectorielles (points, lignes, surfaces).
- Méthodes de rendu : symbole unique, valeurs uniques (catégories, y compris sur plusieurs
  champs et avec groupes), classes (couleurs graduées).
- Symboles : aplat, trait (avec tirets), hachures, marqueurs simples, marqueurs de police,
  marqueurs image, remplissage image, et leurs placements (grille, grille aléatoire,
  centre, le long d'une ligne, sommets, extrémités).
- Étiquettes : texte ou expression, police, taille, couleur, casse, halo, échelles de
  visibilité, placement de base ; plusieurs classes d'étiquettes (règles dans QGIS).
- Couche : nom, visibilité, transparence, échelles de visibilité, filtre de définition,
  alias des champs, champ d'affichage.
- Sources : shapefile, géodatabase fichier, GeoPackage, SQLite, points X et Y d'un texte,
  services d'entités, et bases **Oracle**, **PostgreSQL**
  et **SQL Server** (connexions SDE d'ArcGIS ⇄ fournisseurs `oracle`, `postgres`, `mssql` de
  QGIS). Avec la coche « Garder la source de données » (cochée par défaut ; `--sans-source`
  en ligne de commande), le fichier produit pointe sur les mêmes données et s'ouvre
  directement : serveur, base, utilisateur, schéma, table, colonne de géométrie, clé et filtre
  sont recopiés. Décochée, seul le nom du jeu de données reste, « à reconnecter ».

### Sources de données : ce qu'il faut savoir

- **Le mot de passe n'est jamais recopié**, dans aucun sens : ArcGIS Pro ou QGIS le demande à
  l'ouverture. Dans l'extension QGIS, si une connexion enregistrée (« Gestionnaire des sources
  de données ») vise la même base avec le même utilisateur et une configuration
  d'authentification, la couche importée l'utilise et ne demande rien.
- **Oracle** : QGIS ne lit que la géométrie Oracle Spatial (`SDO_GEOMETRY`), pas le type Esri
  `ST_GEOMETRY`. Une table stockée en `ST_GEOMETRY` s'ouvre dans ArcGIS mais pas dans QGIS.
- La connexion par fichier `.sde` d'ArcGIS est remplacée par la chaîne de connexion
  équivalente (alias de base, utilisateur) : le fichier `.sde` lui-même n'est pas nécessaire.
  QGIS ne sait pas lire un fichier `.sde`, et aucun pilote libre (GDAL) non plus : c'est un
  format Esri, avec un mot de passe chiffré pour le poste. Le .lyrx contient déjà tout le
  reste (serveur, base, utilisateur), c'est ce que lyrx2qlr recopie.
- **« Fournisseur de données invalide oracle »** dans le journal de QGIS : ce QGIS ne charge pas
  son fournisseur Oracle, et la couche ne peut pas s'ouvrir, quelle que soit la conversion. Le
  fournisseur a besoin du client Oracle (`oci.dll`). Le QGIS du programme d'installation
  officiel l'apporte dans son dossier `bin`. Avec OSGeo4W, il faut le paquet
  `qgis-oracle-provider` (ou `qgis-full`). Un autre client Oracle placé avant dans le `PATH`
  (installé pour ArcGIS par exemple) peut aussi le bloquer. L'extension le détecte à l'import et
  met dans le rapport la raison donnée par Windows. Pour vérifier à la main, dans la console
  Python de QGIS : `'oracle' in QgsProviderRegistry.instance().providerList()`.
- Les autres bases (SAP HANA, Db2, Teradata…) restent « à reconnecter ».
- **Couches de requête SQL** : une requête qui ne lit qu'une table (avec ou sans `WHERE`) devient
  cette table et un filtre. Les autres sont gardées telles quelles (GeoPackage, SQLite, PostgreSQL,
  Oracle) ; avec SQL Server, elles restent « à reconnecter ». Une requête qui contient un mot de
  passe n'est pas gardée. Essayé dans ArcGIS Pro sur GeoPackage et SQLite seulement.
- **Services d'entités** (`FeatureService` ⇄ `arcgisfeatureserver`) : adresse et numéro de couche,
  sans identifiant ni jeton. Non essayé sur un vrai service.
- **Points X et Y d'un texte** (`.csv`, `.txt`) : virgule, ou tabulation pour `.txt` et `.tsv` ; les
  autres séparateurs (point-virgule) sont à reprendre dans ArcGIS Pro.
- **Sources sans équivalent**, annoncées : données en mémoire, couche virtuelle, fichier en ligne ou
  dans une archive, GeoJSON, GML, GeoParquet, géodatabase mobile.
- **Jointure d'ArcGIS** : la couche lit la table principale ; la jointure est à refaire dans QGIS.
- La colonne de géométrie, la clé et le système de coordonnées d'une table de base ne sont pas
  écrits dans le .lyrx : ArcGIS Pro les retrouve lui-même.
- **À vérifier au travail** (pas d'accès à une base Oracle sur le poste de développement) :
  l'ouverture réelle d'une couche Oracle convertie, dans les deux logiciels, et la demande du
  mot de passe par ArcGIS Pro.

## Non pris en charge

**Méthodes de rendu ArcGIS** : densité de points, diagrammes, dictionnaire, variables
visuelles de couleur ou de transparence selon un champ, rotation 3D ou au hasard, normalisation, symboles
proportionnels en unités de carte ou sans variable de taille. La taille selon un champ et la rotation selon
un champ (axe Z) sont converties, voir « À savoir ».

**Méthodes de rendu QGIS** : ensemble de règles dont un filtre n'est pas compris (géométrie
`$area`, variables `@…`, tableaux, fonctions sans équivalent Arcade : seul le premier symbole est
repris), agrégation de points, déplacement de points (le symbole ou les classes sont repris,
mais les points superposés ne sont plus écartés), polygones inversés, 2,5 D,
entités fusionnées.

**Symboles** :

- Effets géométriques convertis : décalage d'un trait, « Couper », « Déplacer » sur un aplat,
  décalage du motif de tirets. Les autres effets ne le sont pas (vague, flèche…).
- Symboles SVG de QGIS : marqueurs et remplissages sont dessinés dans ArcGIS Pro (marqueur vectoriel,
  en grille pour un remplissage). Le fichier .svg doit être intégré, à côté du fichier converti, dans un
  dossier donné (`--svg`) ou déposé dans la page ; sinon un témoin le remplace et la perte est annoncée.
  Perdus : texte, image, motif, découpe, masque et filtre d'un SVG ; un dégradé devient sa couleur et sa
  transparence moyennes ; les tirets d'un trait deviennent un trait continu. Jamais ouverts : adresses web
  et chemins réseau ; pour un chemin réseau ou absolu, seul le nom du fichier est cherché dans les dossiers
  et fichiers donnés. Repris : extrémités et coins des traits, formes qui se recoupent.
  Dessinés un peu autrement, et annoncés : un dessin qui dépasse du cadre du SVG (QGIS le coupe), un trait
  étiré plus dans un sens que dans l'autre, un SVG imbriqué dans un autre. Un SVG de plus de 20 000 points
  est remplacé par un cercle.
- **Taille d'un symbole SVG définie par les données** : l'épaisseur du contour reste fixe, comme dans QGIS.
  Exception annoncée : si une partie seulement des traits a une épaisseur fixe, tous grandissent avec le
  symbole, car ArcGIS n'a qu'un réglage par marqueur.
- Effets de dessin de QGIS (ombre, halo, flou, retouche des couleurs, transformation) : non convertis,
  annoncés en perte.
- Couches de symbole QGIS sans équivalent : dégradés, flèches, marqueurs aléatoires, remplissage par forme, interpolation… La liste complète est dans
  [couverture_qgis.md](couverture_qgis.md).
- Un trait déplacé par l'effet « Déplacer » d'ArcGIS : QGIS ne sait pas déplacer un trait seul,
  il reste à sa place (annoncé).
- Options QGIS « dessiner seulement à l'intérieur du polygone » (`draw_inside_polygon`) et
  « anneaux » (`ring_filter`) : signalées « à vérifier ».

**Étiquettes** : ombre, règles de placement fines Maplex (seule la méthode principale est
reprise), lignes de rappel et appels autres que la bulle ou le fond, échelles fixées sur une
règle d'étiquettes QGIS.

**Couche** : jointures et relations de tables, filtres d'affichage, réduction d'entités,
requêtes de page, couches 3D, réseaux, services d'entités et services ArcGIS (« MapServer »).

**Rasters** : ombrage, contours, champs de vecteurs, fonctions du service, étirements par égalisation
ou spécification d'histogramme (remplacés par un étirement régulier), valeurs exclues, saturation.

## À savoir

- **Niveaux de symboles** (QGIS « Niveaux de symboles », ArcGIS « Dessin des couches de
  symboles ») : convertis dans les deux sens. ArcGIS repère chaque niveau par le nom des couches
  de symbole (« Level_0 », « Level_1 »…).
- **« Aucun symbole »** de QGIS : ArcGIS Pro reçoit un symbole unique vide (rien n'est dessiné,
  les étiquettes restent), et inversement.
- **Classe de valeurs masquée** dans QGIS (case décochée) : ArcGIS Pro ne sait pas masquer une
  classe de valeurs ; elle reçoit un symbole vide (même dessin, annoncé). Une classe ouverte
  (borne « inf ») reçoit le plus grand nombre qu'accepte ArcGIS Pro.
- **Opacité propre à un symbole** (QGIS) : ArcGIS n'en a pas ; elle est reportée sur la
  transparence de chacune des couleurs du symbole.
- **Rotation selon un champ** : la variable visuelle de rotation d'ArcGIS (axe Z, selon un champ
  ou une expression) devient l'angle « défini par les données » des marqueurs des symboles
  ponctuels dans QGIS, et inversement. Rotation « géographique » (sens horaire, 0 au nord) :
  même expression ; « arithmétique » (sens antihoraire, 0 à l'est) : QGIS reçoit `90 - (…)`
  (vérifié en faisant dessiner ArcGIS Pro : en arithmétique, la valeur 0 tourne le symbole vers
  l'est).
  ArcGIS n'a qu'une rotation pour toute la couche : si les marqueurs QGIS en ont plusieurs, la
  plus fréquente est reprise (annoncé).
- **Cadre d'étiquette** : le fond de QGIS (rectangle, rectangle arrondi, ellipse ; couleur,
  contour, marges) devient une bulle ArcGIS, et inversement ; le fond ArcGIS
  (`CIMBackgroundCallout`) est lu comme un rectangle.
- **Retrait des marqueurs aux extrémités** (ArcGIS « positions relatives » avec un retrait depuis le
  début et la fin) : devient le « Décalage le long de la ligne » de QGIS, qui n'a qu'une valeur
  pour les deux bouts (un retrait différent est averti).
- **Propriétés calculées pour chaque entité** (v1.13.0) : une taille, une épaisseur ou une couleur
  « définie par les données » dans QGIS devient, dans ArcGIS Pro, une propriété du symbole reliée à
  une expression Arcade (« Autoriser les connexions de propriétés de symbole »), et inversement.
  Sont converties : une longueur donnée par un champ ou une expression (unité convertie en points),
  l'assistant de taille de QGIS (linéaire, surface, Flannery, exponentielle ; cercles
  proportionnels) et l'assistant de rampe de couleurs (dégradé, continu ou discret). La première
  ligne de l'expression Arcade, `// lyrx2qlr {…}`, garde les réglages de l'assistant pour le retour
  vers QGIS. Restent signalés, non convertis : les décalages, angles de remplissage et autres
  propriétés, une expression Arcade écrite à la main sur plusieurs lignes, une taille en unités de carte.
- **Couleur écrite en texte** dans un champ ou donnée par une expression : ArcGIS Pro lit `#RRVVBB`, `rgb(…)`,
  `rgba(…)`, `cmyk(…)`, `hsl(…)`, QGIS lit `R,V,B,A` et `#RRVVBB`. L'expression écrite traduit d'une écriture à
  l'autre. Un texte qu'ArcGIS ne comprend pas y est dessiné en noir ; QGIS peut le comprendre ou garder la couleur fixe.
- **Couleur du projet QGIS** (`project_color('…')`) : le projet n'est pas dans le fichier. Si le nom contient le
  code de la couleur et que le fichier garde la même, elle est reprise fixe (annoncé) ; sinon, c'est une perte.
- **Taille selon un champ dans ArcGIS Pro** (variable visuelle, symboles proportionnels) : devient une taille
  définie par les données. Mesuré par le dessin : linéaire entre les deux bornes, bornée au-delà, le symbole garde
  sa taille fixe sans valeur. Dans QGIS, le décalage du marqueur, et son contour s'il grandissait, gardent leur
  valeur fixe (annoncé). Ne sont pas convertis : plusieurs paliers de taille, une taille selon l'échelle, une
  surface, une ligne avec tirets ou marqueurs.
- **Rotation d'un marqueur reliée à une expression** dans ArcGIS Pro : devient une rotation selon un champ, si
  tous les marqueurs de la couche ont la même.
- **Filtres d'affichage d'ArcGIS Pro** présents mais coupés : sans effet sur le dessin, donc non repris.
- **Trait à hachures, marqueur rempli et ellipse de QGIS** : récrits avec des marqueurs (même dessin), si le trait
  est continu et si le remplissage est uni. Les hachures décalées sont comptées par QGIS sur la ligne décalée, par
  ArcGIS Pro sur la ligne elle-même : elles glissent un peu après un angle.
- **Grille de marqueurs de QGIS décalée** (`displacement_x`, `displacement_y`) : quatre grilles régulières qui se
  complètent, car ArcGIS Pro ne sait décaler qu'une ligne sur deux, d'un demi-pas.
- **Marqueurs décalés le long d'une ligne** : positif veut dire à droite dans QGIS, à gauche dans ArcGIS Pro.
- **Trait d'épaisseur 0** dans QGIS (trait d'un pixel, pour une ligne ou le contour d'un marqueur
  simple) : ArcGIS Pro ne dessinerait rien ; il reçoit un trait de 0,75 pt (un pixel à l'écran).
- **Marqueur au centre d'une surface trouée** : QGIS calcule le centre sans tenir compte des trous,
  ArcGIS Pro (« centre de gravité ») en tient compte ; le marqueur se déplace un peu.
- **Marqueur au centre d'une surface coupée par le bord de la carte** : par défaut, QGIS découpe la
  surface à l'emprise de la carte (« Découper les entités à l'emprise du canevas ») et place le
  marqueur au centre de la partie visible, qui suit la vue quand on zoome (essai à plusieurs
  échelles, v1.13.1). ArcGIS Pro le place toujours au centre de la surface entière. Depuis QGIS, une
  information le signale ; vers QGIS, le symbole est écrit sans découpage, comme ArcGIS. Même règle
  pour les marqueurs aux sommets, aux extrémités et au milieu d'une ligne.
- **Surface en plusieurs parties, « Dessiner un point sur chaque partie » décoché** : QGIS ne place
  qu'un marqueur, sur la plus grande partie ; ArcGIS Pro, un seul aussi, mais au centre de
  l'ensemble des parties (il peut tomber entre elles). Coché, les deux logiciels en placent un par
  partie (« placePerPart », converti depuis la v1.13.1).
- **Échelle de référence de la symbologie** (QGIS, « Propriétés de la couche » > « Symbologie ») :
  un .lyrx ne peut pas la porter, c'est un réglage de la carte dans ArcGIS Pro. Le .lyrx dit
  seulement si la couche suit l'échelle de référence de la carte (« scaleSymbols »), et un
  avertissement donne l'échelle à saisir. Sans échelle de référence dans QGIS, la couche ne la suit
  pas : avant la v1.13.1, les symboles rétrécissaient en dézoomant sur une carte ArcGIS qui en avait
  une (cercles presque invisibles à l'emprise du canton).

- **Polices ESRI** : 29 caractères de « ESRI Default Marker » (les plus courants : ronds,
  carrés, triangles, polygones pleins ou creux, croix, étoiles) sont remplacés par des formes
  simples, mesurées sur la police elle-même (lot 2). Les autres caractères, et les 74 autres
  polices ESRI, restent des marqueurs de police, avec un avertissement : la police doit être
  installée sur le poste QGIS (elle l'est sur un poste qui a ArcGIS Pro).
- **Placements d'étiquettes de surfaces QGIS** « autour du centroïde » et « décalé du
  centroïde » : ArcGIS n'a pas d'équivalent ; étiquettes horizontales dans la surface
  (avertissement). « Périmètre » devient « le long de la limite » (à vérifier).
- **Hexagones venant d'ArcGIS** : QGIS ne connaît que l'hexagone pointe en haut. Un hexagone
  ArcGIS côté plat en haut est donc tourné de 30°.
- **Rasters** : composition RVB, valeurs uniques, classes et étirement sur une rampe sont convertis
  dans les deux sens. Un .lyrx ne dit pas le système de coordonnées de l'image : à donner dans QGIS si
  elle n'est pas à sa place. Des classes ArcGIS sur un champ de la table (et non sur la valeur des
  pixels) gardent couleurs et libellés, mais la valeur des pixels est à saisir. Sans statistiques dans
  le fichier, l'étirement est calculé sur la partie visible.
- **WMS, WMTS et tuiles** : l'adresse est reprise sans identifiant, clé ni jeton. QGIS ne reçoit que
  les sous-couches visibles. Un WMTS venu d'ArcGIS sans jeu de tuiles est à choisir de nouveau dans QGIS.
- **Cartes de chaleur** : rayon, champ de poids et couleurs sont repris ; la densité maximale fixée à la
  main ne l'est pas. Loin des points, ArcGIS ne dessine rien, QGIS met la première couleur.
- **Groupes de couches** : ordre, imbrication et visibilité sont gardés. QGIS n'a ni échelles ni (sans
  effet) transparence de groupe : elles passent aux couches.
- **Fichiers sans couche convertible** : aucun fichier n'est produit, le rapport l'explique.
- **Grilles de points** : ArcGIS ne décale les lignes impaires que d'un demi-pas. Un autre
  décalage QGIS est remplacé par le demi-pas, avec un avertissement.
- **Marqueurs le long d'une ligne** : les fins ArcGIS « WithHalfGap » et « WithFullGap »
  deviennent un décalage du premier marqueur dans QGIS. « WithMarkers » n'a pas d'équivalent
  (avertissement).
- **Classes non contiguës** (QGIS) : ArcGIS n'accepte que des classes qui se suivent ;
  la borne basse est ajustée et le rapport le dit.
- **Symbole « autres valeurs » des classes ArcGIS** : sans équivalent dans QGIS.
- **Catégorie NULL de QGIS** : QGIS lui donne aussi toutes les valeurs non listées. Lue depuis
  QGIS, elle devient donc aussi le symbole « autres valeurs » d'ArcGIS. Vers QGIS, une classe
  NULL sans « autres valeurs » (ou avec un autre symbole) ne peut pas être reproduite par des
  catégories : le rapport le signale (passer à un ensemble de règles « "champ" IS NULL »).
- **Tailles QGIS en unités de carte** (mètres) : ArcGIS n'a pas cette unité pour les symboles.
  Elles sont converties en points à l'**échelle de référence** de la couche, tirée de sa plage
  de visibilité (ou gardées telles quelles s'il n'y en a pas), avec un avertissement : le
  symbole ne grandira plus en zoomant.
- **Formes de marqueur ArcGIS libres** (flèches, pictogrammes, plusieurs graphiques) : une forme que
  QGIS connaît exactement devient un marqueur simple ; toute autre devient un marqueur SVG intégré au
  fichier, avec toutes ses couleurs et son point d'ancrage. Les caractères placés dans un marqueur
  deviennent des marqueurs de police. Restent en perte annoncée : effets géométriques, halo, textes de
  plusieurs caractères, découpe du contenu, couleur calculée d'un dessin, et pour un élément placé dans le
  marqueur : angle et étirement de son symbole, décalage de son texte. Un marqueur illisible, ou
  au-delà de 200 000 points par fichier, est remplacé par un cercle de même taille.
- **Caractères de police** : QGIS les centre un peu autrement qu'ArcGIS (quelques points d'écart).
  L'étirement en largeur d'un caractère n'est pas repris ; le rapport le dit.
- **Taille d'une image** : ArcGIS règle la hauteur, QGIS la largeur. La conversion lit les proportions dans
  l'image (PNG, GIF, BMP, JPEG intégrés). Pour une image d'un autre format ou restée dans un fichier à
  part, les proportions sont inconnues : elle est traitée comme carrée et le rapport le dit.
- **Point d'ancrage d'un caractère** : repris dans le décalage s'il est donné en points ; donné en part de la
  taille du caractère, il n'est pas repris et le rapport le dit.
- **Champ comparé à un nombre** : QGIS trouve `"code" = '7'` vrai pour un champ entier, Arcade non. L'expression
  écrite compare donc au nombre et au texte : `($feature.code == "7" || $feature.code == 7)`. Restent
  différents : un champ texte « 007 » comparé au nombre 7 (vrai dans QGIS seulement), et une valeur
  vide avec `<>` ou `NOT IN` (exclue par QGIS, gardée par Arcade).
- **Marqueurs le long du contour d'une surface** : ArcGIS parcourt le contour en sens horaire. L'option
  « Forcer la règle de la main droite » est donc écrite dans les symboles de surface pour QGIS, sinon les
  marqueurs décalés ou orientés passeraient de l'autre côté du contour selon le sens des données. Dans l'autre
  sens, si l'option est décochée dans QGIS et que ces marqueurs peuvent changer de côté, le rapport le dit.
- **Substitutions de couleurs d'une image ArcGIS** (motifs BMP repeints) : l'image est repeinte
  et écrite en PNG pour QGIS. Pour une image d'un autre format, les substitutions sont
  perdues (avertissement).
- **Motifs de brosse QGIS** (« b_diagonal », « cross »…) : remplacés par un aplat dans ArcGIS
  (avertissement) ; préférer « Remplissage par motif de lignes » dans QGIS.
- **Shapefile sans fichier .cpg** : QGIS peut lire les accents avec le mauvais encodage ; une
  valeur de classe contient alors « � » et ne correspond plus à rien dans ArcGIS. Le rapport le
  signale : ajouter un .cpg (UTF-8 ou latin-1) au shapefile et refaire la symbologie dans QGIS.
- **Expressions** : les plus simples (champs, concaténations, majuscules…) sont traduites
  par les règles de `expressions.json`. Les conditions (=, AND, OR, NOT, IN, IS NULL, LIKE simple,
  CASE WHEN, substr, lower…) sont lues en arbre par `syntaxe.py` et traduites en Arcade dans les
  deux sens (`When`, `Includes`, `== null`, `Find`, `Mid`). Les autres sont recopiées et marquées
  « à vérifier ».
- **Secrets dans les sources** : identifiants, jetons et mots de passe sont retirés des adresses et des connexions ; un
  fichier désigné par une telle adresse est à reconnecter (perte). Filtres et requêtes ne sont jamais modifiés : un champ
  peut s'appeler « token » et sa valeur est gardée. Une requête qui contient une connexion avec son mot de passe
  (`dblink('… password=…')`) n'est pas reprise (perte). Toute source que le logiciel cible ne peut pas relier est une perte.
- **Valeurs NULL dans les conditions** : pour QGIS, « NULL < 5 » et « NULL <> 1 » ne sont pas vrais ; pour Arcade, si
  (NULL y vaut 0). Vers ArcGIS Pro, ces comparaisons sont écrites `($feature.a != null && $feature.a < 5)`, et la
  lecture retire cette garde. Une expression Arcade écrite à la main sans elle est traduite telle quelle : le rapport
  le signale. `IsEmpty($feature.a)`, vrai aussi pour un texte vide, devient `("a" IS NULL OR "a" = '')`.
- **Ensemble de règles QGIS** (depuis la v1.12.0) : il devient des valeurs uniques sur une
  expression Arcade `When(condition 1, "classe 1", condition 2, "classe 2", …)`. Les règles
  imbriquées sont jointes par AND. Les règles qui se superposent donnent une classe par combinaison
  possible (« A + B »), symboles empilés comme dans QGIS ; les filtres qui s'excluent (« type = 1 » et
  « type = 2 ») n'en créent pas. Au-delà de 400 combinaisons essayées, ou de 60 classes (3 par règle s'il y a
  plus de 20 règles), une entité ne reçoit que le symbole de la première règle : le rapport le signale.
  Une règle décochée ou hors de ses échelles n'est pas dessinée, mais « ELSE » ne la remplace pas (comme QGIS) ;
  un groupe sans symbole retient aussi l'entité dès qu'un de ses enfants l'a retenue.
  Des règles superposées d'opacités différentes prennent celle de la dernière (signalé).
- **Échelles propres à une règle ou à une classe** : écrites sur les symboles des classes d'ArcGIS Pro (échelles
  du symbole et « autres symboles »), et relues en ensemble de règles dans QGIS. ArcGIS Pro 3.7 ignore les
  échelles d'un « Symbole unique » : la couche reçoit alors des valeurs uniques à une seule classe. Quand deux
  plages d'ArcGIS se recouvrent, il dessine le symbole qui s'arrête le plus tôt en dézoomant : QGIS reçoit
  des plages découpées de la même façon. À l'échelle exacte d'une limite, les deux logiciels peuvent choisir
  chacun un côté.
- **Vérification dans ArcGIS Pro** (lot 2, ArcGIS Pro 3.7, novembre 2026) : les .lyrx produits
  à partir de tous les fichiers de test sont ouverts et réenregistrés par ArcGIS, et dessinés à
  côté de l'original. Voir [lot2.md](lot2.md). Les dessins ne seront jamais identiques au
  pixel près : lissage des bords, origine des hachures et position des glyphes de police
  diffèrent légèrement d'un logiciel à l'autre. Un trait plus fin qu'un pixel est dessiné plein
  par QGIS et pâli par ArcGIS. Le lot 2.1 a dessiné de même tout le corpus réel, sur des
  données fabriquées.
- **Polices** : un symbole de police ne se dessine bien que si la police est installée sur le
  poste (« OSMasterMap » d'Ordnance Survey, polices ESRI dans QGIS…). Sinon chaque logiciel
  dessine des carrés vides ou une police de remplacement.

Pour ajouter un cas, voir [catalogues.md](catalogues.md).
