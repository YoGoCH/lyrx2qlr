"""Symboles SVG nommés, sans leur contenu, par un fichier QGIS.

Le cœur n'ouvre aucun fichier : l'appelant (ligne de commande, extension, page web) lui passe un
« résolveur », une fonction qui reçoit le nom écrit dans le fichier QGIS et renvoie le contenu du SVG,
ou None s'il est introuvable.
"""
from __future__ import annotations

from typing import Callable, Optional

Resolveur = Callable[[str], Optional[bytes]]
