# -*- coding: utf-8 -*-
"""
Amélioration par IA des fonds d'écran : grain, léger flou, agrandissement.

Modèle Real-ESRGAN « general x4 v3 » (licence BSD-3, 5 Mo), gratuit et local :
quelques secondes par image sur une carte NVIDIA, plus long sur le processeur.
Une image déjà nette et propre n'est pas touchée : l'IA inventerait des détails.
Un gros flou ne se rattrape pas ; ces photos sont écartées avant.
"""

import hashlib
import os
import urllib.request

import cv2
import numpy as np

import analyse
import config_tri

URL_MODELE = "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth"
SHA256 = "8dc7edb9ac80ccdc30c3a5dca6616509367f05fbc184ad95b731f05bece96292"
FICHIER = config_tri.DONNEES / "modeles" / "realesr-general-x4v3.pth"
_MODELE = {}


def telecharger():
    if FICHIER.exists():
        return
    FICHIER.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(URL_MODELE, timeout=60) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise RuntimeError("Le modèle d'IA téléchargé est incomplet : réessaie.")
    tmp = FICHIER.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, FICHIER)


def obtenir():
    """(modèle, appareil), ou None si l'IA n'est pas installée ou pas téléchargeable."""
    if _MODELE:
        return _MODELE["m"]
    try:
        import torch
        from torch import nn
        import torch.nn.functional as F
    except Exception:
        return None
    try:
        telecharger()
    except Exception as exc:
        print(f"  ! Modèle d'amélioration indisponible : {exc}")
        return None

    class Reseau(nn.Module):  # architecture SRVGGNetCompact de Real-ESRGAN
        def __init__(self):
            super().__init__()
            c = [nn.Conv2d(3, 64, 3, 1, 1), nn.PReLU(64)]
            for _ in range(32):
                c += [nn.Conv2d(64, 64, 3, 1, 1), nn.PReLU(64)]
            self.body = nn.ModuleList(c + [nn.Conv2d(64, 48, 3, 1, 1)])

        def forward(self, x):
            y = x
            for couche in self.body:
                y = couche(y)
            return F.pixel_shuffle(y, 4) + F.interpolate(x, scale_factor=4, mode="nearest")

    etat = torch.load(str(FICHIER), map_location="cpu", weights_only=True)
    m = Reseau()
    m.load_state_dict(etat.get("params", etat))
    appareil = "cuda" if torch.cuda.is_available() else "cpu"
    m = m.eval().to(appareil)
    if appareil == "cuda":
        m = m.half()
    _MODELE["m"] = (m, appareil)
    return _MODELE["m"]


def _x4(rgb, taille=384, marge=16):
    """Agrandit par tuiles (la mémoire de la carte graphique reste limitée) : 4 fois, ou 2 fois
    pour une grande photo, dont la version x4 ne tiendrait pas en mémoire."""
    import torch
    m, appareil = obtenir()
    h, w = rgb.shape[:2]
    f = 2 if h * w > 3_000_000 else 4
    sortie = np.empty((h * f, w * f, 3), np.uint8)
    with torch.inference_mode():
        for y in range(0, h, taille):
            for x in range(0, w, taille):
                y0, x0 = max(0, y - marge), max(0, x - marge)
                y1, x1 = min(h, y + taille + marge), min(w, x + taille + marge)
                t = torch.from_numpy(rgb[y0:y1, x0:x1].astype(np.float32) / 255).permute(2, 0, 1)[None].to(appareil)
                r = m(t.half() if appareil == "cuda" else t)[0].float().clamp(0, 1)
                r = (r * 255 + 0.5).byte().permute(1, 2, 0).cpu().numpy()
                ye, xe = min(h, y + taille), min(w, x + taille)
                r = r[(y - y0) * 4:(ye - y0) * 4, (x - x0) * 4:(xe - x0) * 4]
                if f == 2:
                    r = cv2.resize(r, (r.shape[1] // 2, r.shape[0] // 2), interpolation=cv2.INTER_AREA)
                sortie[y * f:ye * f, x * f:xe * f] = r
    return sortie


def _activite(rgb):
    """Détail très fin en chaque point : le grain, mais aussi les textures (feuilles, briques…)."""
    g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    n = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], np.float32)  # insensible aux dégradés
    return np.abs(cv2.filter2D(g, -1, n)) * float(np.sqrt(np.pi / 2) / 6)


def grain(rgb):
    """Écart-type du grain (0-255), mesuré dans les zones les plus lisses : les textures ne comptent pas."""
    r = _activite(rgb)[1:-1, 1:-1]
    h, w = (d // 16 * 16 for d in r.shape)
    if h < 64 or w < 64:
        return 0.0
    blocs = r[:h, :w].reshape(h // 16, 16, w // 16, 16).mean(axis=(1, 3))
    return float(np.percentile(blocs, 5))


def besoin(rgb, agrandissement):
    """De 0 (image nette et propre) à 1 (à améliorer), et les raisons."""
    g = cv2.cvtColor(analyse.redimensionner(rgb, analyse.TAILLE_APERCU), cv2.COLOR_RGB2GRAY)
    flou = float(np.clip((23 - analyse.nettete(g)) / 7, 0, 1))
    bruit = float(np.clip((grain(rgb) - 2.3) / 3.5, 0, 1))
    agr = float(np.clip((agrandissement - 1.05) / 0.6, 0, 1))
    raisons = [n for n, v in (("grain", bruit), ("léger flou", flou), ("agrandissement", agr)) if v > 0.15]
    return max(flou, bruit, agr), raisons


def ameliorer(crop, largeur, hauteur, force, demande=False):
    """Met le recadrage à la taille exacte de l'écran et l'améliore si besoin.
    demande : l'utilisateur l'a demandé pour cette photo, on améliore même si elle paraît propre.
    Renvoie (image, raisons, vrai si l'IA a servi)."""
    agr = largeur / crop.shape[1]
    base = cv2.resize(crop, (largeur, hauteur), interpolation=cv2.INTER_AREA if agr < 1 else cv2.INTER_LANCZOS4)
    b, raisons = besoin(base, agr)
    if demande and not raisons:
        b, raisons = 0.3, ["grain"]
    if force <= 0 or not raisons:
        return base, [], False
    if obtenir() is not None:
        # Flou : on part d'une version réduite, où il a presque disparu, et l'IA recrée le détail.
        # Grain seul : on réduit peu, pour garder le vrai détail. Image petite : ses vrais pixels.
        e = 0.5 if "léger flou" in raisons else (1.0 if obtenir()[1] == "cuda" else 0.75) if "grain" in raisons else 1.0
        e = min(e, 1 / agr)
        petit = cv2.resize(crop, (max(8, round(largeur * e)), max(8, round(hauteur * e))), interpolation=cv2.INTER_AREA)
        ia = cv2.resize(_x4(petit), (largeur, hauteur), interpolation=cv2.INTER_AREA).astype(np.float32)
        par_ia = True
    else:
        ia = base
        if "grain" in raisons:
            ia = cv2.fastNlMeansDenoisingColored(cv2.cvtColor(base, cv2.COLOR_RGB2BGR), None, 3, 6, 5, 15)
            ia = cv2.cvtColor(ia, cv2.COLOR_BGR2RGB)
        ia = ia.astype(np.float32)
        ia += 0.5 * (ia - cv2.GaussianBlur(ia, (0, 0), 1.5))
        par_ia = False
    b32 = base.astype(np.float32)
    ia += cv2.GaussianBlur(b32, (0, 0), 12) - cv2.GaussianBlur(ia, (0, 0), 12)  # couleurs d'origine conservées
    melange = np.full((hauteur, largeur), min(1.0, force * (0.5 + 0.7 * b)), np.float32)
    if raisons == ["grain"]:  # le grain ne se voit pas dans les textures : on y garde l'image d'origine
        act = cv2.GaussianBlur(_activite(base), (0, 0), 6)
        melange *= np.clip(2.5 * grain(base) / (act + 1e-3), 0.25, 1)
    for x, y, w, h in visages(base):  # l'IA déforme facilement les visages : on y va doucement
        cv2.ellipse(melange, (x + w // 2, y + h // 2), (int(w * 0.75), int(h * 0.9)), 0, 0, 360,
                    float(melange.max() * 0.35), -1)
    melange = cv2.GaussianBlur(melange, (0, 0), 15)[..., None]
    return np.clip(b32 * (1 - melange) + ia * melange + 0.5, 0, 255).astype(np.uint8), raisons, par_ia


def visages(rgb):
    """Rectangles des visages, à l'échelle de l'image donnée."""
    petit = analyse.redimensionner(rgb, 900)
    f = rgb.shape[1] / petit.shape[1]
    return [tuple(int(v * f) for v in r)
            for r in analyse.liste_visages(cv2.cvtColor(petit, cv2.COLOR_RGB2GRAY))]
