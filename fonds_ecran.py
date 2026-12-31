# -*- coding: utf-8 -*-
"""
Fonds d'écran téléphone et PC à partir des photos retenues dans les albums.

- Téléphone : photos verticales d'abord. PC : photos horizontales d'abord.
- L'autre orientation n'est utilisée que si le recadrage garde assez de pixels
  et l'essentiel du sujet, sans couper de visage.
- Chaque image est rognée aux dimensions exactes de l'écran, puis améliorée.
- Les photos d'origine ne sont jamais modifiées.
"""

import hashlib
import json
import os
from pathlib import Path

import numpy as np

import amelioration
import config_tri
import developpement

DOSSIERS = {"tel": "Téléphone", "pc": "PC"}
AGRANDISSEMENT_MAX = 2.0           # bonne orientation, avec l'IA
AGRANDISSEMENT_MAX_SANS_IA = 1.3
AGRANDISSEMENT_MAX_AUTRE = 1.1     # autre orientation : il faut de vrais pixels


def ecran(cle):
    """(largeur, hauteur) de l'écran réglé pour « tel » ou « pc »."""
    defaut = (1440, 3120) if cle == "tel" else (3840, 2160)
    try:
        w, h = (int(v) for v in config_tri.config_locale().get(f"ecran_{cle}", "").split("x"))
    except ValueError:
        return defaut
    return (min(w, h), max(w, h)) if cle == "tel" else (max(w, h), min(w, h))


def verifier_ecran(texte):
    w, h = (int(v) for v in str(texte).lower().split("x"))
    if not (480 <= min(w, h) and max(w, h) <= 8000):
        raise ValueError("Dimensions d'écran inattendues.")
    return f"{w}x{h}"


def dossier_fonds() -> Path:
    c = config_tri.config_locale()
    return Path(c.get("dossier_fonds") or Path(c["dossier_import"]) / "Fonds d'écran")


def lire_index(racine: Path):
    try:
        return json.loads((racine / "fonds.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def ecrire_index(racine: Path, index):
    racine.mkdir(parents=True, exist_ok=True)
    tmp = racine / "fonds.tmp"
    tmp.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, racine / "fonds.json")


def choisir_cadre(W, H, largeur, hauteur, sal, visages, avec_ia, sujet_min):
    """((x, y, l, h), infos) du meilleur recadrage, ou (None, raison) s'il ne serait pas bon."""
    bonne = (W > H * 1.05) if largeur > hauteur else (H > W * 1.05)
    ratio = largeur / hauteur
    cw = round(H * ratio) if W / H > ratio else W
    agr = largeur / cw
    limite = AGRANDISSEMENT_MAX_AUTRE if not bonne else AGRANDISSEMENT_MAX if avec_ia else AGRANDISSEMENT_MAX_SANS_IA
    if agr > limite:
        return None, "pas assez de pixels pour cet écran"
    if visages:
        sal = sal.copy()
        fy, fx = sal.shape[0] / H, sal.shape[1] / W
        for x, y, w, h in visages:
            sal[int(y * fy):int((y + h) * fy) + 1, int(x * fx):int((x + w) * fx) + 1] += 3 * sal.max()
    x, y, cw, ch = developpement.cadre(W, H, sal, largeur, hauteur)
    for vx, vy, vw, vh in visages:
        if vx < x or vy < y or vx + vw > x + cw or vy + vh > y + ch:
            return None, "un visage serait coupé"
    fort = np.clip(sal - sal.mean(), 0, None)  # ce qui ressort de l'image
    sh, sw = sal.shape
    zone = fort[int(y / H * sh):int(np.ceil((y + ch) / H * sh)), int(x / W * sw):int(np.ceil((x + cw) / W * sw))]
    sujet = float(zone.sum() / (fort.sum() + 1e-6))
    if not bonne and sujet < sujet_min:
        return None, f"le recadrage ne garderait que {sujet:.0%} du sujet"
    return (x, y, cw, ch), {"bonne_orientation": bonne, "agrandissement": round(agr, 2), "sujet": round(sujet, 2)}


def _signature(p, cle, dims, force, cfg):
    f = p.get("raw") or p.get("jpg")
    retouche = {k: cfg[k] for k in ("force_exposition", "contraste_local", "vibrance", "reduction_bruit",
                                    "sujet_min_autre_orientation")}
    brut = json.dumps([os.path.basename(f), p.get("poids"), p.get("rotation", 0), p.get("recup"), dims, force,
                       retouche, cle], sort_keys=True)
    return hashlib.sha1(brut.encode()).hexdigest()[:12]


def cle_photo(p):
    """La même photo rangée dans deux albums ne donne qu'un fond d'écran."""
    f = p.get("raw") or p.get("jpg")
    return hashlib.sha1(f"{os.path.basename(f).lower()}|{p.get('poids')}|{round(p['date'])}".encode()).hexdigest()[:12]


def creer(photos, types, progres, actif=lambda: True):
    """photos : [(sid, nom de l'album, photo)]. Crée les fonds manquants, renvoie un bilan."""
    cfg, _ = config_tri.charger()
    developpement.recharger_reglages()
    racine = dossier_fonds()
    index = lire_index(racine)
    force, sujet_min = cfg["force_ia_fonds"], cfg["sujet_min_autre_orientation"]
    progres("Chargement de l'IA", 0, 0)
    avec_ia = force > 0 and amelioration.obtenir() is not None
    bilan = {"tel": 0, "pc": 0, "deja": 0, "erreurs": [], "ia": avec_ia}
    uniques = {}
    for sid, album, p in photos:
        uniques.setdefault(cle_photo(p), (sid, album, p))
    for k, (cle, (sid, album, p)) in enumerate(uniques.items(), 1):
        if not actif():
            break
        progres("Création des fonds d'écran", k, len(uniques), album)
        img = None
        for t in types:
            dims = ecran(t)
            idf = f"{t}-{cle}"
            sig = _signature(p, t, dims, force, cfg) + ("i" if avec_ia else "")
            ancien = index.get(idf)
            if ancien and ancien["sig"] == sig and (ancien.get("ecarte") or not ancien.get("fichier")
                                                    or (racine / ancien["fichier"]).exists()):
                bilan["deja"] += 1
                continue
            try:
                if img is None:
                    lin, est_raw = developpement.charger_lineaire(p)
                    img = developpement.developper_photo(p, lin, est_raw)
                    del lin
                    H, W = img.shape[:2]
                    sal, vis = developpement.carte_saillance(img), amelioration.visages(img)
                boite, infos = choisir_cadre(W, H, *dims, sal, vis, avec_ia, sujet_min)
                entree = {"sig": sig, "type": t, "sid": sid, "photo": p["id"], "album": album,
                          "ecarte": bool(ancien and ancien.get("ecarte"))}
                if ancien and ancien.get("fichier"):
                    for d in (racine, racine / "Écartés"):
                        (d / ancien["fichier"]).unlink(missing_ok=True)
                if boite is None:
                    index[idf] = {**entree, "fichier": None, "refus": infos}
                else:
                    x, y, cw, ch = boite
                    rendu, raisons, par_ia = amelioration.ameliorer(img[y:y + ch, x:x + cw], *dims, force)
                    nom = "".join(c for c in p["id"] if c not in '<>:"/\\|?*')[:80]
                    fichier = f"{DOSSIERS[t]}/{nom}_{cle[:5]}.jpg"
                    cible = (racine / "Écartés" / fichier) if entree["ecarte"] else racine / fichier
                    cible.parent.mkdir(parents=True, exist_ok=True)
                    developpement.sauver_jpeg(rendu, str(cible), developpement.exif_pour_export(p))
                    index[idf] = {**entree, **infos, "fichier": fichier, "corrections": raisons, "ia": par_ia}
                    bilan[t] += 1
            except Exception as exc:
                bilan["erreurs"].append(f"{p['id']} : {exc}")
        if k % 10 == 0:
            ecrire_index(racine, index)
    ecrire_index(racine, index)
    return bilan


def ecarter(idf, oui=True):
    """Retire un fond du dossier (rangé dans « Écartés », il ne sera pas recréé) ou le remet."""
    racine = dossier_fonds()
    index = lire_index(racine)
    e = index[idf]
    actuel, rebut = racine / e["fichier"], racine / "Écartés" / e["fichier"]
    src, dst = (actuel, rebut) if oui else (rebut, actuel)
    if src.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, dst)
    e["ecarte"] = oui
    ecrire_index(racine, index)


def chemin(idf) -> Path:
    racine = dossier_fonds()
    e = lire_index(racine)[idf]
    return (racine / "Écartés" if e.get("ecarte") else racine) / e["fichier"]
