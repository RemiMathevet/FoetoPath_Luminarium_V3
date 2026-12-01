"""Chiffrement SQLCipher facultatif (FOETOPATH_DB_KEY).

Le module (sqlite3 ou sqlcipher3) se choisit à l'import de db_core / database :
le cas chiffré tourne donc dans un sous-processus qui démarre avec la clé.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

FOETO = Path(__file__).resolve().parents[1]
LUMI = FOETO.parent / "Lumi"

SCRIPT = r'''
import sqlite3 as stdlib, sys
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import db_core, database

clair, chiffree = sys.argv[3] + "/clair.db", sys.argv[3] + "/chiffree.db"
with stdlib.connect(clair) as c:
    c.execute("CREATE TABLE cases (numero_dossier TEXT)")
    c.execute("INSERT INTO cases VALUES ('26P0123')")
db_core.chiffrer_copie(clair, chiffree)
assert b"26P0123" not in open(chiffree, "rb").read()

# Avec la clé : lisible par le hub (Row compris) comme par le viewer.
row = db_core.open_db(chiffree).execute("SELECT * FROM cases").fetchone()
assert dict(row) == {"numero_dossier": "26P0123"}
assert database.connect(chiffree).execute("SELECT count(*) FROM cases").fetchone()[0] == 1

# Sans la clé : illisible, et l'erreur est bien du type que le code attrape
# (`except sqlite3.DatabaseError` avec le sqlite3 de db_core).
for ouvrir in (stdlib.connect, db_core.sqlite3.connect):
    try:
        ouvrir(chiffree).execute("SELECT * FROM cases")
    except (stdlib.DatabaseError, db_core.sqlite3.DatabaseError):
        continue
    raise SystemExit("base lisible sans clé")

# Une base en clair (terminologie) s'ouvre toujours, sans clé.
assert db_core.sqlite3.connect(clair).execute("SELECT count(*) FROM cases").fetchone()[0] == 1
print("ok")
'''


@pytest.mark.skipif(bool(os.environ.get("FOETOPATH_DB_KEY")), reason="suite lancée avec une clé")
def test_sans_cle_rien_ne_change():
    import sqlite3
    import db_core
    assert not db_core.DB_KEY and db_core.sqlite3 is sqlite3


def test_avec_cle_bout_en_bout(tmp_path):
    pytest.importorskip("sqlcipher3")
    env = {**os.environ, "FOETOPATH_DB_KEY": "ab" * 32}
    r = subprocess.run([sys.executable, "-c", SCRIPT, str(FOETO), str(LUMI), str(tmp_path)],
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr


def test_cle_mal_formee_refusee():
    env = {**os.environ, "FOETOPATH_DB_KEY": "phrase de passe"}
    r = subprocess.run([sys.executable, "-c", "import db_core"], cwd=FOETO,
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and "64 caractères" in r.stderr
