# -*- coding: utf-8 -*-
"""
Lecture d'un export Google Takeout (Google Photos).

- Lit directement les archives « takeout-….zip » (pas besoin de les décompresser)
  et/ou un dossier « Takeout » déjà décompressé.
- Range les photos par album dans « Albums Google Photos », à côté de l'export.
  Les octets des photos ne sont jamais modifiés, et l'export n'est jamais touché.
- Une photo présente dans un album ET dans « Photos de 2026 » n'est gardée que
  dans l'album. Les dossiers par année sont découpés par mois.
- Retrouve la fiche JSON de chaque photo : vraie date de prise de vue et lien
  direct vers la photo en ligne (_TRI/google.json, sert à la page « Suppressions »).
"""

import json
import os
import re
import shutil
import unicodedata
import zipfile
import zlib
from datetime import datetime
from pathlib import Path, PurePosixPath

import dates_lieux

NOM_DEST = "Albums Google Photos"
EXT_VIDEO = {".mp4", ".mov", ".m4v", ".avi", ".3gp", ".mkv", ".webm", ".mts", ".m2ts", ".mpg", ".wmv", ".mp", ".mv"}
SUFFIXES_MODIFIE = ("-modifié", "-modifie", "-edited", "-bearbeitet", "-editado", "-modificato")
RE_ZIP = re.compile(r"^takeout-.*\.zip$", re.I)
RE_ANNEE = re.compile(r"^photos? \w+ (\d{4})$", re.I)  # « Photos de 2026 », « Photos from 2026 »
RE_NUM = re.compile(r"\((\d+)\)$")
CORBEILLES = {"corbeille", "trash", "bin"}
SUFFIXE_FICHE = ".supplemental-metadata"


def _propre(texte):
    """Accents composés et espaces insécables normalisés (varient selon les exports)."""
    return " ".join(unicodedata.normalize("NFC", texte).replace("\xa0", " ").replace("\u202f", " ").split())


def _nom_windows(texte, maxi=80):
    n = "".join("_" if c in '<>:"/\\|?*' or ord(c) < 32 else c for c in _propre(texte))
    return n[:maxi].strip(" .") or "Sans titre"


def _nom_fichier(nom):
    """Nom de fichier valable sous Windows, extension gardée."""
    p = PurePosixPath(unicodedata.normalize("NFC", nom))
    return _nom_windows(p.stem, 120) + p.suffix.strip()


def _dossiers_takeout(dossier: Path):
    if _propre(dossier.name).lower() in ("takeout", "google photos"):
        return [dossier]
    return [d for d in dossier.iterdir() if d.is_dir() and re.match(r"^takeout\b", d.name, re.I)
            and any(x.is_dir() and _propre(x.name).lower().startswith("google photos")
                    for y in (d, d / "Takeout") if y.is_dir() for x in y.iterdir())]


def est_export(dossier: Path) -> bool:
    try:
        return any(RE_ZIP.match(f.name) for f in dossier.iterdir() if f.is_file()) or bool(_dossiers_takeout(dossier))
    except OSError:
        return False


def dossier_destination(dossier: Path) -> Path:
    while _propre(dossier.name).lower() in ("takeout", "google photos") and dossier.parent != dossier:
        dossier = dossier.parent
    return dossier / NOM_DEST


class _Element:
    """Un fichier de l'export, dans une archive ou sur le disque."""

    def __init__(self, album, nom, taille, zip_=None, info=None, chemin=None):
        self.album, self.nom, self.taille = _propre(album), unicodedata.normalize("NFC", nom), taille
        self.zip, self.info, self.chemin = zip_, info, chemin

    def ouvrir(self):
        return self.zip.open(self.info) if self.zip else open(self.chemin, "rb")

    def crc(self):
        if self.info is not None:
            return self.info.CRC
        c = 0
        with open(self.chemin, "rb") as fh:
            while bloc := fh.read(1 << 20):
                c = zlib.crc32(bloc, c)
        return c


def _lister(dossier: Path, ouverts):
    elements = []
    for f in sorted(dossier.iterdir()):
        if not (f.is_file() and RE_ZIP.match(f.name)):
            continue
        try:
            z = zipfile.ZipFile(f)
        except (zipfile.BadZipFile, OSError):
            raise RuntimeError(f"L'archive {f.name} est abîmée ou incomplète. Retélécharge-la depuis Google Takeout, "
                               "puis relance : ce qui est déjà copié ne sera pas refait.")
        ouverts.append(z)
        for i in z.infolist():
            m = PurePosixPath(i.filename).parts
            if not i.is_dir() and len(m) >= 3:  # Takeout/Google Photos/<album>/<fichier>
                elements.append(_Element(m[-2], m[-1], i.file_size, zip_=z, info=i))
    for racine in _dossiers_takeout(dossier):
        for base, _sous, noms in os.walk(racine):
            for n in noms:
                c = Path(base) / n
                elements.append(_Element(c.parent.name, n, c.stat().st_size, chemin=c))
    return elements


def archives_manquantes(noms):
    """Numéros absents dans une suite takeout-…-001.zip, -002.zip… (le nombre total n'est pas connu)."""
    series = {}
    for n in noms:
        m = re.match(r"^(takeout-.*?)-(\d{3})\.zip$", n, re.I)
        if m:
            series.setdefault(m.group(1), set()).add(int(m.group(2)))
    return [f"{s}-{i:03d}.zip" for s, nums in series.items() for i in range(1, max(nums)) if i not in nums]


def _decouper_fiche(nom_json):
    """« IMG.jpg.supplemental-met(1).json » -> (« img.jpg », « 1 »)."""
    base, num = nom_json[:-5], ""
    m = RE_NUM.search(base)
    if m and "." in base[:m.start()]:
        num, base = m.group(1), base[:m.start()]
    p = base.rfind(".")
    if p > 0 and SUFFIXE_FICHE.startswith(base[p:]):  # suffixe souvent coupé par Google
        base = base[:p]
    return base.lower(), num


def _index_fiches(noms_json):
    return {_decouper_fiche(n): n for n in noms_json}


def trouver_fiche(nom, index):
    """Nom de la fiche JSON d'une photo (noms tronqués, numérotés, versions modifiées)."""
    p = PurePosixPath(nom)
    essais = [(p.stem, p.suffix)]
    m = RE_NUM.search(p.stem)
    num0 = m.group(1) if m else ""
    sans_num = p.stem[:m.start()] if m else p.stem
    for s in SUFFIXES_MODIFIE:
        if sans_num.lower().endswith(s):
            essais.append((sans_num[:-len(s)] + (f"({num0})" if m else ""), p.suffix))
    for stem, ext in essais:
        candidats = [((stem + ext).lower(), "")]
        m = RE_NUM.search(stem)
        if m:
            candidats.insert(0, ((stem[:m.start()] + ext).lower(), m.group(1)))
        for c in candidats:
            if c in index:
                return index[c]
        for entier, num in candidats:  # nom long coupé par Google
            for (base, n), fiche in index.items():
                if n == num and len(base) >= 40 and entier.startswith(base):
                    return fiche
    return None


def _lire_fiche(element):
    try:
        with element.ouvrir() as fh:
            d = json.loads(fh.read().decode("utf-8"))
        t = int((d.get("photoTakenTime") or {}).get("timestamp") or 0)
        url = str(d.get("url") or "")
        infos = {"date": t or None, "url": url if url.startswith("https://photos.google.com/") else ""}
        for cle in ("geoDataExif", "geoData"):  # position de l'appareil, sinon celle connue de Google
            g = d.get(cle) or {}
            lieu = dates_lieux.coordonnees_valides(g.get("latitude"), g.get("longitude"))
            if lieu:
                infos["lieu"] = lieu
                break
        return infos
    except Exception:
        return {}


def importer(dossier: Path, extensions, progres=lambda etape, fait, total, message="": None):
    """Range l'export par album. Renvoie {albums: [Path], photos, videos, doublons, manquantes}."""
    ouverts = []
    try:
        return _importer(dossier, extensions, progres, ouverts)
    finally:
        for z in ouverts:
            z.close()


def _importer(dossier, extensions, progres, ouverts):
    progres("Lecture de l'export Google", 0, 0)
    elements = _lister(dossier, ouverts)
    fiches, photos, videos = {}, [], 0
    for e in elements:
        ext = PurePosixPath(e.nom).suffix.lower()
        if e.album.lower() in CORBEILLES:
            continue
        if ext == ".json":
            fiches.setdefault(e.album, {})[e.nom] = e
        elif ext in extensions:
            photos.append(e)
        elif ext in EXT_VIDEO:
            videos += 1
    if not photos:
        raise RuntimeError("Aucune photo dans cet export. Choisis le dossier qui contient les fichiers takeout-….zip.")

    # Doublons exacts entre un album et le dossier de l'année : on garde celui de l'album
    nommees = {}
    for e in photos:
        if not RE_ANNEE.match(e.album):
            nommees.setdefault(e.taille, []).append(e)
    gardees, doublons = [], 0
    for e in photos:
        if RE_ANNEE.match(e.album) and e.taille in nommees and \
                e.crc() in {x.crc() for x in nommees[e.taille]}:
            doublons += 1
        else:
            gardees.append(e)

    index = {a: _index_fiches(f) for a, f in fiches.items()}
    dest = dossier_destination(dossier)
    plan, pris, google = [], {}, {}
    for k, e in enumerate(gardees):
        if k % 200 == 0:
            progres("Lecture des dates", k, len(gardees))
        nom_fiche = trouver_fiche(e.nom, index.get(e.album, {}))
        fiche = _lire_fiche(fiches[e.album][nom_fiche]) if nom_fiche else {}
        album = _nom_windows(e.album)
        annee = RE_ANNEE.match(e.album)
        if annee:
            album = f"Photos de {annee.group(1)}"
            if fiche.get("date"):
                album = f"Photos de {datetime.fromtimestamp(fiche['date']):%Y-%m}"
        nom, n = _nom_fichier(e.nom), 2
        p = PurePosixPath(nom)
        while (cle := (album.lower(), nom.lower())) in pris:
            if pris[cle].taille == e.taille and pris[cle].crc() == e.crc():
                break  # même fichier présent deux fois (archive + dossier décompressé)
            nom, n = f"{p.stem}_{n}{p.suffix}", n + 1
        if cle in pris:
            continue
        pris[cle] = e
        plan.append((e, dest / album / nom, fiche))
        if fiche:
            google.setdefault(album, {})[nom] = fiche

    a_copier = [(e, c, f) for e, c, f in plan if not (c.exists() and c.stat().st_size == e.taille)
                and not _mise_de_cote(c)]
    dest.mkdir(parents=True, exist_ok=True)
    besoin = sum(e.taille for e, _c, _f in a_copier)
    libre = shutil.disk_usage(dest).free
    if besoin * 1.05 > libre:
        raise RuntimeError(f"Pas assez de place sur ce disque : il faut {besoin / 1e9:.0f} Go et il reste "
                           f"{libre / 1e9:.0f} Go. Déplace les archives sur un disque plus grand.")
    copie = 0
    for k, (e, cible, fiche) in enumerate(a_copier, 1):
        cible.parent.mkdir(parents=True, exist_ok=True)
        _copier(e, cible, fiche.get("date"))
        copie += e.taille
        progres("Copie des photos par album", k, len(a_copier), f"{copie / 1e9:.1f} Go".replace(".", ","))
    for album, infos in google.items():
        d = dest / album / "_TRI"
        d.mkdir(parents=True, exist_ok=True)
        f = d / "google.json"
        try:
            anciennes = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            anciennes = {}
        f.write_text(json.dumps({**anciennes, **infos}, ensure_ascii=False), encoding="utf-8")
    return {"albums": sorted({c.parent for _e, c, _f in plan}), "photos": len(plan), "videos": videos,
            "doublons": doublons,
            "manquantes": archives_manquantes([f.name for f in dossier.iterdir() if f.is_file()])}


def _mise_de_cote(cible: Path):
    """Photo déjà écartée par l'utilisateur : une relance ne doit pas la faire revenir."""
    return (cible.parent / "_TRI" / "corbeille_a_verifier" / cible.name).exists()


def _copier(e, cible: Path, date):
    # Toujours une vraie copie : un lien partagerait la date du fichier avec l'export d'origine
    tmp = cible.with_name(cible.name + ".part")
    try:
        with e.ouvrir() as src, open(tmp, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
    except (zipfile.BadZipFile, zlib.error) as exc:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"L'archive {Path(e.zip.filename).name} est abîmée ({exc}). Retélécharge-la puis relance.")
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    if date and date > 0:
        try:
            os.utime(tmp, (date, date))
        except OSError:
            pass
    os.replace(tmp, cible)
