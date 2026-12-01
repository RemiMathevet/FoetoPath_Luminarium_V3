"""Curetages (divers.db) : base, routes CRUD, page admin."""

from db_core import sqlite3

import pytest


def test_db_crud(divers_db_ready):
    ddb = divers_db_ready
    cid = ddb.create_case({"numero_dossier": "25P0001", "terme_sa": 14}, user="remi")
    c = ddb.get_case(cid)
    assert (c["type_cas"], c["statut"], c["created_by"]) == ("curetage", "en_cours", "remi")
    ddb.save_module_data(cid, "clinique", {"lcc": "82"})
    assert ddb.get_all_modules(cid)["clinique"]["data"] == {"lcc": "82"}
    assert [x["id"] for x in ddb.list_cases(search="0001")] == [cid]
    assert ddb.list_cases(type_cas="gemellaire") == []
    with pytest.raises(sqlite3.IntegrityError):
        ddb.create_case({"numero_dossier": "25P1234", "type_cas": "foetus"})
    assert ddb.delete_case(cid) and ddb.get_all_modules(cid) == {}


def test_api_requires_login(client):
    assert client.get("/divers/api/cases").status_code == 401


def test_api_crud(admin_client):
    r = admin_client.post("/divers/api/cases", json={"numero_dossier": "25P5678", "terme_sa": 12})
    assert r.status_code == 201
    cid = r.get_json()["id"]
    r = admin_client.post("/divers/api/cases", json={"numero_dossier": "25P5678", "type_prelevement": "IMG"})
    assert r.get_json()["merged"] is True
    assert admin_client.put(f"/divers/api/cases/{cid}/modules/clinique", json={"bhcg": "0.69"}).status_code == 200
    assert admin_client.put(f"/divers/api/cases/{cid}/modules/inconnu", json={"x": 1}).status_code == 400
    c = admin_client.get(f"/divers/api/cases/{cid}").get_json()
    assert (c["terme_sa"], c["type_prelevement"], c["created_by"]) == (12, "IMG", "testadmin")
    assert c["modules"]["clinique"]["data"] == {"bhcg": "0.69"}
    assert admin_client.get("/divers/api/cases").get_json()["total"] == 1
    assert admin_client.get("/divers/api/cases/999/lumi-slides").status_code == 404


def test_spectator_cannot_write(spectator_client):
    assert spectator_client.post("/divers/api/cases", json={"numero_dossier": "X"}).status_code == 403


def test_page(admin_client):
    r = admin_client.get("/divers/")
    assert r.status_code == 200 and b"Admin Curetages" in r.data


def test_texte_cr():
    from divers_bp import texte_cr
    slides = [
        {"nom_lame": "26P1_10_1", "slide_note": "[09:56] Dixième."},
        {"nom_lame": "26P1_2_1", "slide_note": "[09:43] de peau ⟨∅ / particulière.⟩\n\n[09:44]  ⟨Cube / Tubes⟩ digestifs"},
        {"nom_lame": "26P1_3_1", "slide_note": None},
    ]
    assert texte_cr(slides) == "de peau particulière. Tubes digestifs\n\nDixième."
