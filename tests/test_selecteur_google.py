# -*- coding: utf-8 -*-
"""Import par le sélecteur Google Photos, contre un faux serveur Google."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

TMP = tempfile.TemporaryDirectory()
os.environ.setdefault("TRI_PHOTOS_DONNEES", str(Path(TMP.name) / "donnees"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cv2  # noqa: E402

import config_tri  # noqa: E402
import google_photos as gp  # noqa: E402
import serveur  # noqa: E402
from test_google_photos import jpeg, paysage  # noqa: E402

NEF = b"II*\0" + b"faux raw" * 50


class FauxGoogle(BaseHTTPRequestHandler):
    """sessions, mediaItems, jetons et fichiers, avec des liens qui changent à chaque liste."""

    def log_message(self, *a):
        pass

    def rep(self, code, corps, type_="application/json"):
        d = corps if isinstance(corps, bytes) else json.dumps(corps).encode()
        self.send_response(code)
        self.send_header("Content-Type", type_)
        self.send_header("Content-Length", str(len(d)))
        self.end_headers()
        self.wfile.write(d)

    def do_POST(self):
        s = self.server
        corps = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        if self.path == "/token":
            q = {k: v[0] for k, v in parse_qs(corps).items()}
            s.jetons.append(q)
            if s.expire:
                return self.rep(400, {"error": "invalid_grant"})
            s.acces = f"A{len(s.jetons)}"
            return self.rep(200, {"access_token": s.acces, "expires_in": 3600, "refresh_token": "R", "scope": gp.PORTEE})
        if self.path == "/revoke":
            return self.rep(200, {})
        s.n += 1
        self.rep(200, {"id": f"s{s.n}", "pickerUri": s.base + "/picker", "expireTime": "2027-01-07T10:00:00.123456789Z",
                       "pollingConfig": {"pollInterval": "0.1s", "timeoutIn": "600s"}})

    def do_GET(self):
        s, u = self.server, urlparse(self.path)
        if self.headers.get("Authorization") != f"Bearer {s.acces}":
            return self.rep(401, {"error": {"status": "UNAUTHENTICATED"}})
        if u.path.startswith("/v1/sessions/"):
            return self.rep(200, {"id": "x", "mediaItemsSet": s.pret})
        if u.path == "/v1/mediaItems":
            q = parse_qs(u.query)
            if q["sessionId"][0] in s.fermees:
                return self.rep(404, {"error": {"status": "NOT_FOUND"}})
            s.listes += 1
            debut = int(q.get("pageToken", ["0"])[0])
            r = {"mediaItems": [dict(e, mediaFile=dict(e["mediaFile"], baseUrl=f"{s.base}/f/{s.listes}/{e['id']}"))
                                for e in s.elements[debut:debut + 3]]}
            if debut + 3 < len(s.elements):
                r["nextPageToken"] = str(debut + 3)
            return self.rep(200, r)
        _, _, liste, reste = u.path.split("/", 3)
        gid, _, param = reste.partition("=")
        if int(liste) <= s.perimes:
            return self.rep(403, b"")
        s.demandes.append((gid, param))
        f = s.fichiers[gid]
        self.rep(200, f["d"] if param == "d" else f["w"], "image/jpeg")


def element(gid, nom, l=1600, h=1200, t="PHOTO", date="2026-07-14T10:00:00Z"):
    return {"id": gid, "type": t, "createTime": date, "mediaFile": {
        "mimeType": "video/mp4" if t == "VIDEO" else "image/jpeg", "filename": nom,
        "mediaFileMetadata": {"width": l, "height": h, "cameraMake": "NIKON", "cameraModel": "D"}}}


def reduire(im):
    return jpeg(cv2.resize(im, (1024, 768), interpolation=cv2.INTER_AREA), marque=None)


class Selecteur(unittest.TestCase):
    def setUp(self):
        s = self.s = ThreadingHTTPServer(("127.0.0.1", 0), FauxGoogle)
        s.base = f"http://127.0.0.1:{s.server_address[1]}"
        s.jetons, s.demandes, s.fermees, s.n, s.listes, s.perimes = [], [], set(), 0, 0, 0
        s.expire, s.pret, s.acces = False, True, ""
        i = [paysage(k) for k in range(40, 45)]
        s.elements = [element("a", "IMG_1.jpg"), element("b", "IMG_1.jpg", date="2026-07-15T10:00:00Z"),
                      element("c", "DSC_9.NEF"), element("d", "DSC_9.JPG"), element("e", "film.mp4", t="VIDEO"),
                      element("f", "SEUL.NEF", date="2026-07-16T10:00:00Z")]
        s.fichiers = {"a": {"d": jpeg(i[0]), "w": reduire(i[0])}, "b": {"d": reduire(i[1]), "w": reduire(i[1])},
                      "c": {"d": NEF, "w": reduire(i[2])}, "d": {"d": jpeg(i[2]), "w": reduire(i[2])},
                      "f": {"d": jpeg(i[3]), "w": reduire(i[3])}}
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        for k, v in (("_TEST", s.base), ("URL_API", s.base), ("URL_JETON", s.base + "/token"),
                     ("URL_REVOQUER", s.base + "/revoke")):
            p = mock.patch.object(gp, k, v)
            p.start()
            self.addCleanup(p.stop)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)
        config_tri.sauver_config_locale(dossier_import=self.d)
        self.c = gp.Compte()
        self.c.f_client, self.c.f_jeton = self.d / "client.json", self.d / "jeton.json"
        self.c.enregistrer_client('{"installed": {"client_id": "id", "client_secret": "sec"}}')

    def connecter(self):
        q = parse_qs(urlparse(self.c.url_connexion(8765)).query)
        self.c.terminer_connexion(q["state"][0], "code")
        return q

    def apercus(self, session="s1"):
        dossier = self.d / ("Été" + gp.SUFFIXE_APERCUS)
        return dossier, gp.importer_apercus(self.c, {"session": session, "expire": 2e9}, dossier, lambda *a: None)

    def test_connexion(self):
        with self.assertRaisesRegex(ValueError, "Application de bureau"):
            self.c.enregistrer_client('{"web": {"client_id": "x"}}')
        with self.assertRaises(ValueError):
            self.c.enregistrer_client("pas du json")
        self.c.url_connexion(8765)
        with self.assertRaisesRegex(ValueError, "plus valable"):
            self.c.terminer_connexion("faux", "code")
        q = self.connecter()
        import base64
        import hashlib
        verif = self.s.jetons[0]["code_verifier"]
        self.assertEqual(q["code_challenge"][0],
                         base64.urlsafe_b64encode(hashlib.sha256(verif.encode()).digest()).rstrip(b"=").decode())
        self.assertEqual(self.s.jetons[0]["redirect_uri"], "http://127.0.0.1:8765/google/retour")
        self.assertTrue(self.c.etat()["connecte"])
        self.c.acces, self.s.expire = "", True  # accès de test expiré après 7 jours
        with self.assertRaisesRegex(gp.Reconnexion, "reconnecte"):
            self.c.jeton()
        self.assertFalse(self.c.etat()["connecte"])

    def test_deux_tris(self):
        self.connecter()
        dossier, r = self.apercus()
        self.assertEqual((r["photos"], r["videos"], r["erreurs"]), (4, 1, []))
        self.assertEqual(sorted(f.name for f in dossier.iterdir() if f.is_file()),
                         ["DSC_9.jpg", "IMG_1.jpg", "IMG_1_2.jpg", "SEUL.jpg"])
        self.assertEqual({p for _g, p in self.s.demandes}, {"w2048-h2048"})  # aucun original téléchargé
        exif = gp.analyse.lire_exif(str(dossier / "SEUL.jpg"))
        self.assertEqual((exif["marque"], int(exif["date"])), ("NIKON", int(gp._date("2026-07-16T10:00:00Z"))))

        self.s.demandes.clear()
        statuts = {"IMG_1.jpg": "supprimer", "IMG_1_2.jpg": "garder", "DSC_9.jpg": "meilleure", "SEUL.jpg": "garder"}
        f = gp.telecharger_gardees(self.c, dossier, statuts, lambda *a: None)
        dest = f["dossier"]
        self.assertEqual(dest.name, "Été")
        self.assertEqual({g for g, _p in self.s.demandes}, {"b", "c", "d", "f"})  # pas la photo rejetée
        self.assertEqual({x.name for x in dest.iterdir() if x.is_file()},
                         {"IMG_1_2.jpg", "DSC_9.NEF", "DSC_9.JPG", "SEUL.jpg"})
        self.assertEqual((dest / "DSC_9.NEF").read_bytes(), NEF)
        self.assertEqual((f["raw_convertis"], f["reduites"], f["erreurs"]), (1, 1, []))
        self.assertEqual(f["decisions"], {"IMG_1_2": "garder", "DSC_9": "meilleure", "SEUL": "garder"})
        g = json.loads((dossier / "_TRI" / "google.json").read_text(encoding="utf-8"))
        self.assertEqual(g["DSC_9.jpg"]["noms"], "DSC_9.NEF + DSC_9.JPG")
        self.assertTrue(g["IMG_1.jpg"]["recherche"].endswith("/search/%22IMG_1.jpg%22"))

        self.s.demandes.clear()
        gp.telecharger_gardees(self.c, dossier, statuts, lambda *a: None)
        self.assertEqual(self.s.demandes, [])  # relance : rien n'est refait

    def test_liens_perimes_et_jeton_refuse(self):
        self.connecter()
        dossier, _ = self.apercus()
        self.s.perimes, self.s.acces = self.s.listes + 2, "autre"  # liens de la prochaine liste refusés, jeton aussi
        f = gp.telecharger_gardees(self.c, dossier, {"IMG_1.jpg": "garder"}, lambda *a: None)
        self.assertEqual((f["photos"], f["erreurs"]), (1, []))

    def test_selection_expiree_puis_refaite(self):
        self.connecter()
        dossier, _ = self.apercus()
        self.s.fermees.add("s1")
        statuts = {"IMG_1.jpg": "garder"}
        with self.assertRaisesRegex(gp.SelectionExpiree, "même nom"):
            gp.telecharger_gardees(self.c, dossier, statuts, lambda *a: None)
        self.s.demandes.clear()
        self.apercus("s2")
        self.assertEqual(self.s.demandes, [])  # versions réduites déjà là
        self.assertEqual(gp.telecharger_gardees(self.c, dossier, statuts, lambda *a: None)["photos"], 1)

    def test_appli(self):
        """Parcours complet par le serveur de l'appli."""
        self.connecter()
        with mock.patch.object(serveur.Appli, "_verifier_ia"), mock.patch("ia.disponible", return_value=False), \
                mock.patch.object(serveur, "ouvrir_dossier"):
            a = serveur.Appli()
            a.google = self.c
            web = ThreadingHTTPServer(("127.0.0.1", 0), serveur.creer_gestionnaire(a))
            threading.Thread(target=web.serve_forever, daemon=True).start()
            self.addCleanup(web.server_close)
            self.addCleanup(web.shutdown)
            base = f"http://127.0.0.1:{web.server_address[1]}"

            def req(chemin, corps=None):
                d = None if corps is None else json.dumps(corps).encode()
                with urllib.request.urlopen(urllib.request.Request(base + chemin, data=d), timeout=60) as r:
                    return json.loads(r.read())

            def attendre(fin):
                for _ in range(300):
                    e = req("/api/google")
                    self.assertNotEqual(e["tache"]["etat"], "erreur", e["tache"].get("message"))
                    if fin(e):
                        return e
                    time.sleep(0.1)
                self.fail(str(e))
            self.s.pret = False
            self.assertEqual(req("/api/google/choisir", {"nom": "Été"})["url"], self.s.base + "/picker/autoclose")
            self.assertEqual(req("/api/google")["attente"]["nom"], "Été")
            self.s.pret = True
            e = attendre(lambda e: e["tache"]["etat"] == "termine")
            al, = e["albums"]
            self.assertEqual((al["nom"], al["n"], al["final"]), ("Été", 4, None))
            sid = al["sid"]
            self.assertEqual(req(f"/s/{sid}/donnees")["google"], "premier_tri")
            with self.assertRaises(urllib.error.HTTPError) as err:
                req(f"/s/{sid}/exporter", {})
            err.exception.close()
            req(f"/s/{sid}/decision", {"ids": ["DSC_9", "IMG_1_2", "SEUL"], "statut": "garder"})
            req(f"/s/{sid}/decision", {"ids": ["IMG_1"], "statut": "supprimer"})
            sup, = [x for x in req("/api/suppressions") if x["sid"] == sid]
            self.assertEqual([(p["nom"], p["url"]) for p in sup["photos"]], [("IMG_1.jpg", "")])
            self.s.fichiers["c"]["d"] = self.s.fichiers["d"]["d"]  # RAW rendu en JPEG à côté du JPEG
            req("/api/google/telecharger", {"sid": sid})
            e = attendre(lambda e: e["tache"]["etat"] == "termine")
            self.assertIn("2 RAW", e["tache"]["message"])
            final = e["albums"][0]["final"]
            self.assertEqual(e["tache"]["sid"], final)
            s = a.session(final, prechauffer=False)
            s.decisions.update({i: "garder" for i in s.decisions}, IMG_1_2="meilleure")
            s._exporter()
            envoi = s.sortie / "export" / "a_envoyer_google_photos"
            self.assertEqual([f.name for f in envoi.iterdir()], ["IMG_1_2.jpg"])  # la retouche, aucun original
            self.assertIn("originaux y sont déjà", s.export["message"])


if __name__ == "__main__":
    unittest.main()
