# -*- coding: utf-8 -*-
"""Export Takeout, détection des copies et captures, cadrage des fonds d'écran.
    python -m unittest discover tests"""

import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

TMP = tempfile.TemporaryDirectory()
os.environ["TRI_PHOTOS_DONNEES"] = str(Path(TMP.name) / "donnees")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import amelioration  # noqa: E402
import analyse  # noqa: E402
import config_tri  # noqa: E402
import fonds_ecran  # noqa: E402
import takeout  # noqa: E402

LONG = "Une photo avec un nom vraiment beaucoup trop long pour Google"


def paysage(graine, w=1600, h=1200):
    r = np.random.default_rng(graine)
    im = cv2.resize(r.integers(0, 255, (9, 12, 3), np.uint8), (w, h), interpolation=cv2.INTER_CUBIC)
    for _ in range(60):
        x, y = int(r.integers(0, w)), int(r.integers(0, h))
        cv2.rectangle(im, (x, y), (x + int(r.integers(20, 200)), y + int(r.integers(20, 200))),
                      tuple(int(v) for v in r.integers(0, 255, 3)), -1)
    return im


def jpeg(im, marque="Google", date="2026:07:14 10:00:00", q=92):
    ex = Image.Exif()
    if marque:
        ex[0x010F] = marque
        ex[0x0132] = date
        ex.get_ifd(0x8769)[0x9003] = date
    b = io.BytesIO()
    Image.fromarray(im).save(b, "JPEG", quality=q, exif=ex.tobytes())
    return b.getvalue()


def fiche(titre, t=1784023200, lien="AF1Q"):
    return json.dumps({"title": titre, "photoTakenTime": {"timestamp": str(t)},
                       "url": f"https://photos.google.com/photo/{lien}"}).encode()


def faux_export(d: Path):
    a = paysage(1)
    A = jpeg(a)
    alpes, an = "Takeout/Google Photos/Alpes été/", "Takeout/Google Photos/Photos de 2026/"
    with zipfile.ZipFile(d / "takeout-20261230T100000Z-001.zip", "w") as z:
        z.writestr(alpes + "IMG_1.jpg", A)
        z.writestr(alpes + "IMG_1.png", b"")
        z.writestr(alpes + "IMG_1(1).jpg", jpeg(paysage(2)))
        z.writestr(alpes + "IMG_1-modifié.jpg", jpeg(255 - a))
        z.writestr(alpes + LONG[:47] + ".jpg", jpeg(paysage(3)))
        z.writestr(alpes + "WA0001.jpg", jpeg(cv2.resize(a, (800, 600), interpolation=cv2.INTER_AREA), marque=None))
        z.writestr(alpes + "film.mp4", b"video")
        z.writestr(an + "IMG_1.jpg", A)
        z.writestr(an + "seule.jpg", jpeg(paysage(4), marque=None))
        z.writestr("Takeout/Google Photos/Corbeille/jetee.jpg", jpeg(paysage(9)))
    with zipfile.ZipFile(d / "takeout-20261230T100000Z-003.zip", "w") as z:
        z.writestr(alpes + "IMG_1.jpg.supplemental-metadata.json", fiche("IMG_1.jpg", lien="un"))
        z.writestr(alpes + "IMG_1.jpg.supplemental-metadata(1).json", fiche("IMG_1.jpg", lien="deux"))
        z.writestr(alpes + LONG[:46] + ".json", fiche(LONG + ".jpg", lien="long"))
        z.writestr(alpes + "métadonnées.json", b'{"title": "Alpes"}')
        z.writestr(alpes + "Screenshot_20260801-101010.png", _png(paysage(5, 1080, 2340)))
        z.writestr(an + "seule.jpg.supplemental-me.json", fiche("seule.jpg", t=1773000000, lien="seule"))


def _png(im):
    b = io.BytesIO()
    Image.fromarray(im).save(b, "PNG")
    return b.getvalue()


class Fiches(unittest.TestCase):
    def test_noms(self):
        i = takeout._index_fiches(["a.jpg.json", "a.jpg(2).json", "b.jpg.supplemental-metadata.json", "c.jpg.s.json",
                                   "d(1).jpg.supplemental-metadata.json", "métadonnées.json"])
        for nom, attendu in (("a.jpg", "a.jpg.json"), ("a(2).jpg", "a.jpg(2).json"), ("a(3).jpg", None),
                             ("b-edited.jpg", "b.jpg.supplemental-metadata.json"), ("c.jpg", "c.jpg.s.json"),
                             ("d(1).jpg", "d(1).jpg.supplemental-metadata.json"), ("z.jpg", None)):
            self.assertEqual(takeout.trouver_fiche(nom, i), attendu, nom)

    def test_archives_manquantes(self):
        self.assertEqual(takeout.archives_manquantes(["takeout-X-001.zip", "takeout-X-003.zip"]), ["takeout-X-002.zip"])


class Import(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = Path(TMP.name) / "export"
        cls.d.mkdir()
        faux_export(cls.d)
        cls.avant = {f.name: f.read_bytes() for f in cls.d.iterdir()}
        cls.r = takeout.importer(cls.d, analyse.EXT_RAW | analyse.EXT_IMG)
        cls.alpes = cls.d / takeout.NOM_DEST / "Alpes été"
        cls.res = analyse.lancer(cls.alpes, cls.alpes / "_TRI", 2, utiliser_ia=False, progres=lambda *a: None)
        cls.p = {x["id"]: x for x in cls.res["photos"]}

    def test_bilan(self):
        self.assertTrue(takeout.est_export(self.d))
        self.assertEqual((self.r["videos"], self.r["doublons"]), (1, 1))
        self.assertEqual(self.r["manquantes"], ["takeout-20261230T100000Z-002.zip"])
        self.assertEqual([a.name for a in self.r["albums"]], ["Alpes été", "Photos de 2026-03"])

    def test_export_intact_et_copie_identique(self):
        self.assertEqual(self.avant, {f.name: f.read_bytes() for f in self.d.iterdir() if f.is_file()})
        self.assertEqual((self.alpes / "IMG_1.jpg").read_bytes(), jpeg(paysage(1)))

    def test_liens_et_dates(self):
        g = json.loads((self.alpes / "_TRI" / "google.json").read_text(encoding="utf-8"))
        fins = {k: v["url"].rsplit("/", 1)[1] for k, v in g.items()}
        self.assertEqual(fins["IMG_1.jpg"], "un")
        self.assertEqual(fins["IMG_1(1).jpg"], "deux")
        self.assertEqual(fins["IMG_1-modifié.jpg"], "un")
        self.assertEqual(fins[LONG[:47] + ".jpg"], "long")
        seule = self.d / takeout.NOM_DEST / "Photos de 2026-03" / "seule.jpg"
        self.assertEqual(int(seule.stat().st_mtime), 1773000000)

    def test_relance(self):
        etapes = []
        takeout.importer(self.d, analyse.EXT_RAW | analyse.EXT_IMG, lambda e, *a: etapes.append(e))
        # seul le PNG vide (0 octet) est illisible ; tout le reste est déjà là
        self.assertNotIn("Copie des photos par album", etapes)

    def test_suggestions(self):
        self.assertEqual(self.p["WA0001"]["rejets"], ["doublon moins bon"])
        self.assertEqual(self.p["WA0001"]["copie_de"], "IMG_1")
        self.assertEqual(self.p["Screenshot_20260801-101010"]["rejets"], ["capture d'écran"])
        for bonne in ("IMG_1", "IMG_1(1)", "IMG_1-modifié"):
            self.assertEqual(self.p[bonne]["rejets"], [], bonne)

    def test_rafale_jamais_supprimee(self):
        base = dict(raw=None, jpg="x", marque="Google", pixels=100, largeur=4, hauteur=3)
        photos = [dict(base, id="a", poids=10), dict(base, id="b", poids=11)]
        analyse.reperer_copies(photos, np.array([[1.0, 0], [1.0, 0]]))
        self.assertFalse(any("copie_de" in p for p in photos))

    def test_archive_abimee(self):
        d = Path(TMP.name) / "abimee"
        d.mkdir()
        (d / "takeout-1-001.zip").write_bytes(b"PK pas fini")
        with self.assertRaisesRegex(RuntimeError, "takeout-1-001.zip"):
            takeout.importer(d, {".jpg"})


class Fonds(unittest.TestCase):
    def cadre(self, W, H, sujet_x, dims=(1440, 3120), vis=()):
        sal = np.full((48, 64) if W > H else (64, 48), 0.1, np.float32)
        for x in sujet_x:
            c = int(x * sal.shape[1])
            sal[:, max(0, c - 4):c + 4] = 1
        return fonds_ecran.choisir_cadre(W, H, *dims, sal, list(vis), True, 0.6)

    def test_orientations(self):
        self.assertTrue(self.cadre(3000, 4000, [.5])[1]["bonne_orientation"])
        b, i = self.cadre(6000, 4000, [.7])  # sujet décalé, assez de pixels : le cadre le suit
        self.assertFalse(i["bonne_orientation"])
        self.assertTrue(b[0] < 4200 < b[0] + b[2])
        self.assertIsNone(self.cadre(6000, 4000, [.1, .5, .9])[0])  # sujet étalé
        self.assertIsNone(self.cadre(2400, 1600, [.5])[0])  # pas assez de pixels
        self.assertIsNone(self.cadre(6000, 4000, [.5], vis=[(100, 100, 300, 300), (5500, 100, 300, 300)])[0])

    def test_dimensions_exactes_et_ecarter(self):
        d = Path(TMP.name) / "fonds"
        config_tri.sauver_config_locale(dossier_fonds=d, ecran_tel="720x1560", ecran_pc="1280x720")
        f = Path(TMP.name) / "h.jpg"
        f.write_bytes(jpeg(paysage(7, 2000, 1500)))
        p = dict(id="h", raw=None, jpg=str(f), poids=1, date=1.8e9, rotation=0)
        ia, amelioration.obtenir = amelioration.obtenir, lambda: None
        try:
            b = fonds_ecran.creer([("s", "A", p), ("t", "B", p)], ["pc"], lambda *a: None)
            self.assertEqual((b["pc"], b["erreurs"]), (1, []))  # même photo dans deux albums : un seul fond
            (idf, e), = fonds_ecran.lire_index(d).items()
            with Image.open(d / e["fichier"]) as im:
                self.assertEqual(im.size, (1280, 720))
            fonds_ecran.ecarter(idf)
            self.assertFalse((d / e["fichier"]).exists())
            self.assertEqual(fonds_ecran.creer([("s", "A", p)], ["pc"], lambda *a: None)["deja"], 1)
            self.assertFalse((d / e["fichier"]).exists())
        finally:
            amelioration.obtenir = ia


class PleineTaille(unittest.TestCase):
    def test_proposer_garder_exporter(self):
        import serveur
        d = Path(TMP.name) / "vieilles"
        d.mkdir()
        bruit = np.random.default_rng(0).normal(0, 12, (1200, 1600, 3))
        lisse = cv2.GaussianBlur(paysage(20), (0, 0), 0.6)
        (d / "grain.jpg").write_bytes(jpeg(np.clip(lisse * 0.8 + 20 + bruit, 0, 255).astype(np.uint8), q=97))
        (d / "propre.jpg").write_bytes(jpeg(paysage(21), date="2026:07:14 12:00:00"))
        avant = {f.name: f.read_bytes() for f in d.iterdir()}
        analyse.lancer(d, d / "_TRI", 2, utiliser_ia=False, progres=lambda *a: None)
        s = serveur.Session(d)
        for i in s.decisions:
            s.decisions[i] = "meilleure"
        x4, ob = amelioration._x4, amelioration.obtenir
        amelioration.obtenir = lambda: (None, "cpu")
        amelioration._x4 = lambda im: cv2.resize(cv2.medianBlur(im, 5), None, fx=4, fy=4)
        try:
            bilan, erreurs = s.ameliorer(["grain", "propre"], False, lambda *a: None)
            self.assertEqual((bilan, erreurs), ({"proposee": 1, "inutile": 1}, []))
        finally:
            amelioration._x4, amelioration.obtenir = x4, ob
        with Image.open(s.fichier_ameliore("grain")) as im:
            self.assertEqual(im.size, (1600, 1200))
        self.assertEqual(avant, {f.name: f.read_bytes() for f in d.iterdir() if f.is_file()})
        export = d / "_TRI" / "export"
        s._exporter()
        self.assertFalse((export / "meilleures" / "grain_IA.jpg").exists())  # pas encore validée
        s.choisir_ia("grain", True)
        s._exporter()
        self.assertTrue((export / "meilleures" / "grain_IA.jpg").exists())
        self.assertTrue((export / "a_envoyer_google_photos" / "grain.jpg").exists())
        s.pivoter("grain", 90)
        self.assertFalse(s.fichier_ameliore("grain").exists())


if __name__ == "__main__":
    unittest.main()
