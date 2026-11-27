"""Import Monolithe : comparaison des exports et garde sur les numéros."""
import base64

import pytest

import admin_monolithe_bp as m


def _placenta(dossier="25P0001", masse=658, octets=100, exp="2026-10-09T06:00:00Z", plus=()):
    cles = ["etiquette", "photo_choriale", *plus]
    return {"module": "macro_placenta", "dossier": dossier, "exported_at": exp,
            "sections": [{"id": "paree", "champs": {"masse": masse}}],
            "photos": [{"key": k, "bytes": octets, "addedAt": f"{octets}"} for k in cles]}


def _lot(*docs):
    return [{"nom": nom, "dossier": d["dossier"], "module": d["module"],
             "exported_at": d["exported_at"], "contenu": d, "choix": choix} for nom, d, choix in docs]


def test_comparer():
    a = _placenta()
    assert m.comparer(a, _placenta(exp="2026-10-09T07:00:00Z"))["etat"] == "identique"
    assert m.comparer(a, _placenta(plus=["extra"]))["etat"] == "avancee"
    assert m.comparer(_placenta(masse=None), a)["etat"] == "avancee"
    assert m.comparer(a, _placenta(masse=None))["etat"] == "incomplet"
    assert m.comparer(a, _placenta(masse=0))["etat"] == "revision"      # 0 n'est pas un vide
    r = m.comparer(a, _placenta(masse=97, octets=200))
    assert r["etat"] == "autre_piece" and r["champs"][0]["apres"] == 97


@pytest.fixture()
def bases(foetus_db_ready, placenta_db_ready, tmp_path):
    foetus_db_ready.set_setting("data_root", str(tmp_path / "cas"))
    return placenta_db_ready


def test_examiner(bases):
    vieux, neuf = _placenta(masse=None), _placenta(exp="2026-10-09T07:00:00Z")
    # « x (1).json » trie avant « x.json » : c'est la date d'export qui décide
    r = m.examiner(_lot(("25P0001_macro_placenta (1).json", neuf, ""),
                        ("25P0001_macro_placenta.json", vieux, "")))
    assert [x["conseil"] for x in r] == ["importer", "ignorer"]
    assert r[0]["diff_lot"]["etat"] == "avancee"

    faux = _placenta(masse=97, octets=200, exp="2026-10-09T08:00:00Z")
    r = m.examiner(_lot(("25P0001_macro_placenta.json", neuf, ""), ("25P1234_macro_placenta.json", faux, "")))
    assert [x["conseil"] for x in r] == ["importer", "choisir"]
    assert r[1]["candidats"] == ["25P1234", "25P0001"]
    r = m.examiner(_lot(("25P0001_macro_placenta.json", neuf, ""), ("25P1234_macro_placenta.json", faux, "25P1234")))
    assert [(x["conseil"], x["dossier"]) for x in r] == [("importer", "25P0001"), ("importer", "25P1234")]

    r = m.examiner(_lot(("26P3RED_autopsie.json", {"module": "autopsie", "dossier": "26P3RED", "exported_at": "1"}, ""),
                        ("26P3_RED_radio.json", {"module": "radio", "dossier": "26P3_RED", "exported_at": "1"}, ""),
                        ("DUPONT_radio.json", {"module": "radio", "dossier": "DUPONT", "exported_at": "1"}, "")))
    assert [x["conseil"] for x in r] == ["choisir"] * 3


def _avec_octets(d, octets):
    for p in d["photos"]:
        p["data_base64"] = base64.b64encode(octets).decode()
    return d


def test_reimport_garde_le_precedent(bases, monkeypatch, tmp_path):
    import placenta_bp
    monkeypatch.setattr(placenta_bp, "signaler_veille_macro", lambda d: None)
    m.importer(_avec_octets(_placenta(), b"frais"), "25P0001", "macro_placenta", "t")
    r = m.examiner(_lot(("25P0001_macro_placenta.json", _placenta(masse=97, octets=200, exp="2026-10-10"), "")))
    assert r[0]["conseil"] == "choisir" and r[0]["diff_base"]["etat"] == "autre_piece"
    assert m.examiner(_lot(("25P0001_macro_placenta.json", _placenta(), "")))[0]["conseil"] == "ignorer"
    r = m.examiner(_lot(("25P0001_macro_placenta.json", _placenta(masse=1, exp="2026-01-01"), "")))
    assert r[0]["conseil"] == "choisir" and "plus ancien" in r[0]["alertes"][0]

    case_id, cree, _ = m.importer(_avec_octets(_placenta(masse=97, octets=200), b"fixe"),
                                  "25P0001", "macro_placenta", "t")
    assert not cree
    prec = bases.get_module_data(case_id, "monolithe_macro_placenta_precedents")
    assert prec[0]["sections"][0]["champs"]["masse"] == 658
    photos = tmp_path / "cas" / "Placentas" / "25P0001" / "photos"
    assert (photos / "25P0001_etiquette.jpg").read_bytes() == b"fixe"
    assert {p.read_bytes() for p in (photos / "remplacees").iterdir()} == {b"frais"}


def test_saisie_pwa_protegee(bases, monkeypatch):
    """Un export Monolithe sans lésion effaçait la lésion saisie dans la PWA."""
    import placenta_bp
    monkeypatch.setattr(placenta_bp, "signaler_veille_macro", lambda d: None)
    cid = bases.import_from_macro_frais_json({"dossier": "25P0001", "biometrie": {"masse_paree_g": 658}})
    tranches = {"lesions": [{"lesion": 1, "photo_key": "lesion_1", "cassette": "K4"}]}
    bases.save_module_data(cid, "tranches_section", tranches)
    r = m.examiner(_lot(("25P0001_macro_placenta.json", _placenta(), "")))[0]
    assert r["conseil"] == "choisir"
    assert [(c["avant"], c["apres"]) for c in r["pertes"] if "cassette" in c["champ"]] == [("K4", None)]
    m.importer(_placenta(), "25P0001", "macro_placenta", "t")       # importé malgré tout : rien n'est perdu
    assert bases.get_module_data(cid, "tranches_section_precedents") == [tranches]


def test_fusion_garde_le_precedent(bases):
    import db
    cid = db.create_case({"numero_dossier": "25P1234"})
    db.save_module_data(cid, "macro_frais", {"biometries": {"vt": 30}})
    m._fusionner(cid, "macro_frais", {"biometries": {"bip": 8}})
    assert db.get_module_data(cid, "macro_frais_precedents") is None        # ajout seul
    m._fusionner(cid, "macro_frais", {"biometries": {"vt": 31}})
    assert [p["biometries"] for p in db.get_module_data(cid, "macro_frais_precedents")] == [{"vt": 30, "bip": 8}]


def test_versions_remplacees_hors_cr(bases):
    import db
    cid = db.create_case({"numero_dossier": "25P5678"})
    for nom in ("macro_frais", "macro_frais_precedents"):
        db.save_module_data(cid, nom, {"x": 1})
    assert set(db.get_all_modules(cid)) == {"macro_frais"}
    pid = bases.create_case({"numero_dossier": "25P9012"})
    for nom in ("macro_frais", "macro_frais_precedents"):
        bases.save_module_data(pid, nom, {"x": 1})
    assert set(bases.get_all_modules(pid)) == {"macro_frais"}
