"""Dictées du Monolithe à l'import : transcription par le service (simulé), texte ajouté au bon champ,
comparaison des exports par id de clip."""
import base64

import pytest

import admin_monolithe_bp as M

CLIP = {"id": "26P0123|remarques_cordon|1", "champ": "remarques_cordon", "section": "cordon",
        "addedAt": "2026-11-26T10:00:00Z", "type": "audio/webm;codecs=opus", "bytes": 3,
        "data_base64": base64.b64encode(b"son").decode()}
LES = {**CLIP, "id": "26P0123|lesion_2|1", "champ": "lesion_2", "section": "tranches"}
DOC = {"dossier": "26P0123", "module": "macro_placenta",
       "sections": [{"id": "cordon", "champs": {"remarques_cordon": "Nœud vrai.", "cordon_longueur": 50}}],
       "lesions": [{"lesion": 2, "photo_key": "lesion_2", "description": None}],
       "dictees": [CLIP, LES]}


def test_transcrire_et_appliquer(monkeypatch):
    vus, lus = [], []

    class Rep:
        def __init__(self, j): self.j = j
        def raise_for_status(self): pass
        def json(self): return self.j

    def faux_post(url, data=None, files=None, timeout=None):
        vus.append((data, files["audio"]))
        return Rep({"id": len(vus), "etat": "attente"})

    def faux_get(url, params=None, timeout=None):   # la fusion prime ; Whisper seul si Omni absent
        lus.append((url, params))
        n = int(url.rsplit("/", 1)[1])
        return Rep({"texte_whisper": f" dicté {n} ", "fusion": f" dicté {n} " if n == 2 else None})
    monkeypatch.setattr(M.db, "get_setting", lambda k, d="": d)
    import requests
    monkeypatch.setattr(requests, "post", faux_post)
    monkeypatch.setattr(requests, "get", faux_get)

    textes = M._transcrire_dictees(DOC["dictees"], "26P0123", "macro_placenta")
    assert textes == {CLIP["id"]: "dicté 1", LES["id"]: "dicté 2"}
    data, (nom, son, type_) = vus[0]
    assert data["source"] == "monolithe" and data["ext_id"] == CLIP["id"] and "attendre" not in data
    assert len(vus) == 2 and lus[0][1]["attendre"] == "fini"           # tout déposé, puis attendu jusqu'au bout
    assert (nom, son, type_) == ("clip.webm", b"son", "audio/webm")

    dt = M._appliquer_dictees(DOC, textes)
    assert dt["sections"][0]["champs"]["remarques_cordon"] == "Nœud vrai. dicté 1"
    assert dt["lesions"][0]["description"] == "dicté 2"
    assert "dictees" not in dt and DOC["sections"][0]["champs"]["remarques_cordon"] == "Nœud vrai."   # copie
    assert M._appliquer_dictees(dt | {"dictees": [CLIP]}, textes) == dt          # déjà présent : pas de doublon
    macro, _ = M._placenta_pwa(dt, set())
    assert macro["cordon"]["remarques"] == "Nœud vrai. dicté 1"


def test_comparer_par_id():
    sans_son = {**DOC, "dictees": [{k: v for k, v in c.items() if k != "data_base64"} for c in DOC["dictees"]]}
    assert M.comparer(sans_son, DOC)["etat"] == "identique"         # base gardée sans le son = même export
    assert M.comparer({**DOC, "dictees": [CLIP]}, DOC)["etat"] == "avancee"   # une dictée de plus
    assert M.comparer(DOC, {**DOC, "dictees": [CLIP]})["dictees"]["retirees"] == [LES["id"]]


@pytest.fixture()
def bases(foetus_db_ready, placenta_db_ready, tmp_path):
    foetus_db_ready.set_setting("data_root", str(tmp_path / "cas"))
    foetus_db_ready.set_setting("dictee_url", "http://127.0.0.1:9")      # Litanicus absent : personne n'écoute
    return placenta_db_ready


def test_sans_litanicus_puis_rattrapage(bases, monkeypatch):
    import json as js
    from pathlib import Path
    pdb = bases
    doc = js.loads(js.dumps({**DOC, "dossier": "25P0001", "exported_at": "2026-11-26T10:00:00Z", "photos": []}))
    case_id, cree, _ = M.importer(doc, "25P0001", "macro_placenta", "t")     # importé malgré l'absence
    garde = pdb.get_module_data(case_id, "monolithe_macro_placenta")
    assert cree and "data_base64" not in js.dumps(garde)
    assert all(c["texte"] is None and Path(c["fichier"]).read_bytes() == b"son" for c in garde["dictees"])
    assert pdb.get_case(case_id)["cordon"]["remarques"] == "Nœud vrai."

    vus = []

    class Rep:
        def __init__(self, j): self.j = j
        def raise_for_status(self): pass
        def json(self): return self.j
    import requests
    monkeypatch.setattr(requests, "post", lambda url, data=None, files=None, timeout=None:
                        vus.append(data) or Rep({"id": len(vus)}))
    monkeypatch.setattr(requests, "get", lambda url, params=None, timeout=None:
                        Rep({"fusion": "dicté " + url.rsplit("/", 1)[1]}))
    pdb.update_case(case_id, {"cordon": {**pdb.get_case(case_id)["cordon"], "insertion": "centrale"}})  # retouche hub
    assert M.rattraper_dictees() == 2                                          # Litanicus revenu
    cas = pdb.get_case(case_id)
    assert cas["cordon"]["remarques"] == "Nœud vrai. dicté 1" and cas["cordon"]["insertion"] == "centrale"
    assert pdb.get_module_data(case_id, "macro_frais")["cordon"]["remarques"] == "Nœud vrai. dicté 1"
    assert pdb.get_module_data(case_id, "tranches_section")["lesions"][0]["description"] == "dicté 2"
    assert {d["ext_id"] for d in vus} == {CLIP["id"], LES["id"]}
    assert M.rattraper_dictees() == 0                                          # une fois chacun
