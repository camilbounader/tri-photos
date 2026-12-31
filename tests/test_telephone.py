# -*- coding: utf-8 -*-
import subprocess
import sys
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent


class TestTelephone(unittest.TestCase):
    def test_liste_des_fichiers_a_jour(self):
        """Une liste périmée empêcherait les téléphones de recevoir la nouvelle version."""
        r = subprocess.run([sys.executable, str(RACINE / "outils" / "version_telephone.py"), "--verifier"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
