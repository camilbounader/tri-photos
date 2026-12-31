# -*- coding: utf-8 -*-
"""
Import depuis Google Photos avec le sélecteur officiel de Google (Picker API).

1. L'utilisateur choisit ses photos dans la fenêtre de Google : l'appli ne voit que celles-là.
2. Premier tri sur des versions réduites, dans « <album> - premier tri ».
3. Seules les photos gardées sont téléchargées en pleine taille, dans « <album> ».

Limites de Google : 2000 photos par sélection, liens valables 60 minutes (redemandés ici tout seuls)
tant que la sélection n'a pas expiré, et position GPS retirée des fichiers.
Rien ne peut être modifié ni supprimé dans Google Photos avec cet accès.
"""

import base64
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import struct
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlencode, urlparse

from PIL import Image

import analyse
import config_tri
import takeout

PORTEE = "https://www.googleapis.com/auth/photospicker.mediaitems.readonly"
_TEST = os.environ.get("TRI_TEST_GOOGLE", "")  # faux serveur Google pour les tests
URL_API = _TEST or "https://photospicker.googleapis.com"
URL_CONNEXION = "https://accounts.google.com/o/oauth2/v2/auth"
URL_JETON = (_TEST or "https://oauth2.googleapis.com") + "/token"
URL_REVOQUER = (_TEST or "https://oauth2.googleapis.com") + "/revoke"
COTE_APERCU = 2048
VALIDITE_LIENS_S = 50 * 60  # Google : 60 minutes
SUFFIXE_APERCUS = " - premier tri"
FICHIER_SELECTION = "google_selection.json"  # dans _TRI du premier tri
FICHIER_ORIGINE = "google_origine.json"  # dans _TRI de l'album téléchargé
TELECHARGEMENTS = 4


class Reconnexion(RuntimeError):
    """L'accès a expiré ou a été retiré."""


class SelectionExpiree(RuntimeError):
    pass


class HorsLigne(RuntimeError):
    pass


def _lire(chemin, defaut):
    try:
        return json.loads(Path(chemin).read_text(encoding="utf-8"))
    except Exception:
        return defaut


def _ecrire(chemin, donnees):
    chemin = Path(chemin)
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_name(chemin.name + ".tmp")
    tmp.write_text(json.dumps(donnees, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, chemin)


# ---------------------------------------------------------------------------
# Compte Google
# ---------------------------------------------------------------------------
class Compte:
    def __init__(self):
        self.f_client = config_tri.DONNEES / "google_client.json"
        self.f_jeton = config_tri.DONNEES / "google_jeton.json"
        self.verrou = threading.Lock()
        self.acces, self.fin = "", 0
        self.demande = None  # connexion en cours : état, vérificateur, adresse de retour

    def etat(self):
        return {"client": self.f_client.exists(), "connecte": bool(_lire(self.f_jeton, {}).get("refresh_token"))}

    def enregistrer_client(self, texte):
        try:
            d = json.loads(texte)
        except (TypeError, ValueError):
            d = None
        if isinstance(d, dict) and "web" in d:
            raise ValueError("Ce fichier est celui d'une « Application Web ». Crée un client de type "
                             "« Application de bureau », puis choisis son fichier.")
        c = d.get("installed") if isinstance(d, dict) else None
        if not isinstance(c, dict) or not c.get("client_id"):
            raise ValueError("Ce n'est pas le bon fichier : choisis le fichier client_secret_….json téléchargé chez Google.")
        self.oublier()
        _ecrire(self.f_client, {k: str(c.get(k) or "") for k in ("client_id", "client_secret")})

    def url_connexion(self, port):
        c = _lire(self.f_client, None)
        if not c:
            raise ValueError("Ajoute d'abord le fichier de ton accès Google.")
        verif = secrets.token_urlsafe(64)
        self.demande = {"etat": secrets.token_urlsafe(24), "verif": verif,
                        "retour": f"http://127.0.0.1:{port}/google/retour"}
        defi = base64.urlsafe_b64encode(hashlib.sha256(verif.encode()).digest()).rstrip(b"=").decode()
        return URL_CONNEXION + "?" + urlencode({
            "client_id": c["client_id"], "redirect_uri": self.demande["retour"], "response_type": "code",
            "scope": PORTEE, "state": self.demande["etat"], "code_challenge": defi,
            "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent"})

    def terminer_connexion(self, etat, code, erreur=""):
        d = self.demande
        if not d or not secrets.compare_digest(str(etat or "").encode(), d["etat"].encode()):
            raise ValueError("Cette page de connexion n'est plus valable : relance la connexion depuis Tri Photos.")
        self.demande = None
        if erreur or not code:
            raise ValueError("Connexion annulée." if erreur == "access_denied" else f"Google a refusé la connexion ({erreur}).")
        with self.verrou:
            r = self._jeton({"grant_type": "authorization_code", "code": code, "code_verifier": d["verif"],
                             "redirect_uri": d["retour"]})
            if PORTEE not in str(r.get("scope") or PORTEE).split():
                raise ValueError("L'accès à Google Photos n'a pas été coché. Relance la connexion et accepte-le.")
            if not r.get("refresh_token"):
                raise ValueError("Google n'a pas donné d'accès durable. Relance la connexion.")
            _ecrire(self.f_jeton, {"refresh_token": r["refresh_token"]})

    def _jeton(self, champs):
        c = _lire(self.f_client, {})
        champs = dict(champs, client_id=c.get("client_id", ""))
        if c.get("client_secret"):
            champs["client_secret"] = c["client_secret"]
        try:
            with urllib.request.urlopen(urllib.request.Request(URL_JETON, data=urlencode(champs).encode()), timeout=30) as r:
                d = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                code = json.loads(exc.read().decode("utf-8")).get("error", "")
            except Exception:
                code = ""
            if code == "invalid_grant":
                self.f_jeton.unlink(missing_ok=True)
                raise Reconnexion("L'accès à Google Photos a expiré : reconnecte-toi (un clic), puis relance.")
            raise RuntimeError(f"Google a refusé la connexion ({code or exc.code}).")
        except OSError:
            raise RuntimeError("Google est injoignable : vérifie la connexion à internet.")
        self.acces, self.fin = d["access_token"], time.time() + int(d.get("expires_in", 3600)) - 120
        return d

    def jeton(self, perime=None):
        """Jeton d'accès valable. perime : jeton que Google vient de refuser."""
        with self.verrou:
            if not self.acces or time.time() > self.fin or self.acces == perime:
                r = _lire(self.f_jeton, {}).get("refresh_token")
                if not r:
                    raise Reconnexion("Connecte d'abord ton compte Google.")
                self._jeton({"grant_type": "refresh_token", "refresh_token": r})
            return self.acces

    def oublier(self):
        r = _lire(self.f_jeton, {}).get("refresh_token")
        if r:
            try:
                urllib.request.urlopen(urllib.request.Request(
                    URL_REVOQUER, data=urlencode({"token": r}).encode()), timeout=10).close()
            except OSError:
                pass  # hors connexion : l'accès reste à retirer sur myaccount.google.com
        with self.verrou:
            self.f_jeton.unlink(missing_ok=True)
            self.acces, self.fin = "", 0

    # --- Requêtes ---
    def ouvrir(self, url, methode="GET", corps=None, essais=4):
        """Réponse ouverte. Réessaie si Google est saturé ou si la connexion saute."""
        perime = None
        for n in range(essais):
            jeton = self.jeton(perime)
            req = urllib.request.Request(url, method=methode, headers={"Authorization": f"Bearer {jeton}"},
                                         data=None if corps is None else json.dumps(corps).encode("utf-8"))
            if corps is not None:
                req.add_header("Content-Type", "application/json")
            try:
                return urllib.request.urlopen(req, timeout=60)
            except urllib.error.HTTPError as exc:
                if exc.code == 401 and perime is None:
                    perime = jeton
                    continue
                if (exc.code == 429 or exc.code >= 500) and n < essais - 1:
                    time.sleep(2 ** n)
                    continue
                raise
            except OSError:
                if n == essais - 1:
                    raise HorsLigne("Google est injoignable : vérifie la connexion à internet, puis relance. "
                                    "Ce qui est déjà téléchargé ne sera pas refait.")
                time.sleep(2 ** n)
        raise Reconnexion("Google refuse l'accès : reconnecte ton compte.")

    def api(self, chemin, methode="GET", corps=None):
        try:
            with self.ouvrir(URL_API + chemin, methode, corps) as r:
                return json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            try:
                e = json.loads(exc.read().decode("utf-8"))["error"]
                statut, texte = e.get("status", ""), e.get("message", "")
            except Exception:
                statut, texte = "", ""
            if "sessions/" in chemin or "sessionId=" in chemin:
                if exc.code in (404, 410) or (exc.code == 403 and "disabled" not in texte):
                    raise SelectionExpiree("Google a fermé cette sélection. Refais-la avec le même nom d'album : "
                                           "tes choix sont gardés.")
            if exc.code == 403 and "disabled" in texte:
                raise RuntimeError("L'API « Google Photos Picker API » n'est pas activée dans ton projet Google Cloud.")
            raise RuntimeError(f"Google a répondu par une erreur ({statut or exc.code}) : {texte[:200]}")


# ---------------------------------------------------------------------------
# Sélections
# ---------------------------------------------------------------------------
def _duree(texte, defaut):
    try:
        return float(str(texte).rstrip("s"))
    except ValueError:
        return defaut


def _date(texte):
    """« 2026-07-14T10:00:00.123Z » -> secondes, ou None."""
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", str(texte or ""))
    return datetime.fromisoformat(m.group(1)).replace(tzinfo=timezone.utc).timestamp() if m else None


def creer_selection(compte):
    s = compte.api("/v1/sessions", "POST", {})
    p = s.get("pollingConfig") or {}
    return {"session": s["id"], "url": s["pickerUri"] + "/autoclose", "expire": _date(s.get("expireTime")),
            "intervalle": max(2.0, _duree(p.get("pollInterval"), 5)),
            "limite": time.time() + _duree(p.get("timeoutIn"), 1800)}


def selection_prete(compte, session):
    return bool(compte.api(f"/v1/sessions/{quote(session, safe='')}").get("mediaItemsSet"))


def fermer_selection(compte, session):
    try:
        compte.api(f"/v1/sessions/{quote(session, safe='')}", "DELETE")
    except Exception:
        pass  # elle expirera toute seule


def lister(compte, session):
    elements, page = [], ""
    while True:
        q = {"sessionId": session, "pageSize": 100}
        if page:
            q["pageToken"] = page
        r = compte.api("/v1/mediaItems?" + urlencode(q))
        elements += r.get("mediaItems") or []
        page = r.get("nextPageToken")
        if not page:
            return elements


class Liens:
    """Liens de téléchargement, redemandés à Google avant leur expiration. Un gros album peut venir
    de plusieurs sélections : chaque photo se souvient de la sienne."""

    def __init__(self, compte):
        self.compte, self.verrou, self.sessions = compte, threading.Lock(), {}

    def noter(self, session, elements):
        self.sessions[session] = (time.time(), {e["id"]: (e.get("mediaFile") or {}).get("baseUrl", "")
                                                for e in elements})

    def url(self, e, refuse=None):
        s = e["session"]
        with self.verrou:
            age, urls = self.sessions.get(s, (0, {}))
            if time.time() - age > VALIDITE_LIENS_S or (refuse and urls.get(e["id"]) == refuse):
                self.noter(s, lister(self.compte, s))
            return self.sessions[s][1].get(e["id"])

    def telecharger(self, e, parametres, cible: Path):
        """Télécharge dans cible (remplacée seulement si tout est arrivé)."""
        refuse = None
        for essai in range(3):
            url = self.url(e, refuse)
            if not url:
                raise RuntimeError("absente de la sélection Google")
            if urlparse(url).scheme != "https" and not _TEST:
                raise RuntimeError("Lien de téléchargement inattendu.")
            try:
                with self.compte.ouvrir(url + parametres) as r, open(cible, "wb") as fh:
                    shutil.copyfileobj(r, fh, 1 << 20)
                    attendu = r.headers.get("Content-Length")
                if cible.stat().st_size and (not attendu or cible.stat().st_size == int(attendu)):
                    return
            except urllib.error.HTTPError as exc:
                if exc.code not in (401, 403, 404, 410):
                    raise RuntimeError(f"téléchargement refusé par Google ({exc.code})")
                refuse = url
            except (TimeoutError, ConnectionError, http.client.HTTPException):
                pass  # coupure en route : on recommence ce fichier
        raise RuntimeError("téléchargement incomplet" if not refuse else "téléchargement refusé par Google")


# ---------------------------------------------------------------------------
# Fichiers
# ---------------------------------------------------------------------------
def nom_album(texte):
    n = takeout._nom_windows(texte or "", 80)
    while n.endswith(SUFFIXE_APERCUS.strip()):
        n = n[:-len(SUFFIXE_APERCUS.strip())].strip()
    if not (texte or "").strip() or not n:
        raise ValueError("Donne un nom à cet album.")
    return n


def _ajouter_infos(chemin: Path, e):
    """Ajoute à la version réduite l'appareil et la date donnés par Google, si le fichier n'en a pas.
    Les pixels ne sont pas recompressés."""
    data = chemin.read_bytes()
    if data[:2] != b"\xff\xd8":
        return
    with Image.open(chemin) as im:
        if im.getexif().get(0x010F) or im.getexif().get_ifd(0x8769).get(0x9003):
            return
    ex = Image.Exif()
    if e.get("marque"):
        ex[0x010F], ex[0x0110] = e["marque"], e.get("modele") or ""
    if e.get("date"):
        ex.get_ifd(0x8769)[0x9003] = f"{datetime.fromtimestamp(e['date']):%Y:%m:%d %H:%M:%S}"
    brut = ex.tobytes()
    brut = brut if brut.startswith(b"Exif\0\0") else b"Exif\0\0" + brut
    chemin.write_bytes(data[:2] + b"\xff\xe1" + struct.pack(">H", len(brut) + 2) + brut + data[2:])


def _extension_reelle(chemin: Path, ext):
    """Google peut renvoyer un JPEG à la place d'un RAW ou d'un HEIC : l'extension suit le contenu."""
    with open(chemin, "rb") as fh:
        t = fh.read(16)
    vraie = ".jpg" if t[:3] == b"\xff\xd8\xff" else ".png" if t[:4] == b"\x89PNG" else \
        ".webp" if t[:4] == b"RIFF" and t[8:12] == b"WEBP" else None
    if vraie is None or ext.lower() == vraie or (vraie == ".jpg" and ext.lower() == ".jpeg"):
        return ext
    return vraie


def _dater(chemin, date):
    if date and date > 0:
        try:
            os.utime(chemin, (date, date))
        except OSError:
            pass


def _en_parallele(taches, faire, progres, etape):
    """Exécute faire(tâche) à plusieurs. Renvoie les erreurs isolées ; un accès perdu arrête tout."""
    erreurs = []
    with ThreadPoolExecutor(TELECHARGEMENTS) as pool:
        futurs = {pool.submit(faire, t): t for t in taches}
        try:
            for k, f in enumerate(as_completed(futurs), 1):
                try:
                    f.result()
                except (Reconnexion, SelectionExpiree, HorsLigne):
                    raise
                except OSError as exc:
                    if exc.errno == 28:
                        raise RuntimeError("Le disque est plein : libère de la place, puis relance.")
                    erreurs.append(f"{futurs[f]['nom']} : {exc}")
                except Exception as exc:
                    erreurs.append(f"{futurs[f]['nom']} : {exc}")
                progres(etape, k, len(futurs))
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    return erreurs


def _est_raw(nom):
    return PurePosixPath(nom).suffix.lower() in analyse.EXT_RAW


def _groupes(elements):
    """Un RAW et le JPEG du même nom sont une seule prise de vue (une version réduite pour les deux)."""
    par_nom, groupes = {}, []
    for e in elements:
        cle = PurePosixPath(e["nom"]).stem.lower()
        raw = _est_raw(e["nom"])
        g = next((g for g in par_nom.get(cle, []) if len(g) == 1 and _est_raw(g[0]["nom"]) != raw
                  and abs((g[0]["date"] or 0) - (e["date"] or 0)) < 3), None)
        if g:
            g.append(e)
        else:
            groupes.append([e])
            par_nom.setdefault(cle, []).append(groupes[-1])
    return groupes


def importer_apercus(compte, selection, dossier: Path, progres):
    """Versions réduites de la sélection. Une nouvelle sélection du même album complète la précédente."""
    progres("Lecture de ta sélection", 0, 0)
    session = selection["session"]
    bruts = lister(compte, session)
    liens = Liens(compte)
    liens.noter(session, bruts)
    f_etat = dossier / "_TRI" / FICHIER_SELECTION
    etat = _lire(f_etat, {})
    connus = etat.get("photos") or {}  # nom de la version réduite -> fichiers Google
    deja = {f["id"]: f for p in connus.values() for f in p}
    nouveaux, videos = [], 0
    for b in bruts:
        m = b.get("mediaFile") or {}
        if b.get("type") == "VIDEO" or str(m.get("mimeType", "")).startswith("video/"):
            videos += 1
        elif b["id"] in deja:
            deja[b["id"]]["session"] = session  # sélection refaite : la nouvelle remplace l'ancienne
        else:
            i = m.get("mediaFileMetadata") or {}
            nouveaux.append({"id": b["id"], "session": session, "nom": takeout._nom_fichier(m.get("filename") or "photo.jpg"),
                             "date": _date(b.get("createTime")), "marque": i.get("cameraMake") or "",
                             "modele": i.get("cameraModel") or "", "l": int(i.get("width") or 0),
                             "h": int(i.get("height") or 0)})
    pris = {n.lower() for n in connus}
    for g in _groupes(nouveaux):
        stem, n = PurePosixPath(g[0]["nom"]).stem, 2
        nom = f"{stem}.jpg"
        while nom.lower() in pris:
            nom, n = f"{stem}_{n}.jpg", n + 1
        pris.add(nom.lower())
        connus[nom] = g
    if not connus:
        raise RuntimeError("Aucune photo dans ta sélection" + (" (les vidéos ne sont pas triées)." if videos else "."))
    dossier.mkdir(parents=True, exist_ok=True)
    _ecrire(f_etat, {"expire": selection.get("expire"), "photos": connus})
    _ecrire(dossier / "_TRI" / "google.json", {n: fiche_recherche(g) for n, g in connus.items()})

    def un(t):
        cible = dossier / t["nom"]
        tmp = cible.with_name(cible.name + ".part")
        # la version réduite d'un couple RAW + JPEG vient du JPEG
        e = next((x for x in t["fichiers"] if not _est_raw(x["nom"])), t["fichiers"][0])
        try:
            liens.telecharger(e, f"=w{COTE_APERCU}-h{COTE_APERCU}", tmp)
            if tmp.read_bytes()[:3] != b"\xff\xd8\xff":  # PNG ou WebP : même nom en .jpg
                with Image.open(tmp) as im:
                    im.convert("RGB").save(tmp, "JPEG", quality=92)
            _ajouter_infos(tmp, e)
            _dater(tmp, e["date"])
            os.replace(tmp, cible)
        finally:
            tmp.unlink(missing_ok=True)
    taches = [{"nom": n, "fichiers": g} for n, g in connus.items()
              if not (dossier / n).exists() and not takeout._mise_de_cote(dossier / n)]
    erreurs = _en_parallele(taches, un, progres, "Téléchargement des versions réduites")
    return {"photos": len(connus), "videos": videos, "erreurs": erreurs}


def fiche_recherche(fichiers):
    """Google ne donne pas de lien direct ici : on cherche la photo par son nom."""
    e = fichiers[0]
    return {"date": int(e["date"]) if e.get("date") else None, "url": "",
            "noms": " + ".join(x["nom"] for x in fichiers),
            "recherche": "https://photos.google.com/search/" + quote(f'"{e["nom"]}"', safe="")}


def dossier_final(dossier_apercus: Path):
    return dossier_apercus.with_name(dossier_apercus.name[:-len(SUFFIXE_APERCUS)])


def est_apercu(dossier: Path):
    return (dossier / "_TRI" / FICHIER_SELECTION).exists()


def vient_de_google(dossier: Path):
    return (dossier / "_TRI" / FICHIER_ORIGINE).exists()


def telecharger_gardees(compte, dossier: Path, statuts, progres):
    """Pleine taille des photos gardées au premier tri. statuts : {nom de la version réduite: décision}."""
    etat = _lire(dossier / "_TRI" / FICHIER_SELECTION, {})
    liens = Liens(compte)
    dest = dossier_final(dossier)
    f_origine = dest / "_TRI" / FICHIER_ORIGINE
    origine = _lire(f_origine, {})  # id Google -> {fichier, constat}
    verrou = threading.Lock()
    taches, decisions = [], {}
    for nom, fichiers in etat["photos"].items():
        if statuts.get(nom) not in ("meilleure", "garder"):
            continue
        decisions[Path(nom).stem] = statuts[nom]
        for e in fichiers:
            f = (origine.get(e["id"]) or {}).get("fichier")
            if not (f and ((dest / f).exists() or takeout._mise_de_cote(dest / f))):
                taches.append(dict(e, base=Path(nom).stem, couple=len(fichiers) > 1))
    if not decisions:
        raise RuntimeError("Aucune photo gardée dans ce premier tri.")
    dest.mkdir(parents=True, exist_ok=True)

    def un(e):
        ext = PurePosixPath(e["nom"]).suffix or ".jpg"
        tmp = dest / f"{hashlib.sha1(e['id'].encode()).hexdigest()[:16]}.part"
        try:
            liens.telecharger(e, "=d", tmp)
            vraie = _extension_reelle(tmp, ext)
            constat = ""
            if ext.lower() in analyse.EXT_RAW and vraie != ext:
                constat = "raw"
            elif e["l"] and vraie.lower() not in analyse.EXT_RAW:
                try:
                    with Image.open(tmp) as im:
                        if im.width * im.height < 0.95 * e["l"] * e["h"]:
                            constat = "reduite"
                except Exception:
                    pass
            _dater(tmp, e["date"])
            with verrou:
                # RAW rendu en JPEG à côté du JPEG de l'appareil : les deux sont gardés
                cible = dest / (e["base"] + ("_RAW" if constat == "raw" and e["couple"] else "") + vraie)
                os.replace(tmp, cible)
                origine[e["id"]] = {"fichier": cible.name, "constat": constat}
                _ecrire(f_origine, origine)
        finally:
            tmp.unlink(missing_ok=True)
    try:
        erreurs = _en_parallele(taches, un, progres, "Téléchargement en pleine taille")
    finally:
        par_id = {e["id"]: e for g in etat["photos"].values() for e in g}
        _ecrire(dest / "_TRI" / "google.json",
                {o["fichier"]: fiche_recherche([par_id[i]]) for i, o in origine.items() if i in par_id})
    constats = [origine[e["id"]]["constat"] for e in taches if e["id"] in origine]
    return {"dossier": dest, "decisions": decisions, "photos": len(decisions), "erreurs": erreurs,
            "raw_convertis": constats.count("raw"), "reduites": constats.count("reduite")}
