# -*- coding: utf-8 -*-
"""
Dates, heures et lieux des photos : lecture, repérage des incohérences, corrections.

Cas principal : la batterie de l'appareil est tombée à plat, son horloge est repartie
à zéro (1er janvier 2000…). Les écarts entre les photos restent justes tant que l'horloge
n'est pas remise à zéro une nouvelle fois : un seul repère suffit à recaler toute la série.

Rien n'est jamais écrit dans les originaux. Les corrections validées sont dans
_TRI/corrections.json ; les copies faites à l'export reçoivent la bonne date.
"""

import bisect
import json
import math
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

JOUR = 86400
VERSION_INFOS = 1
FORMAT = "%Y:%m:%d %H:%M:%S"


# ---------------------------------------------------------------------------
# Lecture (dates et GPS d'origine), gardée dans _TRI/lieux.json
# ---------------------------------------------------------------------------
def _nombre(v):
    try:
        return float(v.num) / float(v.den) if hasattr(v, "num") else float(v)
    except (ZeroDivisionError, TypeError, ValueError):
        return float("nan")


def coordonnees_valides(lat, lon):
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)) or abs(lat) > 90 or abs(lon) > 180:
        return None
    if abs(lat) < 1e-6 and abs(lon) < 1e-6:
        return None  # 0,0 : le GPS n'avait pas de position
    return [round(lat, 6), round(lon, 6)]


def _gps(degres_lat, ref_lat, degres_lon, ref_lon):
    try:
        lat, lon = (sum(_nombre(x) / 60 ** k for k, x in enumerate(d)) for d in (degres_lat, degres_lon))
    except TypeError:
        return None
    return coordonnees_valides(-lat if str(ref_lat).strip().upper().startswith("S") else lat,
                               -lon if str(ref_lon).strip().upper().startswith("W") else lon)


def lire_infos(chemin):
    """{exif: vraie date EXIF présente, gps, boitier} d'un fichier, sans décoder l'image."""
    infos = {"exif": False, "gps": None, "boitier": ""}
    if Path(chemin).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"):
        try:
            with Image.open(chemin) as im:
                ex = im.getexif()
                ifd, g = ex.get_ifd(0x8769), ex.get_ifd(0x8825)
                infos["exif"] = _date_lisible(ifd.get(0x9003) or ex.get(0x0132))
                infos["boitier"] = str(ifd.get(0xA431) or "").strip("\0 ")
                if g.get(2) and g.get(4):
                    infos["gps"] = _gps(g[2], g.get(1, "N"), g[4], g.get(3, "E"))
        except Exception:
            pass
        return infos
    try:
        import exifread
        with open(chemin, "rb") as fh:
            t = exifread.process_file(fh, details=False)
        infos["exif"] = _date_lisible(t.get("EXIF DateTimeOriginal") or t.get("Image DateTime"))
        infos["boitier"] = str(t.get("EXIF BodySerialNumber") or "").strip()
        if t.get("GPS GPSLatitude") and t.get("GPS GPSLongitude"):
            infos["gps"] = _gps(t["GPS GPSLatitude"].values, t.get("GPS GPSLatitudeRef", "N"),
                                t["GPS GPSLongitude"].values, t.get("GPS GPSLongitudeRef", "E"))
    except Exception:
        pass
    return infos


def _date_lisible(v):
    try:
        datetime.strptime(str(v).strip("\0 "), FORMAT)
        return True
    except ValueError:
        return False


def _json(chemin, defaut):
    try:
        return json.loads(Path(chemin).read_text(encoding="utf-8"))
    except Exception:
        return defaut


def _ecrire(chemin: Path, donnees):
    tmp = chemin.with_suffix(".tmp")
    tmp.write_text(json.dumps(donnees, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, chemin)


def _cles(photos):
    return {p["id"]: [p.get("poids"), Path(p.get("raw") or p.get("jpg")).name] for p in photos}


def infos_lues(sortie: Path, photos):
    """Infos déjà lues pour toutes les photos, ou None s'il faut (re)lire l'album."""
    d = _json(sortie / "lieux.json", {})
    if d.get("version") != VERSION_INFOS:
        return None
    connues = d.get("photos", {})
    return connues if all((connues.get(i) or {}).get("cle") == c for i, c in _cles(photos).items()) else None


def lire_album(sortie: Path, photos, progres=lambda fait, total: None):
    d = _json(sortie / "lieux.json", {})
    connues = d.get("photos", {}) if d.get("version") == VERSION_INFOS else {}
    google, res = _json(sortie / "google.json", {}), {}
    ecartees = {(m["id"], m["cle"]): m["dest"] for m in _json(sortie / "deplacements.json", [])}
    cles = _cles(photos)
    for k, p in enumerate(photos, 1):
        i = p["id"]
        if (connues.get(i) or {}).get("cle") == cles[i]:
            res[i] = connues[i]
        else:
            infos = {"exif": False, "gps": None, "boitier": ""}
            for cle in ("raw", "jpg"):  # le JPEG peut avoir une position que le RAW n'a pas
                f = p.get(cle)
                if f and not os.path.exists(f):
                    f = ecartees.get((i, cle))
                if f and os.path.exists(f) and not (infos["exif"] and infos["gps"]):
                    x = lire_infos(f)
                    infos = {c: infos[c] or x[c] for c in infos}
            for f in (p.get("raw"), p.get("jpg")):
                fiche = google.get(Path(f).name, {}) if f else {}
                infos["gps"] = infos["gps"] or fiche.get("lieu")
                if fiche.get("date"):
                    infos["google"] = fiche["date"]
            res[i] = dict(infos, cle=cles[i])
        if k % 20 == 0 or k == len(photos):
            progres(k, len(photos))
    _ecrire(sortie / "lieux.json", {"version": VERSION_INFOS, "photos": res})
    return res


# ---------------------------------------------------------------------------
# Corrections validées
# ---------------------------------------------------------------------------
def lire_corrections(sortie: Path):
    c = _json(sortie / "corrections.json", {})
    return {"decalages": dict(c.get("decalages") or {}), "lieux": dict(c.get("lieux") or {}),
            "ignorees": list(c.get("ignorees") or []), "coupes": list(c.get("coupes") or [])}


def sauver_corrections(sortie: Path, c):
    _ecrire(sortie / "corrections.json", c)


def reprendre_corrections(source: Path, dest: Path, ids):
    """Corrections du premier tri reprises dans l'album en pleine taille ; celles faites après y priment."""
    a, b = lire_corrections(source), lire_corrections(dest)
    for cle in ("decalages", "lieux"):
        b[cle] = {**{i: v for i, v in a[cle].items() if i in ids}, **b[cle]}
    for cle in ("ignorees", "coupes"):
        b[cle] = b[cle] + [i for i in a[cle] if i in ids and i not in b[cle]]
    if any(b.values()):
        sauver_corrections(dest, b)


def date_appareil(p):
    return p.get("date_appareil", p["date"])


def appliquer(photos, corrections):
    """Met les dates et lieux validés dans les photos de l'analyse (peut être refait sans risque)."""
    for p in photos:
        base, dec = date_appareil(p), corrections["decalages"].get(p["id"], 0)
        if dec:
            p.update(date_appareil=base, date=base + dec, decalage=dec)
        else:
            p["date"] = base
            p.pop("date_appareil", None)
            p.pop("decalage", None)
        lieu = corrections["lieux"].get(p["id"])
        if lieu:
            p["lieu"] = lieu
        else:
            p.pop("lieu", None)


def reclasser(analyse, ecart_moment_s):
    """Après un changement de dates : photos dans l'ordre, moments recalculés. Les séries de photos
    semblables et les suggestions ne bougent pas (elles dépendent des images, pas de la date)."""
    photos = {p["id"]: p for p in analyse["photos"]}
    analyse["photos"].sort(key=lambda p: (p["date"], p["id"]))
    series = [sorted(s, key=lambda i: (photos[i]["date"], i)) for s in analyse["series"]]
    series.sort(key=lambda s: photos[s[0]]["date"])
    moments, fin = [], None
    for n, s in enumerate(series):
        if fin is None or photos[s[0]]["date"] - fin > ecart_moment_s:
            moments.append([])
        moments[-1] += s
        fin = max(fin or 0, photos[s[-1]]["date"])
        for i in s:
            photos[i].update(serie=n, moment=len(moments) - 1)
    analyse["series"], analyse["moments"] = series, moments


# ---------------------------------------------------------------------------
# Séries d'un même appareil, entre deux remises à zéro de l'horloge
# ---------------------------------------------------------------------------
RE_NUMERO = re.compile(r"^(?:\d{3}[A-Za-z0-9_]{5}_)?[A-Za-z_]{1,5}(\d{4,5})(?!\d)")


def _ordre_prise(photos):
    """Ordre réel de prise de vue : le numéro du fichier (DSC_0412) si possible, sinon la date.
    Le numéro continue d'avancer même quand l'horloge repart à zéro."""
    nums = {}
    for p in photos:
        m = RE_NUMERO.match(p["id"])
        if m:
            nums[p["id"]] = int(m.group(1))
    if len(nums) < len(photos) or len(set(nums.values())) < 0.9 * len(photos):
        return sorted(photos, key=lambda p: (date_appareil(p), p["id"])), False
    if max(nums.values()) > 9000 and min(nums.values()) < 1000 and max(nums.values()) <= 9999:
        # le compteur est repassé de 9999 à 0001 : on coupe au plus grand trou
        tri = sorted(set(nums.values()))
        trou, debut = max((b - a, b) for a, b in zip(tri, tri[1:]))
        if trou > 1000:
            nums = {i: n + (10000 if n < debut else 0) for i, n in nums.items()}
    return sorted(photos, key=lambda p: (nums[p["id"]], date_appareil(p))), True


def _appareil(p, infos):
    return (p.get("marque", ""), p.get("modele", ""), infos.get(p["id"], {}).get("boitier", ""))


def series_horloge(photos, infos, coupes=()):
    """Découpe les photos de chaque appareil là où l'horloge a sauté."""
    appareils = {}
    for p in photos:
        if not infos.get(p["id"], {}).get("exif"):
            continue  # pas de date dans la photo : traité à part
        appareils.setdefault(_appareil(p, infos), []).append(p)
    res = []
    for app, liste in appareils.items():
        liste, numerotees = _ordre_prise(liste)
        bloc = [liste[0]]
        for a, b in zip(liste, liste[1:]):
            saut = date_appareil(b) - date_appareil(a)
            if b["id"] in coupes or saut > 400 * JOUR or (numerotees and saut < -60):
                res.append((app, bloc, numerotees))
                bloc = []
            bloc.append(b)
        res.append((app, bloc, numerotees))
    return res


# ---------------------------------------------------------------------------
# Incohérences
# ---------------------------------------------------------------------------
def luminance(p):
    """Luminosité réelle de la scène (IL à 100 ISO) d'après les réglages : plein soleil ≈ 15, intérieur ≈ 6."""
    try:
        t = p["vitesse"].split("/")
        t = float(t[0]) / float(t[1]) if len(t) == 2 else float(t[0])
        n = float(p["ouverture"].replace("f/", ""))
        return math.log2(n * n / t) - math.log2(float(p["iso"]) / 100)
    except (KeyError, AttributeError, IndexError, TypeError, ValueError, ZeroDivisionError):
        return None


def hauteur_soleil(ts, latitude=45.5):
    """Hauteur du soleil la plus favorable pour l'heure affichée par l'appareil, heure d'été ou non."""
    d = datetime.fromtimestamp(ts)
    decl = math.radians(-23.44 * math.cos(2 * math.pi * (d.timetuple().tm_yday + 10) / 365))
    phi, h = math.radians(latitude), d.hour + d.minute / 60
    return max(math.degrees(math.asin(math.sin(phi) * math.sin(decl) + math.cos(phi) * math.cos(decl)
                                      * math.cos(math.radians(15 * (h - x - 12))))) for x in (0, 1, 2))


def de_jour_la_nuit(dates_photos, latitude=45.5):
    """Photos en pleine lumière alors que l'heure dit qu'il fait nuit."""
    return [p["id"] for d, p in dates_photos
            if (luminance(p) or 0) >= 12 and hauteur_soleil(d, latitude) < -6]


def date_du_nom(nom):
    """Date écrite dans le nom du dossier (« 2026-07-14 Écrins »), sinon None."""
    m = re.search(r"(?<!\d)(20\d{2})[-_. ]?(\d{2})[-_. ]?(\d{2})(?!\d)", nom)
    m2 = re.search(r"(?<!\d)(20\d{2})[-_.](\d{2})(?!\d)", nom)
    try:
        if m:
            d = datetime(int(m[1]), int(m[2]), int(m[3]), 12)
        elif m2:
            d = datetime(int(m2[1]), int(m2[2]), 15, 12)
        else:
            return None
    except ValueError:
        return None
    return d.timestamp() if d.year >= 2005 else None  # « 2000-01-01 Sortie » vient de l'horloge à zéro


def verifier_decalage(photos, decalage, maintenant, latitude=45.5):
    """Dates obtenues si on décale ces photos, et ce qui resterait bizarre."""
    d = [(date_appareil(p) + decalage, p) for p in photos]
    debut, fin = min(x[0] for x in d), max(x[0] for x in d)
    alertes = []
    if fin > maintenant + 3600:
        alertes.append("Des photos seraient dans le futur.")
    if datetime.fromtimestamp(debut).year < 2002:
        alertes.append("Des photos resteraient datées d'avant 2002.")
    jour = de_jour_la_nuit(d, latitude)
    if len(jour) >= 2 and len(jour) >= 0.1 * len(d):
        alertes.append(f"{len(jour)} photos en plein jour tomberaient la nuit (par exemple {jour[0]}) : "
                       "vérifie l'heure du repère.")
    return {"debut": debut, "fin": fin, "alertes": alertes}


def _fr(ts):
    return datetime.fromtimestamp(ts).strftime("%d/%m/%Y")


def _debut_annee(ts):
    d = datetime.fromtimestamp(ts)
    return (ts - datetime(d.year, 1, 1).timestamp()) / JOUR


def examiner(nom, photos, infos, corrections, maintenant):
    """Séries de l'album avec leurs alertes. Chaque série : photos (dans l'ordre de prise), alertes,
    corrigee, ignoree, bornes (dates des séries voisines du même appareil) et proposition éventuelle."""
    par_id = {p["id"]: p for p in photos}
    ignorees = set(corrections["ignorees"])
    lat = [infos[p["id"]]["gps"][0] for p in photos if infos.get(p["id"], {}).get("gps")]
    latitude = float(np.median(lat)) if lat else 45.5
    series = []
    for app, bloc, numerotees in series_horloge(photos, infos, corrections["coupes"]):
        series.append({"appareil": " ".join(x for x in _nom_appareil(app)), "photos": [p["id"] for p in bloc],
                       "alertes": [], "app": app, "ordre_sur": numerotees})
    for s in series:
        d = [par_id[i]["date"] for i in s["photos"]]
        s["debut"], s["fin"], s["milieu"] = min(d), max(d), float(np.median(d))
        s["corrigee"] = any(par_id[i].get("decalage") for i in s["photos"])
        s["ignoree"] = s["photos"][0] in ignorees
        an = datetime.fromtimestamp(s["debut"]).year
        s["zero"] = an <= 2001
        if s["zero"]:
            s["alertes"].append(f"Datée du {_fr(s['debut'])} : l'horloge est sûrement repartie à zéro "
                                "(batterie vide).")
        elif s["fin"] > maintenant + JOUR:
            s["alertes"].append(f"Datée du {_fr(s['fin'])}, donc dans le futur.")
    # Loin du reste de l'album : comparé au nom du dossier, sinon au gros des photos
    saines = [s for s in series if not s["alertes"]]
    dates = np.array([par_id[i]["date"] for s in saines for i in s["photos"]])
    repere, source = date_du_nom(nom), "le nom du dossier"
    if repere is None and len(dates) >= 5:
        m = float(np.median(dates))
        if np.mean(np.abs(dates - m) < 30 * JOUR) >= 0.6:
            repere, source = m, "le reste de l'album"
    for s in saines:
        if repere and abs(s["milieu"] - repere) > 60 * JOUR:
            texte = f"Datée du {_fr(s['debut'])}, loin de la date attendue d'après {source} ({_fr(repere)})."
            if _debut_annee(s["debut"]) < 30:
                texte += " L'horloge a pu repartir au 1er janvier."
            s["alertes"].append(texte)
    for s in series:
        jour = [] if s["alertes"] else de_jour_la_nuit([(par_id[i]["date"], par_id[i]) for i in s["photos"]], latitude)
        if len(jour) >= 2 and len(jour) >= 0.1 * len(s["photos"]):
            h = datetime.fromtimestamp(par_id[jour[0]]["date"])
            s["alertes"].append(f"{len(jour)} photos en plein jour alors que l'heure dit qu'il fait nuit "
                                f"({jour[0]} à {h:%H:%M}) : l'heure de l'appareil est décalée.")
        # Date déjà corrigée à la main dans Google Photos : on la reprend
        ecarts = [round(infos[i]["google"] - date_appareil(par_id[i])) for i in s["photos"] if infos[i].get("google")]
        if s["alertes"] and ecarts:
            e = int(np.median(ecarts))
            if abs(e) > 2 * JOUR and np.mean(np.abs(np.array(ecarts) - e) < 3 * 3600) > 0.8:
                s["proposition"] = {"decalage": e, "source": "la date affichée dans Google Photos"}
    # Bornes : les séries saines juste avant et juste après, dans l'ordre de prise du même appareil
    for app in {s["app"] for s in series}:
        du_meme = [s for s in series if s["app"] == app]
        for k, s in enumerate(du_meme):
            if s["alertes"] and s["ordre_sur"]:
                avant = [x["fin"] for x in du_meme[:k] if not x["alertes"]]
                apres = [x["debut"] for x in du_meme[k + 1:] if not x["alertes"]]
                s["bornes"] = [avant[-1] if avant else None, apres[0] if apres else None]
    # Les séries sans problème d'un même appareil sont réunies : inutile de les montrer en morceaux
    reunies = []
    for s in series:
        a = reunies[-1] if reunies else None
        if a and a["app"] == s["app"] and s["photos"][0] not in corrections["coupes"] and \
                not any(x["alertes"] or x["corrigee"] for x in (a, s)):
            a["photos"] += s["photos"]
            a["debut"], a["fin"] = min(a["debut"], s["debut"]), max(a["fin"], s["fin"])
        else:
            reunies.append(s)
    series = reunies
    for s in series:
        for c in ("app", "milieu", "ordre_sur"):
            s.pop(c)
    sans = [p["id"] for p in photos if p["id"] in infos and not infos[p["id"]].get("exif")
            and not infos[p["id"]].get("google") and not p.get("capture") and not p.get("decalage")]
    return {"series": series, "sans_date": sans, "lieux_faux": lieux_incoherents(photos, infos), "repere": repere}


def _nom_appareil(app):
    marque, modele, _ = app
    if modele and marque and modele.lower().startswith(marque.lower().split()[0]):
        marque = ""
    return [x for x in (marque.title() if marque.isupper() else marque, modele) if x] or ["Appareil inconnu"]


def distance_m(a, b):
    la, lb = math.radians(a[0]), math.radians(b[0])
    h = math.sin((lb - la) / 2) ** 2 + math.cos(la) * math.cos(lb) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 12742000 * math.asin(min(1.0, math.sqrt(h)))


def lieux_incoherents(photos, infos):
    """Photo située très loin de celles prises juste avant ET juste après, impossible en si peu de temps."""
    pts = [(p["date"], infos[p["id"]]["gps"], p["id"]) for p in sorted(photos, key=lambda p: p["date"])
           if infos.get(p["id"], {}).get("gps") and not p.get("lieu")]

    def impossible(a, b):
        d = distance_m(a[1], b[1])
        return d > 20000 and d / max(1.0, abs(b[0] - a[0])) > 280  # plus vite qu'un avion de ligne
    return [b[2] for a, b, c in zip(pts, pts[1:], pts[2:])
            if impossible(a, b) and impossible(b, c) and not impossible(a, c)]


# ---------------------------------------------------------------------------
# Rapprochement automatique avec les photos d'un autre appareil (téléphone)
# ---------------------------------------------------------------------------
def _details(mini):
    g = cv2.imread(str(mini), cv2.IMREAD_GRAYSCALE) if str(mini).isascii() else None
    if g is None:
        with Image.open(mini) as im:
            g = np.asarray(im.convert("L"))
    pts, desc = cv2.SIFT_create(500).detectAndCompute(g, None)
    if desc is None or len(pts) < 20:
        return None
    desc = np.sqrt(desc / (desc.sum(axis=1, keepdims=True) + 1e-6))  # RootSIFT
    return np.float32([p.pt for p in pts]), desc.astype(np.float32)


def meme_scene(a, b):
    """Nombre de détails communs, placés de façon cohérente, entre deux photos."""
    if a is None or b is None:
        return 0
    s = a[1] @ b[1].T
    ordre = np.argpartition(-s, 1, axis=1)[:, :2]
    lignes = np.arange(len(s))
    x, y = s[lignes, ordre[:, 0]], s[lignes, ordre[:, 1]]
    un = np.where(x >= y, ordre[:, 0], ordre[:, 1])
    d1, d2 = np.sqrt(np.maximum(0, 2 - 2 * np.maximum(x, y))), np.sqrt(np.maximum(0, 2 - 2 * np.minimum(x, y)))
    bons = np.flatnonzero((d1 < 0.8 * d2) & (s.argmax(axis=0)[un] == lignes))
    if len(bons) < 12:
        return 0
    H, masque = cv2.findHomography(a[0][bons], b[0][un[bons]], cv2.RANSAC, 6.0)
    if H is None or not 0.02 < abs(np.linalg.det(H[:2, :2])) < 50:
        return 0
    return int(masque.sum())


def consensus(paires, tolerance=300):
    """paires : [(décalage, force, photo de la série, photo repère)]. Le décalage sur lequel plusieurs
    scènes différentes s'accordent à quelques minutes près. Une seule scène ne prouve rien : on peut
    rephotographier le même sommet une heure plus tard, même en rafale."""
    def scenes(dates):
        d = sorted(dates)
        return 1 + sum(b - a > 180 for a, b in zip(d, d[1:]))
    meilleur = None
    for d, *_ in paires:
        g = [q for q in paires if abs(q[0] - d) <= tolerance]
        n = min(scenes({date_appareil(q[2]) for q in g}), scenes({q[3]["date"] for q in g}))
        if meilleur is None or (n, sum(q[1] for q in g)) > meilleur[0]:
            meilleur = (n, sum(q[1] for q in g)), g
    if meilleur is None:
        return None
    (n, _), g = meilleur
    g = sorted(g, key=lambda q: -q[1])
    montrees = []  # une paire par scène, pour que l'utilisateur puisse vérifier d'un coup d'œil
    for q in g:
        if all(abs(date_appareil(q[2]) - date_appareil(m[2])) > 180 for m in montrees):
            montrees.append(q)
    return {"decalage": int(round(float(np.median([q[0] for q in g])))), "accord": n,
            "paires": [[q[2]["id"], q[3]["id"]] for q in montrees[:3]], "sur": n >= 2}


def rapprocher(serie, reperes, miniatures: Path, progres=lambda fait, total: None):
    """Cherche dans les photos « repères » (bien datées) les mêmes scènes que dans la série."""
    def echantillon(l, n):
        return l if len(l) <= n else [l[round(k * (len(l) - 1) / (n - 1))] for k in range(n)]
    serie, reperes = echantillon(serie, 250), echantillon(reperes, 250)
    total = len(serie) * 2 + len(reperes)
    det = []
    for k, p in enumerate(reperes + serie, 1):
        det.append(_details(miniatures / p["miniature"]))
        progres(k, total)
    dr, ds = det[:len(reperes)], det[len(reperes):]
    paires = []
    for k, (p, d) in enumerate(zip(serie, ds), 1):
        for r, e in zip(reperes, dr):
            n = meme_scene(d, e)
            if n >= 15:
                paires.append((r["date"] - date_appareil(p), n, p, r))
        progres(len(reperes) + len(serie) + k, total)
    return consensus(paires)


# ---------------------------------------------------------------------------
# Lieux estimés d'après les photos géolocalisées prises au même moment
# ---------------------------------------------------------------------------
def estimer_lieu(ts, points):
    """points : [(date, [lat, lon])] triés. Renvoie ([lat, lon], imprécision en m) ou None."""
    k = bisect.bisect_left(points, (ts,))
    a = points[k - 1] if k else None
    b = points[k] if k < len(points) else None
    ea, eb = (ts - a[0] if a else math.inf), (b[0] - ts if b else math.inf)
    if a and b and ea + eb <= 3 * 3600:
        d = distance_m(a[1], b[1])
        if d <= 5000:  # entre les deux : on avance au prorata du temps
            f = ea / (ea + eb) if ea + eb else 0
            return [round(a[1][i] + f * (b[1][i] - a[1][i]), 6) for i in (0, 1)], round(50 + min(ea, eb) * 1.2 + d / 4)
    proche, e = (a, ea) if ea <= eb else (b, eb)
    if proche and e <= 30 * 60:
        return proche[1], round(50 + e * 1.4)  # à la vitesse d'un marcheur
    return None


# ---------------------------------------------------------------------------
# Copies avec la bonne date
# ---------------------------------------------------------------------------
RE_DATE = re.compile(rb"\d{4}([:-])\d{2}\1\d{2}([ T])\d{2}:\d{2}:\d{2}")


def copier_datee(source, dest, decalage):
    """Copie d'un fichier avec ses dates décalées. L'image n'est ni décodée ni recompressée : seules
    les dates écrites en toutes lettres dans l'en-tête changent, à longueur égale."""
    source, dest = str(source), str(dest)
    if os.path.exists(dest):
        return
    tmp = dest + ".part"
    try:
        shutil.copyfile(source, tmp)
        dates = _dates_exif(source)

        def changer(m):
            t = m.group(0).decode("ascii")
            cle = t.replace("-", ":").replace("T", " ")
            if cle not in dates:
                return m.group(0)
            n = datetime.fromtimestamp(datetime.strptime(cle, FORMAT).timestamp() + decalage)
            sep, milieu = m.group(1).decode(), m.group(2).decode()
            return n.strftime(f"%Y{sep}%m{sep}%d{milieu}%H:%M:%S").encode("ascii")
        if dates:
            with open(tmp, "r+b") as fh:
                donnees = fh.read()
                nouvelles = RE_DATE.sub(changer, donnees)
                if len(nouvelles) != len(donnees):
                    raise ValueError("taille modifiée")
                fh.seek(0)
                fh.write(nouvelles)
        t = max(datetime.strptime(d, FORMAT).timestamp() for d in dates) if dates else os.path.getmtime(source)
        t += decalage
        os.utime(tmp, (t, t))
        os.replace(tmp, dest)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _dates_exif(chemin):
    """Dates de prise de vue du fichier (celles à décaler), en toutes lettres."""
    res = set()
    try:
        with Image.open(chemin) as im:
            ex = im.getexif()
            ifd = ex.get_ifd(0x8769)
            res |= {str(v).strip("\0 ") for v in (ex.get(0x0132), ifd.get(0x9003), ifd.get(0x9004)) if v}
    except Exception:
        pass
    try:
        import exifread
        with open(chemin, "rb") as fh:
            t = exifread.process_file(fh, details=False)
        res |= {str(t[k]).strip() for k in ("Image DateTime", "EXIF DateTimeOriginal", "EXIF DateTimeDigitized")
                if k in t}
    except Exception:
        pass
    return {d for d in res if _date_lisible(d)}


def gps_exif(lieu):
    """Bloc GPS pour l'EXIF des JPEG créés par l'appli."""
    def dms(v):
        v = abs(v)
        d, m = int(v), int(v % 1 * 60)
        return (float(d), float(m), round((v - d - m / 60) * 3600, 3))
    return {1: "N" if lieu[0] >= 0 else "S", 2: dms(lieu[0]), 3: "E" if lieu[1] >= 0 else "W", 4: dms(lieu[1])}
