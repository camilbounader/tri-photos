# -*- coding: utf-8 -*-
"""Dates incohérentes, recalage d'une série, copies datées, carte.
    python -m unittest discover tests"""

import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TMP = tempfile.TemporaryDirectory()
os.environ.setdefault("TRI_PHOTOS_DONNEES", str(Path(TMP.name) / "donnees"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
from PIL.TiffImagePlugin import IFDRational  # noqa: E402

import analyse  # noqa: E402
import dates_lieux as dl  # noqa: E402
import serveur  # noqa: E402
import takeout  # noqa: E402

NIKON, TEL = ("NIKON CORPORATION", "NIKON D5600"), ("Google", "Pixel 8")


def ts(*a):
    return datetime(*a).timestamp()


def scene(graine, w=1600, h=1067):
    r = np.random.default_rng(graine)
    im = cv2.resize(r.integers(60, 200, (6, 9, 3), np.uint8), (w, h), interpolation=cv2.INTER_CUBIC)
    for _ in range(220):
        c = r.integers(0, (w, h))
        pts = (c + r.integers(-60, 60, (5, 2))).astype(np.int32)
        cv2.fillPoly(im, [pts], tuple(int(v) for v in r.integers(0, 255, 3)))
    return im


def ecrire(f, im, date, app, gps=None, expo=(1, 500), diaph=8.0, iso=100):
    ex = Image.Exif()
    ex[0x010F], ex[0x0110] = app
    d = datetime.fromtimestamp(date).strftime(dl.FORMAT)
    ex[0x0132] = d
    ifd = ex.get_ifd(0x8769)
    ifd[0x9003] = ifd[0x9004] = d
    ifd[0x829A], ifd[0x829D], ifd[0x8827] = IFDRational(*expo), IFDRational(int(diaph * 10), 10), iso
    if gps:
        ex.get_ifd(0x8825).update(dl.gps_exif(gps))
    Image.fromarray(im).save(f, "JPEG", quality=92, exif=ex.tobytes())


def photo(i, date, app=NIKON, **k):
    return dict(dict(id=i, date=date, marque=app[0], modele=app[1], vitesse="1/500", ouverture="f/8.0", iso="100"), **k)


def examiner(nom, photos, infos=None, corr=None, maintenant=ts(2026, 12, 31)):
    infos = {p["id"]: dict({"exif": True, "gps": None, "boitier": ""}, **(infos or {}).get(p["id"], {})) for p in photos}
    return dl.examiner(nom, photos, infos, corr or {"decalages": {}, "lieux": {}, "ignorees": [], "coupes": []}, maintenant)


class Incoherences(unittest.TestCase):
    def test_deux_remises_a_zero(self):
        ph = [photo(f"DSC_{100 + k:04d}", ts(2026, 7, 10, 10, k)) for k in range(5)]
        ph += [photo(f"DSC_{105 + k:04d}", ts(2000, 1, 1, 0, 10 + k)) for k in range(5)]
        ph += [photo(f"DSC_{110 + k:04d}", ts(2000, 1, 1, 0, 2 + k)) for k in range(5)]
        ph += [photo(f"DSC_{115 + k:04d}", ts(2026, 7, 20, 10, k)) for k in range(5)]
        s = examiner("Sorties", ph)["series"]
        self.assertEqual([(len(x["photos"]), bool(x["alertes"])) for x in s],
                         [(5, False), (5, True), (5, True), (5, False)])
        self.assertEqual(s[2]["bornes"], [ts(2026, 7, 10, 10, 4), ts(2026, 7, 20, 10, 0)])

    def test_compteur_repasse_a_zero(self):
        ph = [photo(f"DSC_{n:04d}", ts(2026, 7, 10, 10, k)) for k, n in enumerate([9997, 9998, 9999, 1, 2, 3])]
        s = examiner("Sortie", ph)["series"]
        self.assertEqual([len(x["photos"]) for x in s], [6])
        self.assertEqual(s[0]["photos"][3], "DSC_0001")

    def test_loin_du_nom_du_dossier(self):
        ph = [photo(f"DSC_{k:04d}", ts(2016, 1, 1, 3, k)) for k in range(5)]
        self.assertIn("1er janvier", examiner("2026-07-14 Écrins", ph)["series"][0]["alertes"][0])
        midi = [dict(p, date=p["date"] + 9 * 3600) for p in ph]
        self.assertEqual(examiner("Écrins", midi)["series"][0]["alertes"], [])
        self.assertIsNone(dl.date_du_nom("2000-01-01 Sortie"))

    def test_jour_la_nuit(self):
        nuit = [photo(f"DSC_{k:04d}", ts(2026, 7, 14, 1, k)) for k in range(6)]
        self.assertIn("plein jour", examiner("x", nuit)["series"][0]["alertes"][0])
        etoiles = [dict(p, vitesse="20", ouverture="f/2.8", iso="3200") for p in nuit]
        self.assertEqual(examiner("x", etoiles)["series"][0]["alertes"], [])
        for mois, h in ((7, 6), (7, 21), (12, 9), (12, 16)):  # aube et soir : normal
            jour = [photo(f"DSC_{k:04d}", ts(2026, mois, 14, h, k)) for k in range(6)]
            self.assertEqual(examiner("x", jour)["series"][0]["alertes"], [], (mois, h))

    def test_futur_et_date_google(self):
        ph = [photo(f"DSC_{k:04d}", ts(2000, 1, 1, 0, k)) for k in range(4)]
        g = {p["id"]: {"google": p["date"] + 836000000} for p in ph}
        self.assertEqual(examiner("x", ph, g)["series"][0]["proposition"]["decalage"], 836000000)
        g = {p["id"]: {"google": p["date"] + 3600} for p in ph}
        self.assertNotIn("proposition", examiner("x", ph, g)["series"][0])
        self.assertIn("futur", examiner("x", [photo("a", ts(2031, 1, 1))])["series"][0]["alertes"][0])

    def test_lieu_impossible(self):
        ph = [photo(f"IMG_{k:04d}", ts(2026, 7, 14, 10, k), TEL) for k in range(5)]
        g = {p["id"]: {"gps": [44.9 + k / 1000, 6.4]} for k, p in enumerate(ph)}
        g["IMG_0002"] = {"gps": [48.85, 2.35]}
        self.assertEqual(examiner("x", ph, g)["lieux_faux"], ["IMG_0002"])


class Calculs(unittest.TestCase):
    def test_consensus(self):
        def q(dec, s, r):
            return dec, 30, photo(f"n{s}", s), photo(f"t{r}", r)
        # une rafale du même sommet, reprise une heure plus tard, ne prouve rien
        rafale = [q(3600, 0, 3600), q(3598, 4, 3602), q(3601, 2, 3603)]
        self.assertFalse(dl.consensus(rafale)["sur"])
        r = dl.consensus(rafale + [q(50, 1000, 1050), q(70, 5000, 5070), q(9000, 5000, 14000)])
        self.assertEqual((r["decalage"], r["accord"], r["sur"]), (60, 2, True))
        self.assertIsNone(dl.consensus([]))

    def test_estimation(self):
        pts = [(0, [45.0, 6.0]), (600, [45.002, 6.0]), (90000, [48.0, 2.0])]
        self.assertAlmostEqual(dl.estimer_lieu(300, pts)[0][0], 45.001)
        self.assertEqual(dl.estimer_lieu(1200, pts)[0], [45.002, 6.0])
        self.assertIsNone(dl.estimer_lieu(40000, pts))
        self.assertIsNone(dl.estimer_lieu(0, []))

    def test_gps(self):
        for l in ([45.123456, -6.98765], [-33.5, 151.2]):
            g = dl.gps_exif(l)
            for a, b in zip(dl._gps(g[2], g[1], g[4], g[3]), l):
                self.assertAlmostEqual(a, b, 5)
        self.assertIsNone(dl.coordonnees_valides(0, 0))
        self.assertIsNone(dl.coordonnees_valides(float("nan"), 3))

    def test_copie_datee(self):
        f, g = Path(TMP.name) / "a.jpg", Path(TMP.name) / "b.jpg"
        ecrire(f, scene(1), ts(2000, 1, 1, 0, 5), NIKON)
        avant = f.read_bytes()
        dl.copier_datee(f, g, ts(2026, 7, 14, 9, 30) - ts(2000, 1, 1, 0, 5))
        self.assertEqual(f.read_bytes(), avant)
        self.assertEqual(datetime.fromtimestamp(analyse.lire_exif(str(g))["date"]), datetime(2026, 7, 14, 9, 30))
        apres = g.read_bytes()
        self.assertEqual(len(avant), len(apres))
        i = avant.index(b"\xff\xdb")  # tout ce qui suit l'EXIF (tables et image) est identique
        self.assertEqual(avant[i:], apres[i:])

    def test_corrections_du_premier_tri(self):
        a, b = Path(TMP.name) / "apercus", Path(TMP.name) / "final"
        for d in (a, b):
            d.mkdir()
        dl.sauver_corrections(a, {"decalages": {"x": 5, "y": 5, "jetee": 5}, "lieux": {}, "ignorees": ["x"], "coupes": []})
        dl.sauver_corrections(b, {"decalages": {"y": 9}, "lieux": {}, "ignorees": [], "coupes": []})
        dl.reprendre_corrections(a, b, {"x", "y"})
        self.assertEqual(dl.lire_corrections(b), {"decalages": {"x": 5, "y": 9}, "lieux": {}, "ignorees": ["x"], "coupes": []})

    def test_position_takeout(self):
        class E:
            def __init__(self, d): self.d = d
            def ouvrir(self): return io.BytesIO(json.dumps(self.d).encode())
        t = {"photoTakenTime": {"timestamp": "5"}}
        self.assertEqual(takeout._lire_fiche(E(dict(t, geoDataExif={"latitude": 0.0, "longitude": 0.0},
                                                    geoData={"latitude": 45.5, "longitude": 6.5})))["lieu"], [45.5, 6.5])
        self.assertNotIn("lieu", takeout._lire_fiche(E(t)))


class SortieComplete(unittest.TestCase):
    """Nikon à l'an 2000 + téléphone à l'heure, mêmes paysages : recalage, export, carte, réanalyse."""

    def test_de_bout_en_bout(self):
        d = Path(TMP.name) / "Écrins"
        d.mkdir()
        vrai, zero = ts(2026, 7, 14, 9, 0), ts(2000, 1, 1, 0, 3)
        for k in range(6):
            im = scene(100 + k)
            ecrire(d / f"DSC_{k + 1:04d}.JPG", im, zero + k * 1200, NIKON)
            if k in (1, 4):  # même vue, cadrée et exposée autrement, 40 s plus tard
                M = cv2.getRotationMatrix2D((800, 533), 3, 0.8)
                im = np.clip(cv2.warpAffine(im, M, (1600, 1067)) * 0.8 + 15, 0, 255).astype(np.uint8)
            else:
                im = scene(200 + k)
            ecrire(d / f"PXL_2026_{k}.jpg", im, vrai + k * 1200 + 40, TEL, gps=[44.9 + k / 500, 6.4])
        originaux = {f.name: f.read_bytes() for f in d.iterdir()}
        analyse.lancer(d, d / "_TRI", 2, utiliser_ia=False, progres=lambda *a: None)
        appli = serveur.Appli()
        appli.ajouter_biblio(d)
        sid = serveur.sid_de(d)
        s = appli.session(sid, prechauffer=False)
        self.assertIsNone(s.examiner_dates())
        dl.lire_album(s.sortie, s.analyse["photos"])
        x, = [x for x in s.examiner_dates()["series"] if x["alertes"]]
        self.assertEqual(len(x["photos"]), 6)
        self.assertAlmostEqual(dl.luminance(s.photos["DSC_0001"]), 15, delta=0.2)  # réglages bien lus dans le fichier
        self.assertTrue(dl.verifier_decalage([s.photos[i] for i in x["photos"]], vrai - zero - 8 * 3600, vrai + 1e7)["alertes"])
        self.assertEqual(len([p for p in appli.carte()["sans"]]), 6)  # date douteuse : aucun lieu inventé

        r = dl.rapprocher([s.photos[i] for i in x["photos"]], appli.reperes(s, x["photos"]), s.sortie / "miniatures")
        self.assertTrue(r["sur"])
        self.assertLess(abs(r["decalage"] - (vrai - zero)), 60)
        for i in s.decisions:
            s.decisions[i] = "meilleure"
        s.sauver_decisions()
        s.corriger(x["photos"], decalage=r["decalage"])
        e = s.examiner_dates()
        self.assertEqual([bool(y["alertes"]) for y in e["series"]], [False, False])
        self.assertEqual(sorted(i for m in s.analyse["moments"] for i in m), sorted(s.photos))

        c = appli.carte()
        est = {p["id"]: p for p in c["photos"] if p["q"] == "estime"}
        self.assertEqual(len(est), 6)
        self.assertLess(dl.distance_m(est["DSC_0003"]["l"], [44.904, 6.4]), 60)
        s.corriger(lieux={"DSC_0003": est["DSC_0003"]["l"]})

        f = s.fichier_ameliore("DSC_0003")  # version IA faite avant un nouveau recalage : date tenue à jour
        f.parent.mkdir()
        ecrire(f, scene(5), zero, NIKON)
        pixels = np.asarray(Image.open(f))
        s.corriger(["DSC_0003"], decalage=r["decalage"])
        self.assertTrue(np.array_equal(pixels, np.asarray(Image.open(f))))
        self.assertEqual(int(analyse.lire_exif(str(f))["date"]), int(s.photos["DSC_0003"]["date"]))

        s._exporter()
        self.assertEqual(s.export["etat"], "termine", s.export["message"])
        ex = s.sortie / "export"
        for dos in ("meilleures", "a_envoyer_google_photos"):
            self.assertEqual(datetime.fromtimestamp(analyse.lire_exif(str(ex / dos / "DSC_0003.JPG"))["date"]).year, 2026)
        lieu = dl.lire_infos(ex / "meilleures" / "DSC_0003_retouche.jpg")["gps"]
        self.assertLess(dl.distance_m(lieu, est["DSC_0003"]["l"]), 2)
        self.assertIsNone(dl.lire_infos(ex / "instagram" / "DSC_0003.jpg")["gps"])
        self.assertEqual(originaux, {f.name: f.read_bytes() for f in d.iterdir() if f.is_file()})

        appli._analyser_dossier(d)  # une réanalyse garde les corrections
        s = appli.session(sid, prechauffer=False)
        self.assertEqual(datetime.fromtimestamp(s.photos["DSC_0001"]["date"]).year, 2026)
        s.corriger(x["photos"], decalage=0)
        self.assertEqual(s.photos["DSC_0001"]["date"], zero)


if __name__ == "__main__":
    unittest.main()
