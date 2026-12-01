"""Recherche dans les notes de lame (dictées) depuis les listes du hub + tri des n° de dossier."""

import json
import shutil
from db_core import connect, sqlite3
import subprocess
from pathlib import Path

import pytest


@pytest.fixture()
def lames_notes(tmp_path, flask_app):
    import db
    p = tmp_path / "lames.db"
    con = connect(p)
    con.execute("CREATE TABLE slide_notes (slide_id TEXT PRIMARY KEY, note TEXT NOT NULL, updated_at TEXT)")
    con.executemany("INSERT INTO slide_notes VALUES (?, ?, '')", [
        ("24P0001_4_1", "[09:49] Clusters de neuroblastes ⟨médulaires. / médullaires.⟩"),
        ("25P5678_1_1", "[10:00] Villite chronique de bas grade"),
        ("25P9012_7_1", "[09:55] Décidue basale, MÉDULLAIRE ici pour le test"),
    ])
    con.commit(); con.close()
    db.set_setting("lumi_db_path", str(p))
    return p


def test_dossiers_par_notes(lames_notes):
    from services.lumi import dossiers_par_notes
    assert dossiers_par_notes("medullaire") == {"24P0001", "25P9012"}   # sans accent ni casse
    assert dossiers_par_notes("villite") == {"25P5678"}
    assert dossiers_par_notes("") == set() and dossiers_par_notes("absent") == set()


def test_listes_cherchent_dans_les_notes(admin_client, lames_notes, sample_foetus_case):
    assert admin_client.post("/admin/api/cases", json=sample_foetus_case).status_code in (200, 201)
    admin_client.post("/placenta/api/cases", json={"numero_dossier": "25P5678"})
    admin_client.post("/divers/api/cases", json={"numero_dossier": "25P9012"})
    nums = lambda url: [c["numero_dossier"] for c in admin_client.get(url).get_json()["cases"]]
    assert nums("/admin/api/cases?q=médullaire") == ["24P0001"]
    assert nums("/placenta/api/cases?q=villite") == ["25P5678"]
    assert nums("/divers/api/cases?q=medullaire") == ["25P9012"]
    assert nums("/divers/api/cases?q=villite") == []


def test_cr_enregistre(admin_client, lames_notes):
    cid = admin_client.post("/divers/api/cases", json={"numero_dossier": "25P9012"}).get_json()["id"]
    r = admin_client.get(f"/divers/api/cases/{cid}/cr").get_json()
    assert r["enregistre"] is None          # texte des dictées : testé par test_texte_cr (pas de table lames ici)
    admin_client.put(f"/divers/api/cases/{cid}/modules/cr", json={"texte": "CR retouché."})
    r = admin_client.get(f"/divers/api/cases/{cid}/cr").get_json()
    assert r["enregistre"] == "CR retouché." and r["enregistre_le"]


@pytest.mark.skipif(not shutil.which("node"), reason="node absent")
def test_tri_dossiers_js():
    js = Path(__file__).parent.parent / "static" / "js" / "tri_dossiers.js"
    code = (f"const t = require({json.dumps(str(js))});"
            "const c = ['99P1000','98P5000','99P999','XYZ','98P10001'].map(n => ({numero_dossier: n}));"
            "console.log(JSON.stringify([t.trierDossiers(c,'asc'), t.trierDossiers(c,'desc'), t.trierDossiers(c,'recent')]"
            ".map(l => l.map(x => x.numero_dossier))));")
    asc, desc, recent = json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout)
    assert asc == ["98P5000", "98P10001", "99P999", "99P1000", "XYZ"]
    assert desc == ["99P1000", "99P999", "98P10001", "98P5000", "XYZ"]
    assert recent == ["99P1000", "98P5000", "99P999", "XYZ", "98P10001"]
