# -*- coding: utf-8 -*-
"""
Met à jour la liste des fichiers de la version téléphone dans telephone/sw.js.

À lancer après chaque changement dans telephone/ : c'est ce qui déclenche la
mise à jour sur les téléphones. « --verifier » échoue si la liste est périmée.
"""

import hashlib
import json
import re
import sys
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent.parent / "telephone"


def main():
    sw = DOSSIER / "sw.js"
    liste = {f.relative_to(DOSSIER).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()[:16]
             for f in sorted(DOSSIER.rglob("*")) if f.is_file() and f.name not in ("sw.js", "LICENCES.txt")}
    avant = sw.read_text(encoding="utf-8")
    apres = re.sub(r"const FICHIERS = \{.*?\};", lambda _: "const FICHIERS = " + json.dumps(liste, indent=1) + ";",
                   avant, count=1, flags=re.S)
    if "--verifier" in sys.argv:
        sys.exit(0 if avant == apres else "telephone/sw.js est périmé : lance python3 outils/version_telephone.py")
    sw.write_text(apres, encoding="utf-8")
    print(len(liste), "fichiers")


if __name__ == "__main__":
    main()
