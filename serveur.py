# -*- coding: utf-8 -*-
"""
Application locale de Tri Photos : un petit serveur sur TON PC (rien n'est mis
en ligne) qui affiche l'appli dans le navigateur.

- Accueil : sorties déjà triées, import de la carte SD, ouverture d'un dossier.
- Tri d'une sortie : grille, diaporama en pleine qualité, décisions, export.
- Réglages, accès depuis le téléphone (même Wi-Fi), analyse en arrière-plan.
"""

import glob
import hashlib
import io
import platform
import sys
import json
import os
import secrets
import shutil
import socket
import threading
import time
import traceback
from collections import OrderedDict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urlparse

from PIL import Image

import amelioration
import analyse
import config_tri
import dates_lieux
import developpement
import fonds_ecran
import google_photos
import takeout

DOSSIER_OUTIL = Path(__file__).resolve().parent
STATUTS = ("meilleure", "garder", "supprimer")
EXT_PHOTOS = analyse.EXT_RAW | analyse.EXT_IMG
PORT_TELEPHONE = 8766
STATIQUES = {"/static/leaflet.js": "text/javascript", "/static/leaflet.css": "text/css",
             "/static/layers.png": "image/png", "/static/layers-2x.png": "image/png"}


def version():
    try:
        return (DOSSIER_OUTIL / "VERSION").read_text(encoding="utf-8").strip()
    except Exception:
        return "dev"


def sid_de(dossier) -> str:
    return hashlib.sha1(str(Path(dossier).resolve()).lower().encode("utf-8")).hexdigest()[:10]


def lire_json(chemin: Path, defaut):
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except Exception:
        return defaut


_CACHE_JSON = {}


def lire_json_cache(chemin: Path, defaut):
    """Comme lire_json, sans relire un fichier inchangé (l'accueil se rafraîchit sans cesse).
    Le résultat est partagé : ne pas le modifier."""
    try:
        st = chemin.stat()
        cle = (st.st_mtime_ns, st.st_size)
        connu = _CACHE_JSON.get(str(chemin))
        if connu is None or connu[0] != cle:
            connu = _CACHE_JSON[str(chemin)] = (cle, json.loads(chemin.read_text(encoding="utf-8")))
        return connu[1]
    except Exception:
        return defaut


def ecrire_json(chemin: Path, donnees):
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_suffix(".tmp")
    tmp.write_text(json.dumps(donnees, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, chemin)


def taille_lisible(dossier: Path):
    o = sum(f.stat().st_size for f in dossier.iterdir() if f.is_file())
    return f"{o / 1e9:.1f} Go".replace(".", ",") if o >= 1e9 else f"{max(1, round(o / 1e6))} Mo"


def noter_erreur(texte):
    """Garde une trace des erreurs dans %LOCALAPPDATA%\\TriPhotos\\erreurs.log (page Diagnostic)."""
    try:
        f = config_tri.DONNEES / "erreurs.log"
        if f.exists() and f.stat().st_size > 500_000:
            f.write_text(f.read_text(encoding="utf-8", errors="replace")[-200_000:], encoding="utf-8")
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(f"--- {datetime.now():%d/%m/%Y %H:%M:%S}\n{texte.rstrip()}\n")
    except Exception:
        pass


def diagnostic():
    import importlib
    infos = {"Tri Photos": version(), "Python": f"{platform.python_version()} ({sys.executable})",
             "Windows": platform.platform(), "Dossier des données": str(config_tri.DONNEES)}
    for mod in ("numpy", "cv2", "PIL", "rawpy", "exifread", "pillow_heif", "torch", "open_clip"):
        try:
            m = importlib.import_module(mod)
            infos[mod] = getattr(m, "__version__", "ok")
        except Exception as exc:
            infos[mod] = f"absent ({type(exc).__name__}: {str(exc)[:120]})"

    def fin(nom, n):
        try:
            return "\n".join((config_tri.DONNEES / nom).read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
        except Exception:
            return "(vide)"
    return {"infos": infos, "erreurs": fin("erreurs.log", 80), "installation_ia": fin("installation_ia.log", 40),
            "orientation": diagnostic_orientation()}


def diagnostic_orientation(nb=25):
    """Pour la dernière sortie : ce que disent l'EXIF et LibRaw de l'orientation de chaque photo."""
    biblio = lire_json(config_tri.DONNEES / "bibliotheque.json", [])
    if not biblio:
        return []
    s = max(biblio, key=lambda x: x.get("ajoute", 0))
    a = lire_json(Path(s["dossier"]) / "_TRI" / "analyse.json", {})
    lignes = []
    for p in a.get("photos", [])[:nb]:
        l = {"photo": p["id"], "taille": f"{p.get('largeur')}x{p.get('hauteur')}",
             "rotation_appli": p.get("rotation", 0), "orientation_retenue": p.get("orientation_appareil")}
        for cle in ("raw", "jpg"):
            f = p.get(cle)
            if f and os.path.exists(f):
                try:
                    l[f"exif_{cle}"] = analyse.lire_exif(f)["orientation"]
                except Exception as exc:
                    l[f"exif_{cle}"] = f"erreur {exc}"
        if p.get("raw") and analyse.rawpy is not None and os.path.exists(p["raw"]):
            try:
                with analyse.rawpy.imread(p["raw"]) as raw:
                    l["libraw_flip"] = int(raw.sizes.flip)
                    try:
                        t = raw.extract_thumb()
                        l["apercu_integre"] = "jpeg" if t.format == analyse.rawpy.ThumbFormat.JPEG else "bitmap"
                    except Exception as exc:
                        l["apercu_integre"] = f"aucun ({type(exc).__name__})"
            except Exception as exc:
                l["libraw_flip"] = f"erreur {exc}"
        lignes.append(l)
    return lignes


def ecran_du_pc():
    """Définition réelle de l'écran principal (« 2560x1440 »), sans l'effet du zoom de Windows."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class DEVMODE(ctypes.Structure):
        _fields_ = [("nom", wintypes.WCHAR * 32), ("versions", wintypes.WORD * 2), ("taille", wintypes.WORD),
                    ("extra", wintypes.WORD), ("champs", wintypes.DWORD), ("union", ctypes.c_byte * 16),
                    ("divers", ctypes.c_short * 5), ("forme", wintypes.WCHAR * 32), ("dpi", wintypes.WORD),
                    ("bits", wintypes.DWORD), ("largeur", wintypes.DWORD), ("hauteur", wintypes.DWORD),
                    ("reste", ctypes.c_byte * 64)]
    m = DEVMODE()
    m.taille = 220
    if not ctypes.windll.user32.EnumDisplaySettingsW(None, -1, ctypes.byref(m)) or not m.largeur:
        return None
    return f"{m.largeur}x{m.hauteur}"


def ouvrir_dossier(chemin: Path):
    try:
        if os.name == "nt":
            os.startfile(str(chemin))  # type: ignore[attr-defined]
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Une sortie en cours de tri
# ---------------------------------------------------------------------------
class Session:
    def __init__(self, dossier: Path):
        self.dossier = dossier
        self.sortie = dossier / "_TRI"
        self.apercu = google_photos.est_apercu(dossier)  # premier tri : versions réduites seulement
        self.analyse = lire_json(self.sortie / "analyse.json", None)
        if not self.analyse:
            raise FileNotFoundError("Cette sortie n'a pas encore été analysée.")
        self.photos = {p["id"]: p for p in self.analyse["photos"]}
        self.fichier_decisions = self.sortie / "decisions.json"
        self.fichier_deplacements = self.sortie / "deplacements.json"
        self.decisions = lire_json(self.fichier_decisions, {})
        for pid, p in self.photos.items():
            if self.decisions.get(pid) not in STATUTS:
                self.decisions[pid] = {"meilleure": "meilleure", "rejet": "supprimer"}.get(p["suggestion"], "garder")
        self.decisions = {k: v for k, v in self.decisions.items() if k in self.photos}
        self.verrou = threading.Lock()
        self.verrous_rendu = {}
        self.export = {"etat": "repos", "fait": 0, "total": 0, "message": ""}
        self.envoi = {"etat": "repos", "fait": 0, "total": 0, "message": ""}
        self.fichier_recup = self.sortie / "recuperation.json"
        self.recup = {k: v for k, v in lire_json(self.fichier_recup, {}).items() if k in self.photos}
        self.fichier_ia = self.sortie / "ameliorations.json"
        self.ia = {k: v for k, v in lire_json(self.fichier_ia, {}).items() if k in self.photos}
        self.lin_cache = OrderedDict()  # images RAW développées en mémoire pour l'outil « Retoucher »
        self.rapprochements = {}  # recalages proposés d'après un autre appareil : 1re photo de la série -> résultat
        self.copies = {}  # copies JPEG retouchées : pid -> état
        self.actif = True
        self.prechauffee = False
        # identifiant de l'analyse (change à chaque réanalyse)
        self.jeton = hashlib.sha1(str(self.analyse.get("date_analyse", "")).encode()).hexdigest()[:6]
        (self.sortie / "cache" / "original").mkdir(parents=True, exist_ok=True)
        (self.sortie / "cache" / "retouche").mkdir(parents=True, exist_ok=True)
        self.sauver_decisions()

    def pleine_taille(self):
        if self.apercu:
            raise RuntimeError("Ce premier tri ne contient que des versions réduites : télécharge d'abord "
                               "celles que tu gardes (page Google Photos).")

    def photo(self, pid):
        """Infos d'une photo + ses réglages « Récupérer » éventuels (pour les rendus et l'export)."""
        return dict(self.photos[pid], recup=self.recup.get(pid))

    def sauver_analyse(self):
        with self.verrou:
            ecrire_json(self.sortie / "analyse.json", self.analyse)

    def oublier_rendus(self, pid):
        for type_ in ("original", "retouche"):
            for f in (self.sortie / "cache" / type_).glob(f"{glob.escape(pid)}_r*.jpg"):
                f.unlink(missing_ok=True)
        self.lin_cache.pop(pid, None)

    # --- Amélioration IA en pleine taille ----------------------------------------------
    # Pour chaque photo : « proposee » (à valider), « gardee » (jointe à l'export), « refusee »
    # ou « inutile » (déjà nette et propre). L'original n'est jamais modifié.
    def fichier_ameliore(self, pid):
        return self.sortie / "ameliorees" / f"{pid}_IA.jpg"

    def fichier_avant(self, pid):
        return self.sortie / "cache" / "avant" / f"{pid}.jpg"

    def ameliorer(self, ids, demande, progres):
        """Crée les versions améliorées. Sans demande précise, seulement celles qui en ont besoin."""
        cfg, _ = config_tri.charger()
        force = cfg["force_ia_fonds"] or 0.7
        bilan, erreurs = {"proposee": 0, "inutile": 0}, []
        for k, pid in enumerate(ids, 1):
            progres("Amélioration IA", k, len(ids), pid)
            try:
                p = self.photo(pid)
                lin, est_raw = developpement.charger_lineaire(p)
                img = developpement.developper_photo(p, lin, est_raw)
                del lin
                h, w = img.shape[:2]
                rendu, raisons, par_ia = amelioration.ameliorer(img, w, h, force, demande)
                etat = "proposee" if par_ia else "inutile"
                if par_ia:
                    exif = developpement.exif_pour_export(p, avec_lieu=True)
                    for f, image in ((self.fichier_avant(pid), img), (self.fichier_ameliore(pid), rendu)):
                        f.parent.mkdir(parents=True, exist_ok=True)
                        developpement.sauver_jpeg(image, str(f), exif)
                self.ia[pid] = {"etat": etat, "raisons": raisons, "v": int(time.time())}
                self.sauver_ia()
                bilan[etat] += 1
            except Exception as exc:
                noter_erreur(f"Amélioration IA de {pid}\n{traceback.format_exc()}")
                erreurs.append(f"{pid} : {exc}")
        return bilan, erreurs

    def sauver_ia(self):
        with self.verrou:
            ecrire_json(self.fichier_ia, self.ia)

    def choisir_ia(self, pid, garder):
        self.ia[pid]["etat"] = "gardee" if garder else "refusee"
        self.sauver_ia()

    def oublier_ia(self, pid):
        """La photo a changé (rotation, retouche) : sa version améliorée n'est plus à jour."""
        if self.ia.pop(pid, None):
            self.fichier_ameliore(pid).unlink(missing_ok=True)
            self.fichier_avant(pid).unlink(missing_ok=True)
            self.sauver_ia()

    # --- Rotation ------------------------------------------------------------------
    def pivoter(self, pid, sens):
        sens = 90 if sens >= 0 else 270
        p = self.photos[pid]
        p["rotation"] = (p.get("rotation", 0) + sens) % 360
        p["largeur"], p["hauteur"] = p["hauteur"], p["largeur"]
        mini = self.sortie / "miniatures" / p["miniature"]
        with Image.open(mini) as im:
            im = im.rotate(-sens, expand=True)  # PIL tourne dans le sens inverse des aiguilles d'une montre
            im.save(mini, quality=90)
        if "redressée automatiquement" in p.get("badges", []) and p["rotation"] != p.get("rotation_auto"):
            p["badges"] = [b for b in p["badges"] if b != "redressée automatiquement"]
        self.oublier_rendus(pid)
        self.oublier_ia(pid)
        self.sauver_analyse()
        return p["rotation"]

    # --- Dates et lieux -------------------------------------------------------------
    def infos_lieux(self):
        return dates_lieux.infos_lues(self.sortie, self.analyse["photos"])

    def examiner_dates(self):
        infos = self.infos_lieux()
        if infos is None:
            return None
        return dates_lieux.examiner(self.dossier.name, self.analyse["photos"], infos,
                                    dates_lieux.lire_corrections(self.sortie), time.time())

    def latitude(self):
        lat = [i["gps"][0] for i in (self.infos_lieux() or {}).values() if i.get("gps")]
        return sorted(lat)[len(lat) // 2] if lat else 45.5

    def corriger(self, ids=(), decalage=None, lieux=None, ignorer=None, couper=None):
        """Enregistre une correction validée. decalage en secondes (0 = revenir à la date de l'appareil) ;
        lieux : {id: [lat, lon] ou None}."""
        with self.verrou:
            c = dates_lieux.lire_corrections(self.sortie)
            for i in ids:
                if decalage is not None:
                    c["decalages"].pop(i, None)
                    if decalage:
                        c["decalages"][i] = int(decalage)
            for i, lieu in (lieux or {}).items():
                c["lieux"].pop(i, None)
                if lieu:
                    c["lieux"][i] = lieu
            if ignorer is not None:
                c["ignorees"] = [i for i in c["ignorees"] if i not in ids] + (list(ids) if ignorer else [])
            if couper:
                c["coupes"] = [i for i in c["coupes"] if i != couper] if couper in c["coupes"] else c["coupes"] + [couper]
            dates_lieux.sauver_corrections(self.sortie, c)
            dates_lieux.appliquer(self.analyse["photos"], c)
            if decalage is not None:
                dates_lieux.reclasser(self.analyse, config_tri.charger()[0]["ecart_moment_min"] * 60)
        if decalage is not None or lieux:
            self.sauver_analyse()
            for i in list(ids) + list(lieux or {}):
                self.oublier_exif(i)

    def oublier_exif(self, pid):
        """La version améliorée par l'IA porte la date dans son en-tête : on la met à jour sans la recalculer."""
        f = self.fichier_ameliore(pid)
        if f.exists():
            tmp = f.with_suffix(".tmp")
            tmp.write_bytes(developpement.changer_exif(f.read_bytes(),
                                                       developpement.exif_pour_export(self.photos[pid], avec_lieu=True)))
            os.replace(tmp, f)

    # --- Outil « Récupérer » ---------------------------------------------------------
    def base_recup(self, pid):
        with self.verrou:
            if pid in self.lin_cache:
                self.lin_cache.move_to_end(pid)
                return self.lin_cache[pid]
        donnees = developpement.charger_lineaire(self.photos[pid], demi_taille=True, taille_max=1800)
        with self.verrou:
            self.lin_cache[pid] = donnees
            while len(self.lin_cache) > 4:
                self.lin_cache.popitem(last=False)
        return donnees

    def rendu_recup(self, pid, reglages, zones, recadrer=True):
        lin, est_raw = self.base_recup(pid)
        img = developpement.developper_reglages(lin, est_raw, reglages, recadrer=recadrer)
        perdu = partiel = None
        if zones:
            img, perdu, partiel = developpement.zones_perdues(lin, img, reglages, recadrer=recadrer)
        tampon = io.BytesIO()
        Image.fromarray(img).save(tampon, "JPEG", quality=90)
        return tampon.getvalue(), perdu, partiel

    def infos_recup(self, pid):
        lin, est_raw = self.base_recup(pid)
        sature = lin >= 0.985
        return {"auto": developpement.reglages_auto(lin), "recuperation": developpement.reglages_recuperation(lin),
                "enregistres": developpement.nettoyer_reglages(self.recup[pid]) if pid in self.recup else None,
                "defaut": developpement.REGLAGES_DEFAUT, "curseurs": developpement.CURSEURS, "est_raw": est_raw,
                "largeur": int(lin.shape[1]), "hauteur": int(lin.shape[0]),
                "copie": self.copies.get(pid),
                "perdu": round(float(sature.all(axis=2).mean() * 100), 1),
                "partiel": round(float((sature.any(axis=2) & ~sature.all(axis=2)).mean() * 100), 1),
                "capteur": self.photos[pid].get("capteur_sature")}

    def sauver_recup(self, pid, reglages):
        if reglages:
            self.recup[pid] = developpement.nettoyer_reglages(reglages)
        else:
            self.recup.pop(pid, None)
        ecrire_json(self.fichier_recup, self.recup)
        self.oublier_ia(pid)
        for f in (self.sortie / "cache" / "retouche").glob(f"{glob.escape(pid)}_r*.jpg"):
            f.unlink(missing_ok=True)

    def enregistrer_copie(self, pid):
        """Copie JPEG pleine résolution avec les réglages de retouche, dans _TRI/retouches."""
        if (self.copies.get(pid) or {}).get("etat") == "en cours":
            return self.copies[pid]
        self.copies[pid] = {"etat": "en cours"}

        def travail():
            try:
                d = self.sortie / "retouches"
                d.mkdir(exist_ok=True)
                chemin = developpement.exporter_copie_retouchee(self.photo(pid), str(d))
                self.copies[pid] = {"etat": "termine", "chemin": chemin}
            except Exception as exc:
                noter_erreur(f"Copie retouchée de {pid}\n{traceback.format_exc()}")
                self.copies[pid] = {"etat": "erreur", "message": str(exc)}
        threading.Thread(target=travail, daemon=True).start()
        return self.copies[pid]

    # --- Envoi d'une sélection vers Google Photos ---------------------------------------
    def preparer_envoi(self, ids, mode, ouvrir=True):
        self.pleine_taille()
        if self.envoi["etat"] == "en cours":
            raise RuntimeError("Un envoi est déjà en préparation.")
        ids = [i for i in ids if i in self.photos]
        if not ids:
            raise ValueError("Aucune photo sélectionnée.")
        base = self.sortie / "envoi" / datetime.now().strftime("%Y-%m-%d %Hh%M")
        dest, n = base, 2
        while dest.exists():
            dest = base.with_name(f"{base.name} ({n})")
            n += 1
        self.envoi = {"etat": "en cours", "fait": 0, "total": len(ids), "message": "Préparation…", "dossier": str(dest)}
        threading.Thread(target=self._envoyer, args=(ids, mode, dest, ouvrir), daemon=True).start()

    def _envoyer(self, ids, mode, dest, ouvrir):
        en = self.envoi
        try:
            dest.mkdir(parents=True)
            if mode == "retouchees":
                en["message"] = "Développement des photos…"
                with ProcessPoolExecutor(max_workers=2) as pool:
                    futurs = [pool.submit(developpement.exporter_retouchee_simple, self.photo(i), str(dest)) for i in ids]
                    for f in as_completed(futurs):
                        try:
                            f.result()
                        except Exception as exc:
                            print("  ! développement impossible :", exc)
                        en["fait"] += 1
            else:
                for i in ids:
                    p = self.photos[i]
                    fichiers = [p.get("raw"), p.get("jpg")]
                    if mode == "jpeg_appareil":
                        fichiers = [p["jpg"]] if p.get("jpg") else [p.get("raw")]
                    for f in fichiers:
                        if f and os.path.exists(f):
                            developpement.deposer(p, f, str(dest / Path(f).name))
                    en["fait"] += 1
            en.update(etat="termine", message=f"{len(ids)} photos prêtes ({taille_lisible(dest)}).")
            if ouvrir:
                ouvrir_dossier(dest)
                import webbrowser
                webbrowser.open("https://photos.google.com/")
        except Exception as exc:
            traceback.print_exc()
            noter_erreur("Envoi\n" + traceback.format_exc())
            en.update(etat="erreur", message=str(exc))

    def sauver_decisions(self):
        with self.verrou:
            ecrire_json(self.fichier_decisions, self.decisions)

    def compter(self):
        c = {s: 0 for s in STATUTS}
        for v in self.decisions.values():
            c[v] += 1
        return c

    def deplacees(self):
        return lire_json(self.fichier_deplacements, [])

    # --- Rendus haute qualité -------------------------------------------------
    def rendu(self, pid, type_):
        p = self.photo(pid)
        # le nom du fichier en cache dépend de la rotation et de l'analyse : jamais d'image périmée
        chemin = str(self.sortie / "cache" / type_ / f"{pid}_r{p.get('rotation', 0)}_{self.jeton}.jpg")
        if os.path.exists(chemin):
            return chemin
        with self.verrou:
            v = self.verrous_rendu.setdefault((pid, type_), threading.Lock())
        with v:
            if type_ == "original":
                return developpement.apercu_original(p, chemin)
            return developpement.apercu_retouche(p, chemin)

    def prechauffer(self):
        """Prépare à l'avance les images du diaporama (meilleures d'abord)."""
        ordre = sorted(self.photos, key=lambda i: (self.decisions[i] != "meilleure",
                                                   self.photos[i]["suggestion"] == "rejet"))
        for pid in ordre:
            if not self.actif:
                return  # sortie fermée ou en cours de réanalyse
            try:
                self.rendu(pid, "original")
            except Exception:
                pass

    def vider_cache_retouche(self):
        shutil.rmtree(self.sortie / "cache" / "retouche", ignore_errors=True)
        (self.sortie / "cache" / "retouche").mkdir(parents=True, exist_ok=True)

    # --- Export ----------------------------------------------------------------
    def lancer_export(self):
        self.pleine_taille()
        if self.export["etat"] == "en cours":
            return False
        self.export = {"etat": "en cours", "fait": 0, "total": 0, "message": "Préparation…"}
        threading.Thread(target=self._exporter, daemon=True).start()
        return True

    def _exporter(self):
        cfg, _ = config_tri.charger()
        ex = self.export
        try:
            racine = self.sortie / "export"
            if racine.exists():
                shutil.rmtree(racine)  # ne contient que des liens et copies faits par l'outil
            d_meil = racine / "meilleures"
            d_env = racine / "a_envoyer_google_photos"
            d_meil.mkdir(parents=True)
            d_env.mkdir(parents=True)
            formats = {f: racine / f for f in cfg["formats_actifs"]}
            for d in formats.values():
                d.mkdir(parents=True)

            meilleures = [self.photo(pid) for pid in self.photos if self.decisions[pid] == "meilleure"]
            a_envoyer = [self.photo(pid) for pid in self.photos if self.decisions[pid] in ("meilleure", "garder")]
            a_suppr = [self.photo(pid) for pid in self.photos if self.decisions[pid] == "supprimer"]
            mode = cfg["envoi_google_photos"]
            a_developper = list(meilleures)
            if mode == "retouchees":
                a_developper += [p for p in a_envoyer if self.decisions[p["id"]] != "meilleure"]
            ex["total"] = len(a_developper) + len(a_envoyer)

            ex["message"] = "Développement des meilleures…"
            erreurs = []
            with ProcessPoolExecutor(max_workers=2) as pool:
                futurs = {}
                for p in a_developper:
                    if self.decisions[p["id"]] == "meilleure":
                        f = pool.submit(developpement.exporter_meilleure, p, str(d_meil),
                                        {k: str(v) for k, v in formats.items()})
                    else:
                        f = pool.submit(developpement.exporter_retouchee_simple, p, str(d_env))
                    futurs[f] = p["id"]
                for f in as_completed(futurs):
                    try:
                        f.result()
                    except Exception as exc:
                        erreurs.append(f"{futurs[f]} : {exc}")
                        noter_erreur(f"Développement de {futurs[f]} : {exc!r}")
                    ex["fait"] += 1

            ex["message"] = "Préparation du dossier pour Google Photos…"
            # Album venu de Google Photos : les originaux y sont déjà, seules les retouches sont à envoyer
            de_google = google_photos.vient_de_google(self.dossier)
            for p in a_envoyer:
                if mode == "retouchees" or de_google:
                    if self.decisions[p["id"]] == "meilleure":
                        src = d_meil / (p["id"] + "_retouche.jpg")
                        if src.exists():
                            developpement.lier(str(src), str(d_env / (p["id"] + ".jpg")))
                else:
                    fichiers = [p.get("raw"), p.get("jpg")]
                    if mode == "jpeg_appareil" and p.get("jpg"):
                        fichiers = [p["jpg"]]
                    for f in fichiers:
                        if f and os.path.exists(f):
                            developpement.deposer(p, f, str(d_env / Path(f).name))
                ex["fait"] += 1

            # Versions améliorées par l'IA que l'utilisateur a gardées, en plus des originaux
            n_ia = 0
            for p in a_envoyer:
                f = self.fichier_ameliore(p["id"])
                if self.ia.get(p["id"], {}).get("etat") == "gardee" and f.exists():
                    n_ia += 1
                    for d in [d_env] + ([d_meil] if self.decisions[p["id"]] == "meilleure" else []):
                        developpement.lier(str(f), str(d / f.name))

            with open(racine / "a_supprimer.txt", "w", encoding="utf-8") as fh:
                fh.write("Photos marquées « à supprimer » dans Tri Photos\n\n")
                for p in a_suppr:
                    noms = " + ".join(Path(f).name for f in (p.get("raw"), p.get("jpg")) if f)
                    fh.write(f"{noms}\t{'; '.join(p.get('explications_rejet') or p.get('raisons') or [])}\n")
            taille = sum(f.stat().st_size for f in d_env.iterdir()) / 1e9
            msg = (f"{len(meilleures)} meilleures (RAW + JPEG retouché), {len(a_envoyer)} photos prêtes "
                   f"pour Google Photos ({taille:.1f} Go), {len(a_suppr)} à supprimer.")
            if de_google:
                msg = (f"{len(meilleures)} meilleures exportées. À envoyer sur Google Photos : "
                       f"{len(list(d_env.iterdir()))} versions retouchées ou améliorées seulement, "
                       f"les originaux y sont déjà.")
            if n_ia:
                msg += f" Versions améliorées par l'IA jointes : {n_ia}."
            if erreurs:
                msg += f" {len(erreurs)} erreur(s) : " + " ; ".join(erreurs[:3])
            ex.update(etat="termine", message=msg, dossier=str(racine))
            ouvrir_dossier(racine)
        except Exception as exc:
            traceback.print_exc()
            noter_erreur("Export\n" + traceback.format_exc())
            ex.update(etat="erreur", message=str(exc))

    # --- Mise à l'écart des photos à supprimer ------------------------------------
    def mettre_a_lecart(self):
        corbeille = self.sortie / "corbeille_a_verifier"
        corbeille.mkdir(exist_ok=True)
        deja = self.deplacees()
        n = 0
        for pid, statut in self.decisions.items():
            if statut != "supprimer":
                continue
            p = self.photos[pid]
            for cle in ("raw", "jpg"):
                f = p.get(cle)
                if f and os.path.exists(f):
                    dest = corbeille / Path(f).name
                    shutil.move(f, dest)
                    deja.append({"id": pid, "cle": cle, "origine": f, "dest": str(dest)})
                    n += 1
        ecrire_json(self.fichier_deplacements, deja)
        ouvrir_dossier(corbeille)
        return n

    def restaurer(self):
        n, restants = 0, []
        for d in self.deplacees():
            if os.path.exists(d["dest"]) and not os.path.exists(d["origine"]):
                shutil.move(d["dest"], d["origine"])
                n += 1
            elif not os.path.exists(d["origine"]):
                restants.append(d)
        ecrire_json(self.fichier_deplacements, restants)
        return n


# ---------------------------------------------------------------------------
# Carte SD
# ---------------------------------------------------------------------------
def _cle_import(f: Path):
    st = f.stat()
    return f"{f.name.lower()}|{st.st_size}|{int(st.st_mtime)}"


def cartes_sd(deja_importes: set):
    """Cartes (ou appareils) contenant un dossier DCIM, avec le nombre de photos nouvelles."""
    racines = []
    test = os.environ.get("TRI_TEST_SD")
    if test:
        racines.append((test, "Carte de test"))
    if os.name == "nt":
        import ctypes
        masque = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            lettre = chr(65 + i)
            if not masque & (1 << i) or lettre in "AC":
                continue
            racine = f"{lettre}:\\"
            if os.path.isdir(os.path.join(racine, "DCIM")):
                nom = ctypes.create_unicode_buffer(261)
                ctypes.windll.kernel32.GetVolumeInformationW(racine, nom, 261, None, None, None, None, 0)
                racines.append((racine, f"{nom.value or 'Carte'} ({lettre}:)"))
    cartes = []
    for racine, nom in racines:
        dcim = Path(racine) / "DCIM"
        if not dcim.is_dir():
            continue
        fichiers = [f for f in dcim.rglob("*") if f.is_file() and f.suffix.lower() in EXT_PHOTOS]
        nouveaux = [f for f in fichiers if _cle_import(f) not in deja_importes]
        dates = [f.stat().st_mtime for f in nouveaux] or [time.time()]
        cartes.append({
            "racine": racine, "nom": nom, "n_photos": len(fichiers), "n_nouvelles": len(nouveaux),
            "taille_go": round(sum(f.stat().st_size for f in nouveaux) / 1e9, 1),
            # horloge de l'appareil repartie à zéro (an 2000) : la date du jour est plus juste
            "nom_propose": datetime.fromtimestamp(min((d for d in dates if d > 1104534000), default=time.time()))
            .strftime("%Y-%m-%d") + " Sortie",
        })
    return cartes


def choisir_dossier_dialogue(titre="Choisis le dossier de photos à trier"):
    """Fenêtre Windows de choix de dossier (sur le PC, pas dans le navigateur)."""
    resultat = {"chemin": ""}

    def ouvrir():
        try:
            import tkinter as tk
            from tkinter import filedialog
            racine = tk.Tk()
            racine.withdraw()
            racine.attributes("-topmost", True)
            racine.update()
            resultat["chemin"] = filedialog.askdirectory(title=titre, parent=racine) or ""
            racine.destroy()
        except Exception as exc:
            print("  ! fenêtre de choix impossible :", exc)
    t = threading.Thread(target=ouvrir)
    t.start()
    t.join()
    return resultat["chemin"]


# ---------------------------------------------------------------------------
# L'application
# ---------------------------------------------------------------------------
class Appli:
    def __init__(self):
        config_tri.DONNEES.mkdir(parents=True, exist_ok=True)
        self.fichier_biblio = config_tri.DONNEES / "bibliotheque.json"
        self.fichier_imports = config_tri.DONNEES / "imports.json"
        self.sessions = {}
        self.google = google_photos.Compte()
        self.google_attente = None  # sélection ouverte dans la fenêtre de Google
        self.google_derniere = None
        self.verrou_google = threading.Lock()
        self.verrou = threading.Lock()
        self.tache = {"etat": "repos"}
        self.etat_ia = {"verifie": False, "dispo": False, "gpu": False, "nom": ""}
        self.cle = secrets.token_urlsafe(8)
        self.serveur_tel = None
        self.port = 0
        self.install_ia = None  # processus d'installation de l'IA en cours
        threading.Thread(target=self._verifier_ia, daemon=True).start()

    # --- Installation de l'IA depuis l'appli ---------------------------------------
    def lancer_installation_ia(self):
        import subprocess
        import sys
        if self.install_ia is not None and self.install_ia.poll() is None:
            return False
        (config_tri.DONNEES / "installation_ia.etat").write_text("en cours", encoding="utf-8")
        self.install_ia = subprocess.Popen([sys.executable, str(DOSSIER_OUTIL / "outils" / "installer_ia.py")],
                                           cwd=str(DOSSIER_OUTIL))

        def attendre():
            self.install_ia.wait()
            import importlib
            importlib.invalidate_caches()
            self._verifier_ia()
        threading.Thread(target=attendre, daemon=True).start()
        return True

    def reparer_installation(self):
        """Relance l'installateur complet dans une nouvelle fenêtre PowerShell (dernière version)."""
        import subprocess
        import urllib.request
        import mise_a_jour
        if os.name != "nt":
            raise RuntimeError("La réparation automatique ne fonctionne que sous Windows.")
        try:
            req = urllib.request.Request(f"https://api.github.com/repos/{mise_a_jour.DEPOT}/commits/main",
                                         headers={"User-Agent": "tri-photos", "Accept": "application/vnd.github.sha"})
            with urllib.request.urlopen(req, timeout=8) as r:
                ref = r.read().decode().strip()[:40]
        except Exception:
            raise RuntimeError("Pas de connexion à internet : la réparation a besoin d'internet.")
        url = f"https://raw.githubusercontent.com/{mise_a_jour.DEPOT}/{ref}/installer.ps1"
        subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-NoExit", "-Command",
                          f"irm {url} | iex"], creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        return True

    def etat_installation_ia(self):
        f_etat = config_tri.DONNEES / "installation_ia.etat"
        f_log = config_tri.DONNEES / "installation_ia.log"
        if not f_etat.exists():
            return None
        try:
            lignes = [l for l in f_log.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
        except Exception:
            lignes = []
        etat = f_etat.read_text(encoding="utf-8").strip()
        if etat == "en cours" and (self.install_ia is None or self.install_ia.poll() is not None):
            etat = "interrompue"
        return {"etat": etat, "lignes": lignes[-6:], "journal": str(f_log)}

    def _verifier_ia(self):
        try:
            import ia
            if ia.disponible():
                import torch
                gpu = torch.cuda.is_available()
                self.etat_ia = {"verifie": True, "dispo": True, "gpu": gpu,
                                "nom": torch.cuda.get_device_name(0) if gpu else "processeur"}
                return
        except Exception:
            pass
        self.etat_ia = {"verifie": True, "dispo": False, "gpu": False, "nom": ""}

    # --- Bibliothèque des sorties ---------------------------------------------------
    def biblio(self):
        return lire_json(self.fichier_biblio, [])

    def ajouter_biblio(self, dossier: Path):
        a = lire_json(dossier / "_TRI" / "analyse.json", {})
        with self.verrou:
            liste = [s for s in self.biblio() if s["sid"] != sid_de(dossier)]
            premiere = (a.get("photos") or [{}])[0].get("date")
            liste.append({"sid": sid_de(dossier), "dossier": str(dossier), "nom": dossier.name,
                          "date": premiere or time.time(), "ajoute": time.time()})
            ecrire_json(self.fichier_biblio, liste)

    def sorties(self):
        res = []
        for s in sorted(self.biblio(), key=lambda s: -s.get("date", 0)):
            d = Path(s["dossier"])
            info = dict(s, present=(d / "_TRI" / "analyse.json").exists())
            if info["present"]:
                a = lire_json_cache(d / "_TRI" / "analyse.json", {})
                dec = lire_json_cache(d / "_TRI" / "decisions.json", {})
                photos = a.get("photos", [])
                info["n_photos"] = len(photos)
                info["mode_ia"] = a.get("mode_ia")
                c = {k: 0 for k in STATUTS}
                for p in photos:
                    statut = dec.get(p["id"]) or {"meilleure": "meilleure", "rejet": "supprimer"}.get(
                        p.get("suggestion"), "garder")
                    c[statut] = c.get(statut, 0) + 1
                info["compte"] = c
                couv = next((p["id"] for p in photos if dec.get(p["id"]) == "meilleure"), None) or \
                    next((p["id"] for p in photos if p.get("suggestion") == "meilleure"), None)
                info["couverture"] = couv
                info["exporte"] = (d / "_TRI" / "export").exists()
                info["a_jour"] = a.get("version") == analyse.VERSION_ANALYSE
            res.append(info)
        return res

    def retirer(self, sid):
        with self.verrou:
            ecrire_json(self.fichier_biblio, [s for s in self.biblio() if s["sid"] != sid])
        ancienne_session = self.sessions.pop(sid, None)
        if ancienne_session:
            ancienne_session.actif = False

    def session(self, sid, prechauffer=True) -> Session:
        if sid not in self.sessions:
            s = next((x for x in self.biblio() if x["sid"] == sid), None)
            if s is None:
                raise KeyError("sortie inconnue")
            self.sessions[sid] = Session(Path(s["dossier"]))
        s = self.sessions[sid]
        if prechauffer and not s.prechauffee:
            s.prechauffee = True
            threading.Thread(target=s.prechauffer, daemon=True).start()
        return s

    # --- Tâches de fond (import, analyse) ------------------------------------------
    def occupe(self):
        return self.tache.get("etat") == "en cours"

    def _progres(self, etape, fait, total, message=""):
        self.tache.update(etape=etape, fait=fait, total=total, message=message)

    def lancer_analyse(self, dossier: Path, reanalyser=False):
        if self.occupe():
            raise RuntimeError("Une autre tâche est en cours, attends qu'elle se termine.")
        if not dossier.is_dir():
            raise FileNotFoundError(f"Dossier introuvable : {dossier}")
        sid = sid_de(dossier)
        if not reanalyser and (dossier / "_TRI" / "analyse.json").exists() and self._analyse_a_jour(dossier):
            self.ajouter_biblio(dossier)
            return {"sid": sid, "deja": True}
        self.tache = {"etat": "en cours", "type": "analyse", "sid": sid, "nom": dossier.name,
                      "etape": "Préparation", "fait": 0, "total": 0, "message": "", "debut": time.time()}
        threading.Thread(target=self._analyser, args=(dossier, reanalyser), daemon=True).start()
        return {"sid": sid, "deja": False}

    def _analyse_a_jour(self, dossier: Path):
        a = lire_json(dossier / "_TRI" / "analyse.json", {})
        if a.get("version") != analyse.VERSION_ANALYSE:
            return False
        deplacees = {d["id"] for d in lire_json(dossier / "_TRI" / "deplacements.json", [])}
        actuelles = {e["id"] for e in analyse.lister_photos(dossier)}
        return actuelles | deplacees == {p["id"] for p in a.get("photos", [])}

    def _analyser(self, dossier: Path, reanalyser):
        try:
            resultat = self._analyser_dossier(dossier)
            self.tache.update(etat="termine", etape="Terminé",
                              message=f"{resultat['nb_meilleures']} meilleures proposées sur "
                                      f"{len(resultat['photos'])} photos.")
        except Exception as exc:
            traceback.print_exc()
            noter_erreur("Tâche de fond\n" + traceback.format_exc())
            self.tache.update(etat="erreur", message=str(exc))

    def _analyser_dossier(self, dossier: Path):
        sid = sid_de(dossier)
        ancienne_session = self.sessions.pop(sid, None)
        if ancienne_session:
            ancienne_session.actif = False
        sortie = dossier / "_TRI"
        sortie.mkdir(exist_ok=True)
        # On garde les choix faits à la main ; les autres suivront les nouvelles suggestions
        ancienne = lire_json(sortie / "analyse.json", {})
        anciennes_dec = lire_json(sortie / "decisions.json", {})
        defaut = {p["id"]: {"meilleure": "meilleure", "rejet": "supprimer"}.get(p.get("suggestion"), "garder")
                  for p in ancienne.get("photos", [])}
        manuelles = {pid: d for pid, d in anciennes_dec.items() if d in STATUTS and d != defaut.get(pid)}
        rot_manuelles = {p["id"]: p.get("rotation", 0) for p in ancienne.get("photos", [])
                         if p.get("rotation", 0) != p.get("rotation_auto", 0)}
        shutil.rmtree(sortie / "cache", ignore_errors=True)
        resultat = analyse.lancer(dossier, sortie, max(1, (os.cpu_count() or 2) - 1),
                                  progres=self._progres)
        if resultat is None:
            raise RuntimeError("Aucune photo lisible dans ce dossier.")
        ids = {p["id"] for p in resultat["photos"]}
        ecrire_json(sortie / "decisions.json", {k: v for k, v in manuelles.items() if k in ids})
        if rot_manuelles:  # rotations faites à la main : on les réapplique
            for p in resultat["photos"]:
                if p["id"] not in rot_manuelles:
                    continue
                delta = (rot_manuelles[p["id"]] - p.get("rotation", 0)) % 360
                if delta:
                    mini = sortie / "miniatures" / p["miniature"]
                    with Image.open(mini) as im:
                        im.rotate(-delta, expand=True).save(mini, quality=90)
                    if delta in (90, 270):
                        p["largeur"], p["hauteur"] = p["hauteur"], p["largeur"]
                    p["rotation"] = rot_manuelles[p["id"]]
                    p["badges"] = [b for b in p.get("badges", []) if b != "redressée automatiquement"]
            ecrire_json(sortie / "analyse.json", resultat)
        self.ajouter_biblio(dossier)
        return resultat

    # --- Export Google Photos (Takeout) ----------------------------------------------
    def lancer_takeout(self, dossier: Path):
        if self.occupe():
            raise RuntimeError("Une autre tâche est en cours, attends qu'elle se termine.")
        self.tache = {"etat": "en cours", "type": "takeout", "sid": None, "nom": "Export Google Photos",
                      "etape": "Préparation", "fait": 0, "total": 0, "message": "", "debut": time.time()}
        threading.Thread(target=self._takeout, args=(dossier,), daemon=True).start()
        return {"sid": None, "deja": False, "takeout": True}

    def _takeout(self, dossier: Path):
        try:
            r = takeout.importer(dossier, EXT_PHOTOS, self._progres)
            echecs = []
            for k, album in enumerate(r["albums"], 1):
                self.tache["nom"] = f"{album.name} (album {k}/{len(r['albums'])})"
                if (album / "_TRI" / "analyse.json").exists() and self._analyse_a_jour(album):
                    self.ajouter_biblio(album)
                    continue
                try:
                    self._analyser_dossier(album)
                except Exception as exc:  # un album illisible n'arrête pas les autres
                    noter_erreur(f"Album {album.name}\n{traceback.format_exc()}")
                    echecs.append(f"{album.name} ({exc})")
            msg = f"{r['photos']} photos dans {len(r['albums'])} albums, prêts à trier ci-dessous."
            if r["doublons"]:
                msg += f" {r['doublons']} copies exactes ignorées (déjà dans un album)."
            if r["videos"]:
                msg += f" {r['videos']} vidéos laissées dans l'export."
            if r["manquantes"]:
                msg += " Attention, archives absentes : " + ", ".join(r["manquantes"][:5]) + "."
            if echecs:
                msg += " Albums non analysés : " + ", ".join(echecs[:5]) + "."
            self.tache.update(etat="termine", etape="Terminé", nom="Export Google Photos", message=msg)
        except Exception as exc:
            traceback.print_exc()
            noter_erreur("Export Google\n" + traceback.format_exc())
            self.tache.update(etat="erreur", message=str(exc))

    # --- Import par le sélecteur Google Photos -------------------------------------------
    def choisir_google(self, nom):
        nom = google_photos.nom_album(nom)
        with self.verrou_google:
            if self.google_attente:
                google_photos.fermer_selection(self.google, self.google_attente["session"])
                self.google_attente = None
            self.google_attente = dict(google_photos.creer_selection(self.google), nom=nom, vu=time.time())
            return self.google_attente["url"]

    def annuler_google(self):
        with self.verrou_google:
            a, self.google_attente = self.google_attente, None
        if a:
            google_photos.fermer_selection(self.google, a["session"])

    def _suivre_selection(self):
        """Appelé quand la page s'actualise : l'import démarre dès que la sélection est validée."""
        if not self.verrou_google.acquire(blocking=False):
            return ""
        try:
            a = self.google_attente
            if not a or self.occupe() or time.time() - a["vu"] < a["intervalle"]:
                return ""
            a["vu"] = time.time()
            try:
                if google_photos.selection_prete(self.google, a["session"]):
                    self.google_attente = None
                    self.lancer_google(a)
                elif time.time() > a["limite"]:
                    self.google_attente = None
                    return "La sélection est restée ouverte trop longtemps : recommence."
            except (google_photos.Reconnexion, google_photos.SelectionExpiree) as exc:
                self.google_attente = None
                return str(exc)
            except RuntimeError as exc:
                return str(exc)
            return ""
        finally:
            self.verrou_google.release()

    def etat_google(self):
        erreur = self._suivre_selection()
        albums, sorties = [], self.sorties()
        for s in sorties:
            d = Path(s["dossier"])
            if not s["present"] or not google_photos.est_apercu(d):
                continue
            final = google_photos.dossier_final(d)
            etat = lire_json_cache(d / "_TRI" / google_photos.FICHIER_SELECTION, {})
            c = s["compte"]
            albums.append({"sid": s["sid"], "nom": final.name, "couverture": s["couverture"], "n": s["n_photos"],
                           "gardees": c["meilleure"] + c["garder"], "supprimer": c["supprimer"],
                           "vu": (d / "_TRI" / "vu").exists(), "expire": etat.get("expire"),
                           "final": next((x["sid"] for x in sorties if x["present"] and
                                          x["sid"] == sid_de(final)), None)})
        a = self.google_attente
        return dict(self.google.etat(), attente=a and {"nom": a["nom"], "url": a["url"]}, erreur=erreur,
                    tache=self.tache, reessayer=self.google_derniere is not None, albums=albums)

    def _tache_google(self, nom, travail):
        if self.occupe():
            raise RuntimeError("Une autre tâche est en cours, attends qu'elle se termine.")
        self.tache = {"etat": "en cours", "type": "google", "sid": None, "nom": nom,
                      "etape": "Préparation", "fait": 0, "total": 0, "message": "", "debut": time.time()}

        def lancer():
            try:
                dossier, message, erreurs = travail()
                if erreurs:
                    noter_erreur("Google Photos\n" + "\n".join(erreurs))
                    message += (f" {len(erreurs)} photo(s) non téléchargée(s), relance pour réessayer : "
                                + " ; ".join(erreurs[:3]))
                self.google_derniere = travail if erreurs else None
                self.tache.update(etat="termine", etape="Terminé", message=message, sid=sid_de(dossier))
            except Exception as exc:
                self.google_derniere = travail
                noter_erreur("Google Photos\n" + traceback.format_exc())
                self.tache.update(etat="erreur", message=str(exc))
        threading.Thread(target=lancer, daemon=True).start()

    def lancer_google(self, selection):
        dossier = (Path(config_tri.config_locale()["dossier_import"]) / "Google Photos"
                   / (selection["nom"] + google_photos.SUFFIXE_APERCUS))

        def travail():
            r = google_photos.importer_apercus(self.google, selection, dossier, self._progres)
            self._analyser_dossier(dossier)
            msg = f"{r['photos']} photos en version réduite, prêtes pour le premier tri."
            if r["videos"]:
                msg += f" {r['videos']} vidéos ignorées."
            return dossier, msg, r["erreurs"]
        self._tache_google(selection["nom"], travail)

    def telecharger_google(self, sid):
        s = self.session(sid, prechauffer=False)
        if not s.apercu:
            raise ValueError("Cet album n'est pas un premier tri Google Photos.")

        def travail():
            r = google_photos.telecharger_gardees(
                self.google, s.dossier, {p["miniature"]: s.decisions[i] for i, p in s.photos.items()}, self._progres)
            f = r["dossier"] / "_TRI" / "decisions.json"
            ecrire_json(f, {**r["decisions"], **lire_json(f, {})})  # les choix du deuxième tri priment
            dates_lieux.reprendre_corrections(s.sortie, r["dossier"] / "_TRI", r["decisions"])
            self._analyser_dossier(r["dossier"])
            msg = f"{r['photos']} photos en pleine taille, prêtes pour le deuxième tri."
            if r["raw_convertis"]:
                msg += (f" Attention : pour {r['raw_convertis']} RAW, Google a donné un JPEG. "
                        "Garde ces RAW en ligne ou récupère-les depuis ton disque.")
            if r["reduites"]:
                msg += f" Attention : {r['reduites']} photos sont plus petites que l'original annoncé par Google."
            return r["dossier"], msg, r["erreurs"]
        self._tache_google(google_photos.dossier_final(s.dossier).name, travail)

    def reessayer_google(self):
        if not self.google_derniere:
            raise ValueError("Rien à relancer.")
        self._tache_google(self.tache.get("nom", ""), self.google_derniere)

    # --- Amélioration IA des photos d'une sortie ----------------------------------------
    def lancer_ameliorations(self, s: Session, ids=None):
        """ids : photos demandées par l'utilisateur ; sinon les meilleures pas encore examinées."""
        if self.occupe():
            raise RuntimeError("Une autre tâche est en cours, attends qu'elle se termine.")
        s.pleine_taille()
        demande = bool(ids)
        ids = [i for i in ids if i in s.photos] if demande else \
            [i for i, d in s.decisions.items() if d == "meilleure" and i not in s.ia]
        ids = [i for i in ids if any(f and os.path.exists(f) for f in (s.photos[i].get("raw"), s.photos[i].get("jpg")))]
        if not ids:
            raise ValueError("Toutes les meilleures photos ont déjà été examinées par l'IA.")
        self.tache = {"etat": "en cours", "type": "ia", "sid": sid_de(s.dossier), "nom": s.dossier.name,
                      "etape": "Chargement de l'IA", "fait": 0, "total": 0, "message": "", "debut": time.time()}

        def travail():
            try:
                if amelioration.obtenir() is None:
                    raise RuntimeError("L'IA n'est pas prête sur ce PC : installe-la depuis l'accueil, avec internet.")
                b, erreurs = s.ameliorer(ids, demande, self._progres)
                msg = f"Versions améliorées à comparer : {b['proposee']}."
                if b["inutile"]:
                    msg += f" Déjà nettes et propres, laissées telles quelles : {b['inutile']}."
                if erreurs:
                    msg += f" {len(erreurs)} erreur(s) : " + " ; ".join(erreurs[:3])
                self.tache.update(etat="termine", etape="Terminé", message=msg)
            except Exception as exc:
                noter_erreur("Amélioration IA\n" + traceback.format_exc())
                self.tache.update(etat="erreur", message=str(exc))
        threading.Thread(target=travail, daemon=True).start()

    # --- Dates et carte ------------------------------------------------------------------
    def albums_presents(self):
        """Sans les premiers tris Google déjà téléchargés en pleine taille (mêmes photos en double)."""
        res = [s for s in self.sorties() if s["present"]]
        dossiers = {Path(s["dossier"]) for s in res}
        return [s for s in res if not (google_photos.est_apercu(Path(s["dossier"]))
                                       and google_photos.dossier_final(Path(s["dossier"])) in dossiers)]

    def etat_dates(self):
        albums = []
        for a in self.albums_presents():
            s = self.session(a["sid"], prechauffer=False)
            e = s.examiner_dates()
            albums.append({"sid": a["sid"], "nom": a["nom"], "date": a["date"], "n": len(s.photos), "lu": e is not None,
                           "alertes": sum(1 for x in e["series"] if x["alertes"] and not x["ignoree"]) if e else 0,
                           "corrigees": sum(1 for x in e["series"] if x["corrigee"]) if e else 0,
                           "sans_date": len(e["sans_date"]) if e else 0,
                           "lieux_faux": len(e["lieux_faux"]) if e else 0})
        return {"albums": albums, "tache": self.tache}

    def lancer_lecture_lieux(self):
        if self.occupe():
            raise RuntimeError("Une autre tâche est en cours, attends qu'elle se termine.")
        a_lire = [s for s in (self.session(a["sid"], prechauffer=False) for a in self.albums_presents())
                  if s.infos_lieux() is None]
        if not a_lire:
            return False

        def travail():
            for s in a_lire:
                self.tache["nom"] = s.dossier.name
                dates_lieux.lire_album(s.sortie, s.analyse["photos"],
                                       lambda f, t: self._progres("Lecture des dates et des lieux", f, t))
            return f"{len(a_lire)} albums lus."
        self._tache_simple("lieux", "Dates et lieux", None, travail)
        return True

    def lancer_rapprochement(self, s: Session, ids):
        """Cherche les mêmes scènes dans les photos bien datées des autres appareils de l'album."""
        if self.occupe():
            raise RuntimeError("Une autre tâche est en cours, attends qu'elle se termine.")
        serie, reperes = [s.photos[i] for i in ids if i in s.photos], self.reperes(s, ids)
        if not serie or not reperes:
            raise ValueError("Aucune photo bien datée d'un autre appareil dans cet album : utilise une date que tu connais.")

        def travail():
            r = dates_lieux.rapprocher(serie, reperes, s.sortie / "miniatures",
                                       lambda f, t: self._progres("Recherche des mêmes scènes", f, t))
            s.rapprochements[ids[0]] = r or {"rien": True}
            return "Recherche terminée."
        self._tache_simple("rapprochement", s.dossier.name, None, travail)

    @staticmethod
    def reperes(s: Session, ids):
        """Photos des autres appareils dont la date est sans alerte (ou déjà recalée)."""
        e = s.examiner_dates()
        if not e:
            return []
        app = {(s.photos[i].get("marque"), s.photos[i].get("modele")) for i in ids if i in s.photos}
        return [s.photos[i] for x in e["series"] if not x["alertes"] or x["ignoree"] for i in x["photos"]
                if (s.photos[i].get("marque"), s.photos[i].get("modele")) not in app]

    def _tache_simple(self, type_, nom, sid, travail):
        self.tache = {"etat": "en cours", "type": type_, "sid": sid, "nom": nom, "etape": "Préparation",
                      "fait": 0, "total": 0, "message": "", "debut": time.time()}

        def cadre():
            try:
                self.tache.update(etat="termine", etape="Terminé", message=travail())
            except Exception as exc:
                noter_erreur(f"{nom}\n{traceback.format_exc()}")
                self.tache.update(etat="erreur", message=str(exc))
        threading.Thread(target=cadre, daemon=True).start()

    def carte(self):
        """Toutes les photos avec leur lieu : GPS, validé à la main, ou estimé d'après les photos voisines."""
        albums, connus, sans = [], [], []
        for a in self.albums_presents():
            s = self.session(a["sid"], prechauffer=False)
            infos, e = s.infos_lieux(), s.examiner_dates()
            albums.append({"sid": a["sid"], "nom": a["nom"], "date": a["date"], "lu": infos is not None})
            if infos is None:
                continue
            faux = set(e["lieux_faux"])
            douteuses = {i for x in e["series"] if x["alertes"] and not x["ignoree"] for i in x["photos"]} | set(e["sans_date"])
            for p in s.analyse["photos"]:
                if s.decisions.get(p["id"]) == "supprimer" or p.get("capture"):
                    continue
                gps = p.get("lieu") or (None if p["id"] in faux else infos[p["id"]].get("gps"))
                ligne = {"s": a["sid"], "id": p["id"], "t": p["date"]}
                if gps:
                    connus.append(dict(ligne, l=gps, q="valide" if p.get("lieu") else "gps", d=p["id"] in douteuses))
                else:
                    sans.append(dict(ligne, d=p["id"] in douteuses))
        points = sorted(((x["t"], x["l"]) for x in connus if not x.pop("d")), key=lambda x: x[0])
        reste = []
        for x in sans:
            est = None if x.pop("d") else dates_lieux.estimer_lieu(x["t"], points)
            if est:
                connus.append(dict(x, l=est[0], q="estime", r=est[1]))
            else:
                reste.append(x)
        return {"albums": albums, "photos": connus, "sans": reste, "tache": self.tache}

    # --- Suppressions à faire en ligne ---------------------------------------------------
    def suppressions(self):
        """Photos marquées « à supprimer », avec leur lien direct vers Google Photos quand il est connu."""
        res = []
        for s in self.sorties():
            d = Path(s["dossier"]) / "_TRI"
            if not s["present"] or not (d / "google.json").exists():
                continue
            liens, dec = lire_json_cache(d / "google.json", {}), lire_json_cache(d / "decisions.json", {})
            photos = []
            for p in lire_json_cache(d / "analyse.json", {}).get("photos", []):
                if (dec.get(p["id"]) or ("supprimer" if p["suggestion"] == "rejet" else "")) != "supprimer":
                    continue
                for nom in (Path(f).name for f in (p.get("raw"), p.get("jpg")) if f):
                    l = liens.get(nom, {})
                    photos.append({"id": p["id"], "nom": l.get("noms") or nom, "url": l.get("url", ""),
                                   "recherche": l.get("recherche", ""),
                                   "raison": ", ".join(p.get("rejets") or []) or "ton choix"})
            if photos:
                res.append({"sid": s["sid"], "nom": s["nom"], "vu": (d / "vu").exists(), "photos": photos})
        return res

    # --- Fonds d'écran -----------------------------------------------------------------
    def etat_fonds(self):
        racine = fonds_ecran.dossier_fonds()
        index = fonds_ecran.lire_index(racine)
        return {"tel": fonds_ecran.ecran("tel"), "pc": fonds_ecran.ecran("pc"), "dossier": str(racine),
                "ia": self.etat_ia, "tache": self.tache,
                "albums": [{k: s.get(k) for k in ("sid", "nom", "date", "compte")}
                           for s in self.sorties() if s["present"] and not google_photos.est_apercu(Path(s["dossier"]))],
                "fonds": [dict(e, id=i) for i, e in index.items() if e.get("fichier")],
                "refus": [{k: e[k] for k in ("type", "photo", "album", "refus")}
                          for e in index.values() if e.get("refus")]}

    def lancer_fonds(self, albums: dict, types):
        """albums : {sid: "meilleure" ou "garder" (meilleures + à garder)}."""
        if self.occupe():
            raise RuntimeError("Une autre tâche est en cours, attends qu'elle se termine.")
        types = [t for t in ("tel", "pc") if t in types]
        photos = []
        for sid, niveau in albums.items():
            s = self.session(sid, prechauffer=False)
            s.pleine_taille()
            voulus = ("meilleure", "garder") if niveau == "garder" else ("meilleure",)
            photos += [(sid, s.dossier.name, s.photo(pid)) for pid, d in s.decisions.items()
                       if d in voulus and any(f and os.path.exists(f)
                                              for f in (s.photos[pid].get("raw"), s.photos[pid].get("jpg")))]
        if not photos or not types:
            raise ValueError("Choisis au moins un album qui contient des photos retenues, et un écran.")
        self.tache = {"etat": "en cours", "type": "fonds", "sid": None, "nom": "Fonds d'écran",
                      "etape": "Préparation", "fait": 0, "total": 0, "message": "", "debut": time.time()}

        def travail():
            try:
                b = fonds_ecran.creer(photos, types, self._progres)
                msg = f"{b['tel']} fonds de téléphone et {b['pc']} fonds de PC créés."
                if b["deja"]:
                    msg += f" {b['deja']} étaient déjà faits."
                if not b["ia"]:
                    msg += " Sans IA : amélioration simple seulement."
                if b["erreurs"]:
                    noter_erreur("Fonds d'écran\n" + "\n".join(b["erreurs"]))
                    msg += f" {len(b['erreurs'])} erreur(s) : " + " ; ".join(b["erreurs"][:3])
                self.tache.update(etat="termine", etape="Terminé", message=msg)
            except Exception as exc:
                traceback.print_exc()
                noter_erreur("Fonds d'écran\n" + traceback.format_exc())
                self.tache.update(etat="erreur", message=str(exc))
        threading.Thread(target=travail, daemon=True).start()

    def lancer_import(self, racine: str, nom: str, analyser_ensuite=True):
        if self.occupe():
            raise RuntimeError("Une autre tâche est en cours, attends qu'elle se termine.")
        nom = "".join(c for c in (nom or "").strip() if c not in '<>:"/\\|?*').strip() or \
            datetime.now().strftime("%Y-%m-%d Sortie")
        dest = Path(config_tri.config_locale()["dossier_import"]) / nom
        self.tache = {"etat": "en cours", "type": "import", "sid": sid_de(dest), "nom": nom,
                      "etape": "Copie depuis la carte", "fait": 0, "total": 0, "message": "", "debut": time.time()}
        threading.Thread(target=self._importer, args=(Path(racine), dest, analyser_ensuite), daemon=True).start()
        return {"sid": sid_de(dest), "dossier": str(dest)}

    def _importer(self, racine: Path, dest: Path, analyser_ensuite):
        try:
            deja = set(lire_json(self.fichier_imports, []))
            fichiers = sorted((f for f in (racine / "DCIM").rglob("*")
                               if f.is_file() and f.suffix.lower() in EXT_PHOTOS and _cle_import(f) not in deja),
                              key=lambda f: (f.stat().st_mtime, f.name))
            if not fichiers:
                raise RuntimeError("Aucune nouvelle photo sur la carte : tout a déjà été importé.")
            dest.mkdir(parents=True, exist_ok=True)
            total = sum(f.stat().st_size for f in fichiers)
            copie = 0
            for k, f in enumerate(fichiers, 1):
                cible = dest / f.name
                if cible.exists() and cible.stat().st_size != f.stat().st_size:
                    cible = dest / f"{f.parent.name}_{f.name}"  # même nom dans deux sous-dossiers de la carte
                if not cible.exists():
                    shutil.copy2(f, cible)
                deja.add(_cle_import(f))
                copie += f.stat().st_size
                self.tache.update(fait=k, total=len(fichiers),
                                  message=f"{copie / 1e9:.1f} / {total / 1e9:.1f} Go")
                if k % 20 == 0:
                    ecrire_json(self.fichier_imports, sorted(deja))
            ecrire_json(self.fichier_imports, sorted(deja))
            print(f"  {len(fichiers)} fichiers copiés dans {dest}")
            if analyser_ensuite:
                self.tache.update(type="analyse", etape="Préparation", fait=0, total=0, message="")
                self._analyser(dest, reanalyser=True)
            else:
                self.tache.update(etat="termine", message=f"{len(fichiers)} fichiers copiés.")
        except Exception as exc:
            traceback.print_exc()
            noter_erreur("Tâche de fond\n" + traceback.format_exc())
            self.tache.update(etat="erreur", message=str(exc))

    # --- Accès depuis le téléphone ---------------------------------------------------
    def activer_telephone(self):
        if self.serveur_tel is None:
            try:
                self.serveur_tel = ThreadingHTTPServer(("0.0.0.0", PORT_TELEPHONE), creer_gestionnaire(self))
            except OSError:
                self.serveur_tel = ThreadingHTTPServer(("0.0.0.0", 0), creer_gestionnaire(self))
            threading.Thread(target=self.serveur_tel.serve_forever, daemon=True).start()
        port = self.serveur_tel.server_address[1]
        return [f"http://{ip}:{port}/?cle={self.cle}" for ip in adresses_locales()]

    def recharger_reglages(self):
        analyse.recharger_reglages()
        developpement.recharger_reglages()
        for s in self.sessions.values():
            s.vider_cache_retouche()


def adresses_locales():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # aucun paquet envoyé, sert à trouver l'adresse
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        ips.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except Exception:
        pass
    return sorted(i for i in ips if not i.startswith("127."))


# ---------------------------------------------------------------------------
# Requêtes HTTP
# ---------------------------------------------------------------------------
def creer_gestionnaire(appli: Appli):
    class Gestionnaire(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        # --- utilitaires ---
        def _envoyer(self, code, data: bytes, type_, cache=False, entetes=None):
            self.send_response(code)
            self.send_header("Content-Type", type_)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
            for k, v in (entetes or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _json(self, obj, code=200):
            self._envoyer(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                          "application/json; charset=utf-8")

        def _page(self, nom, entetes=None):
            self._envoyer(200, (DOSSIER_OUTIL / nom).read_bytes(), "text/html; charset=utf-8", entetes=entetes)

        def _image(self, chemin):
            with open(chemin, "rb") as fh:
                self._envoyer(200, fh.read(), "image/jpeg", cache=True)

        def _corps(self):
            n = int(self.headers.get("Content-Length", 0) or 0)
            return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}

        def _autorise(self, url):
            """Depuis le PC : toujours. Depuis le téléphone : seulement avec la clé."""
            if self.client_address[0] in ("127.0.0.1", "::1") and self.server.server_address[0] != "0.0.0.0":
                return True, None
            cle = parse_qs(url.query).get("cle", [None])[0]
            if cle == appli.cle:
                return True, {"Set-Cookie": f"cle={appli.cle}; Path=/; SameSite=Strict; Max-Age=604800"}
            c = SimpleCookie(self.headers.get("Cookie", ""))
            return ("cle" in c and c["cle"].value == appli.cle), None

        def _erreur(self, exc, code=500):
            if not isinstance(exc, (KeyError, FileNotFoundError, RuntimeError, ValueError)):
                traceback.print_exc()
                noter_erreur(f"{self.command} {self.path}\n{traceback.format_exc()}")
            try:
                self._json({"erreur": str(exc).strip("'")}, code)
            except Exception:
                pass

        # --- GET ---
        def do_GET(self):
            url = urlparse(self.path)
            chemin = unquote(url.path)
            ok, cookie = self._autorise(url)
            if not ok:
                return self._envoyer(403, "Accès refusé : ouvre le lien affiché sur le PC.".encode("utf-8"),
                                     "text/plain; charset=utf-8")
            try:
                if chemin == "/":
                    return self._page("accueil.html", cookie)
                if chemin == "/reglages":
                    return self._page("reglages.html")
                if chemin == "/diagnostic":
                    return self._page("diagnostic.html")
                if chemin == "/fonds":
                    return self._page("fonds.html", cookie)
                if chemin == "/suppressions":
                    return self._page("suppressions.html", cookie)
                if chemin in ("/dates", "/carte"):
                    return self._page(chemin[1:] + ".html", cookie)
                if chemin in STATIQUES:
                    return self._envoyer(200, (DOSSIER_OUTIL / chemin[1:]).read_bytes(), STATIQUES[chemin], cache=True)
                if chemin == "/api/dates":
                    return self._json(appli.etat_dates())
                if chemin == "/api/carte":
                    return self._json(appli.carte())
                if chemin == "/google":
                    return self._page("google.html", cookie)
                if chemin == "/google/retour":  # retour de la page de connexion de Google
                    q = {k: v[0] for k, v in parse_qs(url.query).items()}
                    suite = "/google"
                    try:
                        appli.google.terminer_connexion(q.get("state"), q.get("code"), q.get("error", ""))
                    except (ValueError, RuntimeError) as exc:
                        suite += "?" + urlencode({"erreur": str(exc)})
                    return self._envoyer(302, b"", "text/plain", entetes={"Location": suite})
                if chemin == "/api/google":
                    return self._json(appli.etat_google())
                if chemin == "/api/fonds":
                    return self._json(appli.etat_fonds())
                if chemin == "/api/suppressions":
                    return self._json(appli.suppressions())
                if chemin.startswith("/fonds/image/"):
                    return self._image(fonds_ecran.chemin(chemin.rsplit("/", 1)[1]))
                if chemin == "/api/diagnostic":
                    return self._json(diagnostic())
                if chemin == "/api/ping":
                    return self._json({"ok": True, "appli": "tri-photos"})
                if chemin == "/api/accueil":
                    deja = set(lire_json(appli.fichier_imports, []))
                    return self._json({
                        "version": version(), "ia": appli.etat_ia, "tache": appli.tache,
                        "sorties": appli.sorties(), "cartes": cartes_sd(deja),
                        "dossier_import": config_tri.config_locale()["dossier_import"],
                        "telephone": appli.serveur_tel is not None,
                        "installation_ia": appli.etat_installation_ia(),
                        "python": platform.python_version(),
                        "python_ok": (3, 10) <= sys.version_info[:2] <= (3, 13),
                        "sur_telephone": self.client_address[0] not in ("127.0.0.1", "::1")})
                if chemin == "/api/tache":
                    return self._json(appli.tache)
                if chemin == "/api/reglages":
                    valeurs, infos = config_tri.charger()
                    return self._json({"valeurs": valeurs, "defauts": config_tri.valeurs_par_defaut(),
                                       "schema": config_tri.SCHEMA, "formats": config_tri.FORMATS,
                                       "choix": config_tri.CHOIX, "infos": infos,
                                       "locale": config_tri.config_locale()})
                if chemin.startswith("/s/"):
                    return self._get_sortie(chemin, cookie)
                self._envoyer(404, b"introuvable", "text/plain")
            except (BrokenPipeError, ConnectionResetError):
                pass
            except KeyError as exc:
                self._erreur(exc, 404)
            except Exception as exc:
                self._erreur(exc)

        def _get_sortie(self, chemin, cookie):
            morceaux = chemin.split("/", 3)  # ['', 's', sid, reste]
            sid = morceaux[2]
            reste = morceaux[3] if len(morceaux) > 3 else ""
            if reste == "":
                if not chemin.endswith("/"):
                    return self._envoyer(301, b"", "text/plain", entetes={"Location": f"/s/{sid}/"})
                (appli.session(sid).sortie / "vu").touch()  # album ouvert : ses suppressions ont pu être vérifiées
                return self._page("interface.html", cookie)
            s = appli.session(sid)
            if reste == "donnees":
                cfg, infos = config_tri.charger()
                return self._json({"analyse": s.analyse, "decisions": s.decisions, "export": s.export,
                                   "recup": s.recup, "ia": s.ia, "tache": appli.tache,
                                   "reglages_infos": infos, "envoi": cfg["envoi_google_photos"],
                                   "google": "premier_tri" if s.apercu else
                                   "album" if google_photos.vient_de_google(s.dossier) else None,
                                   "deplacees": len(s.deplacees())})
            if reste == "dates":
                e = s.examiner_dates()
                if e is None:
                    raise RuntimeError("Les dates de cet album n'ont pas encore été lues.")
                for x in e["series"]:
                    x["rapprochement"] = s.rapprochements.get(x["photos"][0])
                    x["reperes"] = len(appli.reperes(s, x["photos"])) if x["alertes"] else 0
                return self._json(dict(e, nom=s.dossier.name, dates={
                    i: [p["date"], dates_lieux.date_appareil(p)] for i, p in s.photos.items()}))
            if reste == "export":
                return self._json(s.export)
            if reste == "envoi":
                return self._json(s.envoi)
            if reste.startswith("copie/"):
                return self._json(s.copies.get(reste.split("/", 1)[1]) or {"etat": "aucune"})
            if reste.startswith("recup_infos/"):
                pid = reste.split("/", 1)[1]
                if pid not in s.photos:
                    raise KeyError("photo inconnue")
                return self._json(s.infos_recup(pid))
            if reste.startswith("recup/"):
                pid = reste.split("/", 1)[1].rsplit(".", 1)[0]
                if pid not in s.photos:
                    raise KeyError("photo inconnue")
                q = parse_qs(urlparse(self.path).query)
                try:
                    reglages = json.loads(q.get("r", ["{}"])[0])
                except ValueError:
                    reglages = {}
                if not isinstance(reglages, dict):
                    reglages = {}
                for k in developpement.CURSEURS:  # ancien format : un paramètre par réglage
                    if k in q:
                        reglages[k] = q[k][0]
                data, perdu, partiel = s.rendu_recup(pid, reglages, q.get("zones", ["0"])[0] == "1",
                                                     recadrer=q.get("recadrer", ["1"])[0] == "1")
                entetes = {}
                if perdu is not None:
                    entetes = {"X-Perdu": f"{perdu:.2f}", "X-Partiel": f"{partiel:.2f}"}
                return self._envoyer(200, data, "image/jpeg", entetes=entetes)
            type_, _, nom = reste.partition("/")
            pid = nom.rsplit(".", 1)[0]
            if type_ in ("amelioree", "avant") and pid in s.photos:
                f = s.fichier_ameliore(pid) if type_ == "amelioree" else s.fichier_avant(pid)
                return self._image(f if f.exists() else s.rendu(pid, "original"))
            if type_ in ("mini", "original", "retouche") and pid in s.photos:
                if type_ == "mini":
                    return self._image(s.sortie / "miniatures" / s.photos[pid]["miniature"])
                return self._image(s.rendu(pid, type_))
            self._envoyer(404, b"introuvable", "text/plain")

        # --- POST ---
        def do_POST(self):
            url = urlparse(self.path)
            chemin = url.path
            ok, _ = self._autorise(url)
            if not ok:
                return self._json({"erreur": "accès refusé"}, 403)
            local = self.client_address[0] in ("127.0.0.1", "::1")
            try:
                corps = self._corps()
                if chemin.startswith("/s/"):
                    return self._post_sortie(chemin, corps, local)
                if chemin == "/api/ouvrir":
                    dossier = corps.get("chemin", "").strip().strip('"')
                    if not dossier:
                        if not local:
                            raise ValueError("Le choix de dossier se fait sur le PC.")
                        dossier = choisir_dossier_dialogue()
                        if not dossier:
                            return self._json({"annule": True})
                    dossier = Path(dossier).expanduser().resolve()
                    if dossier.is_dir() and takeout.est_export(dossier):
                        return self._json(appli.lancer_takeout(dossier))
                    if corps.get("takeout"):
                        raise ValueError("Pas d'export Google dans ce dossier : il doit contenir les fichiers takeout-….zip.")
                    return self._json(appli.lancer_analyse(dossier,
                                                           bool(corps.get("reanalyser"))))
                if chemin == "/api/dates/lire":
                    return self._json({"ok": appli.lancer_lecture_lieux()})
                if chemin == "/api/lieux":  # {sid: {id: [lat, lon] ou null}}
                    lots = {}
                    for sid, lieux in (corps.get("lieux") or {}).items():
                        s = appli.session(sid, prechauffer=False)
                        lots[sid] = {i: l and dates_lieux.coordonnees_valides(*l) for i, l in lieux.items() if i in s.photos}
                        if any(l and not lots[sid][i] for i, l in lieux.items() if i in s.photos):
                            raise ValueError("Position invalide.")
                    for sid, lieux in lots.items():
                        appli.session(sid, prechauffer=False).corriger(lieux=lieux)
                    return self._json({"ok": True})
                if chemin.startswith("/api/google/"):
                    action = chemin.rsplit("/", 1)[1]
                    if action == "telecharger":
                        appli.telecharger_google(corps.get("sid"))
                    elif action == "reessayer":
                        appli.reessayer_google()
                    elif not local:
                        raise ValueError("À faire depuis le PC.")
                    elif action == "client":
                        appli.google.enregistrer_client(corps.get("texte"))
                    elif action == "connecter":
                        return self._json({"url": appli.google.url_connexion(self.server.server_address[1])})
                    elif action == "deconnecter":
                        appli.google.oublier()
                    elif action == "choisir":
                        return self._json({"url": appli.choisir_google(corps.get("nom", ""))})
                    elif action == "annuler":
                        appli.annuler_google()
                    else:
                        raise ValueError("inconnu")
                    return self._json({"ok": True})
                if chemin == "/api/fonds":
                    appli.lancer_fonds(corps.get("albums") or {}, corps.get("types") or [])
                    return self._json({"ok": True})
                if chemin == "/api/fonds/ecran":
                    cle = corps.get("cle")
                    if cle not in ("tel", "pc"):
                        raise ValueError("écran inconnu")
                    valeur = corps.get("valeur") or (ecran_du_pc() if cle == "pc" else None)
                    if not valeur:
                        raise ValueError("Écran non reconnu : tape ses dimensions, par exemple 2560x1440.")
                    config_tri.sauver_config_locale(**{f"ecran_{cle}": fonds_ecran.verifier_ecran(valeur)})
                    return self._json({"ecran": fonds_ecran.ecran(cle)})
                if chemin == "/api/fonds/ecarter":
                    if appli.occupe():
                        raise RuntimeError("Attends la fin de la création des fonds d'écran.")
                    fonds_ecran.ecarter(corps["id"], bool(corps.get("oui", True)))
                    return self._json({"ok": True})
                if chemin == "/api/fonds/dossier":
                    d = fonds_ecran.dossier_fonds()
                    d.mkdir(parents=True, exist_ok=True)
                    ouvrir_dossier(d)
                    return self._json({"ok": True})
                if chemin == "/api/reanalyser":
                    s = next(x for x in appli.biblio() if x["sid"] == corps.get("sid"))
                    return self._json(appli.lancer_analyse(Path(s["dossier"]), reanalyser=True))
                if chemin == "/api/importer":
                    return self._json(appli.lancer_import(corps["racine"], corps.get("nom", "")))
                if chemin == "/api/retirer":
                    appli.retirer(corps.get("sid"))
                    return self._json({"ok": True})
                if chemin == "/api/ouvrir_dossier_sortie":
                    s = next(x for x in appli.biblio() if x["sid"] == corps.get("sid"))
                    ouvrir_dossier(Path(s["dossier"]))
                    return self._json({"ok": True})
                if chemin == "/api/installer_ia":
                    if not local:
                        raise ValueError("L'installation se lance depuis le PC.")
                    return self._json({"ok": appli.lancer_installation_ia()})
                if chemin == "/api/reparer":
                    if not local:
                        raise ValueError("La réparation se lance depuis le PC.")
                    return self._json({"ok": appli.reparer_installation()})
                if chemin == "/api/ouvrir_journal_ia":
                    ouvrir_dossier(config_tri.DONNEES / "installation_ia.log")
                    return self._json({"ok": True})
                if chemin == "/api/telephone":
                    return self._json({"urls": appli.activer_telephone()})
                if chemin == "/api/reglages":
                    if not isinstance(corps, dict):
                        raise ValueError("format inattendu")
                    config_tri.sauvegarder(corps)
                    appli.recharger_reglages()
                    return self._json({"ok": True})
                if chemin == "/api/config_locale":
                    if not local:
                        raise ValueError("À modifier depuis le PC.")
                    champs = {k: corps.get(k) for k in ("dossier_partage", "dossier_import") if k in corps}
                    if champs.get("dossier_partage") and not Path(champs["dossier_partage"]).is_dir():
                        raise ValueError("Dossier de partage introuvable.")
                    actuels, _ = config_tri.charger()
                    config_tri.sauver_config_locale(**champs)
                    if not config_tri.fichier_reglages().exists():
                        config_tri.sauvegarder(actuels)  # le nouveau dossier partagé reprend les réglages actuels
                    appli.recharger_reglages()
                    return self._json({"ok": True, "locale": config_tri.config_locale()})
                if chemin == "/api/choisir_dossier":
                    if not local:
                        raise ValueError("Le choix de dossier se fait sur le PC.")
                    return self._json({"chemin": choisir_dossier_dialogue(corps.get("titre") or "Choisis un dossier")})
                if chemin == "/api/quitter":
                    if not local:
                        raise ValueError("L'appli se ferme depuis le PC.")
                    self._json({"ok": True})
                    threading.Thread(target=arreter, daemon=True).start()
                    return
                self._json({"erreur": "inconnu"}, 404)
            except StopIteration:
                self._erreur(KeyError("sortie inconnue"), 404)
            except (KeyError, FileNotFoundError, RuntimeError, ValueError) as exc:
                self._erreur(exc, 400)
            except Exception as exc:
                self._erreur(exc)

        def _post_sortie(self, chemin, corps, local):
            _, _, sid, action = chemin.split("/", 3)
            s = appli.session(sid)
            if action == "decision":
                ids = corps.get("ids") or [corps.get("id")]
                statut = corps.get("statut")
                if statut not in STATUTS or not all(i in s.photos for i in ids):
                    return self._json({"erreur": "décision invalide"}, 400)
                for i in ids:
                    s.decisions[i] = statut
                s.sauver_decisions()
                return self._json({"ok": True})
            if action in ("dates", "dates_verifier", "dates_ignorer", "dates_couper", "dates_rapprocher"):
                ids = [i for i in corps.get("ids") or [] if i in s.photos]
                if not ids:
                    return self._json({"erreur": "aucune photo"}, 400)
                if action in ("dates", "dates_verifier"):
                    dec = round(float(corps["decalage"]))
                    v = dates_lieux.verifier_decalage([s.photos[i] for i in ids], dec, time.time(), s.latitude())
                    if action == "dates_verifier":
                        return self._json(v)
                    if appli.occupe() or "en cours" in (s.export["etat"], s.envoi["etat"]):
                        raise RuntimeError("Une autre tâche est en cours, attends qu'elle se termine.")
                    s.corriger(ids, decalage=dec)
                    appli.ajouter_biblio(s.dossier)
                elif action == "dates_ignorer":
                    s.corriger(ids, ignorer=bool(corps.get("oui", True)))
                elif action == "dates_couper":
                    s.corriger(couper=ids[0])
                else:
                    appli.lancer_rapprochement(s, ids)
                return self._json({"ok": True})
            if action == "ameliorer":
                appli.lancer_ameliorations(s, corps.get("ids"))
                return self._json({"ok": True})
            if action == "choisir_ia":
                if corps.get("id") not in s.ia:
                    return self._json({"erreur": "pas de version améliorée"}, 400)
                s.choisir_ia(corps["id"], bool(corps.get("garder")))
                return self._json({"ia": s.ia[corps["id"]]})
            if action == "exporter":
                return self._json({"ok": s.lancer_export()})
            if action == "pivoter":
                pid = corps.get("id")
                if pid not in s.photos:
                    return self._json({"erreur": "photo inconnue"}, 400)
                return self._json({"rotation": s.pivoter(pid, int(corps.get("sens", 90))),
                                   "largeur": s.photos[pid]["largeur"], "hauteur": s.photos[pid]["hauteur"],
                                   "badges": s.photos[pid].get("badges", [])})
            if action == "recup":
                pid = corps.get("id")
                if pid not in s.photos:
                    return self._json({"erreur": "photo inconnue"}, 400)
                s.sauver_recup(pid, corps.get("reglages"))
                return self._json({"ok": True, "recup": s.recup})
            if action == "copie":
                pid = corps.get("id")
                if pid not in s.photos:
                    return self._json({"erreur": "photo inconnue"}, 400)
                if corps.get("reglages"):
                    s.sauver_recup(pid, corps["reglages"])
                return self._json(s.enregistrer_copie(pid))
            if action == "ouvrir_retouches":
                d = s.sortie / "retouches"
                d.mkdir(exist_ok=True)
                ouvrir_dossier(d)
                return self._json({"ok": True})
            if action == "preparer_envoi":
                mode = corps.get("mode", "originaux")
                if mode not in ("originaux", "jpeg_appareil", "retouchees"):
                    raise ValueError("mode inconnu")
                s.preparer_envoi(corps.get("ids") or [], mode, ouvrir=local)
                return self._json(s.envoi)
            if action == "mettre_a_lecart":
                return self._json({"deplacees": s.mettre_a_lecart()})
            if action == "restaurer":
                return self._json({"restaurees": s.restaurer()})
            if action == "ouvrir_dossier":
                ouvrir_dossier(s.sortie / "export" if corps.get("quoi") == "export" else s.dossier)
                return self._json({"ok": True})
            self._json({"erreur": "inconnu"}, 404)

    return Gestionnaire


_SERVEURS = []


def arreter():
    time.sleep(0.3)
    for s in _SERVEURS:
        try:
            s.shutdown()
        except Exception:
            pass


def demarrer(port=8765, ouvrir_page=None):
    """Démarre l'appli. ouvrir_page : chemin à ouvrir dans le navigateur (ou None)."""
    import webbrowser
    appli = Appli()
    try:
        serveur = ThreadingHTTPServer(("127.0.0.1", port), creer_gestionnaire(appli))
    except OSError:
        serveur = ThreadingHTTPServer(("127.0.0.1", 0), creer_gestionnaire(appli))
    appli.port = serveur.server_address[1]
    _SERVEURS.append(serveur)
    url = f"http://127.0.0.1:{appli.port}/"
    print(f"Tri Photos {version()} est lancé : {url}")
    print("Garde cette fenêtre ouverte (tu peux la réduire). Pour arrêter : bouton « Quitter » dans l'appli.")
    if ouvrir_page is not None:
        webbrowser.open(url + ouvrir_page.lstrip("/"))
    try:
        serveur.serve_forever()
    except KeyboardInterrupt:
        pass
    if appli.serveur_tel:
        appli.serveur_tel.shutdown()
    serveur.server_close()
    return appli
