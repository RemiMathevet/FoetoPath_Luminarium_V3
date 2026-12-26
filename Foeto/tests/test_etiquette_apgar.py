"""Étiquette patient (rubrique à part), Apgar du placenta, vignettes redressées."""
import io
import json

from PIL import Image


def _jpg(orientation=None):
    im, b = Image.effect_noise((120, 60), 80).convert("RGB"), io.BytesIO()   # > 1 Ko, sinon ignorée comme icône
    exif = Image.Exif()
    if orientation:
        exif[274] = orientation
    im.save(b, "JPEG", exif=exif)
    return b.getvalue()


def test_vignette_suit_l_orientation(tmp_path):
    from utils.file_ops import generate_thumbnail
    for orientation, attendu in ((None, (120, 60)), (6, (60, 120)), (8, (60, 120)), (3, (120, 60))):
        f = tmp_path / f"o{orientation}.jpg"
        f.write_bytes(_jpg(orientation=orientation))
        assert Image.open(io.BytesIO(generate_thumbnail(str(f)))).size == attendu


def _envoyer(client, url, module, data, *cles):
    r = client.post(url, data={"json_data": json.dumps(data), "dossier": "25P1234", "module": module,
                               **{f"photo_{k}": (io.BytesIO(_jpg()), f"{k}.jpg") for k in cles}},
                    content_type="multipart/form-data")
    assert r.status_code == 200, r.get_json()
    return r.get_json()["case_id"]


def test_etiquette_foetus_une_fois_en_dernier(admin_client, tmp_path):
    import db
    db.set_setting("data_root", str(tmp_path))
    for module, cle in (("macro_frais", "p_dos_gen"), ("macro_autopsie", "p_tsa")):
        cas = _envoyer(admin_client, "/admin/api/pwa/submit", module,
                       {"photos": [{"key": k, "label": k} for k in ("etiquette", cle)]}, "etiquette", cle)
    # cliché venu du Monolithe : <module>_etiquette, absent des JSON de la PWA
    (tmp_path / "Foetus/25P1234/photos/25P1234_autopsie_etiquette.jpg").write_bytes(_jpg())
    cats = admin_client.post("/admin/api/photos/list", json={"case_id": cas}).get_json()["categories"]
    assert set(cats) == {"externe", "autopsie", "etiquette"}
    assert len(cats["etiquette"]["photos"]) == 2
    assert len(cats["externe"]["photos"]) == len(cats["autopsie"]["photos"]) == 1
    cles = {p["key"] for p in admin_client.get("/admin/api/pwa/load?dossier=25P1234&module=macro_frais").get_json()["photos_on_disk"]}
    assert {"etiquette", "autopsie_etiquette"} <= cles


def test_placenta_etiquette_et_apgar(admin_client, tmp_path):
    import db
    import placenta_db as pdb
    db.set_setting("data_root", str(tmp_path))
    cas = _envoyer(admin_client, "/placenta/api/cases/submit", "macro_frais",
                   {"dossier": "25P1234", "type": "macro_frais", "foetus": {"apgar_1": 0, "apgar_5": 7, "apgar_10": None}},
                   "etiquette", "photo_choriale")
    foetus = pdb.get_module_data(cas, "macro_frais")["foetus"]
    assert (foetus["apgar_1"], foetus["apgar_5"], foetus["apgar_10"]) == (0, 7, None)
    assert {p["photo_key"]: p["label"] for p in pdb.get_photos(cas)}["etiquette"] == "Étiquette patient"


def test_apgar_du_monolithe():
    from admin_monolithe_bp import _placenta_pwa
    macro, _ = _placenta_pwa({"dossier": "25P1234", "sections": [{"champs": {"apgar_1": 0, "apgar_5": 9}}]}, {})
    assert (macro["foetus"]["apgar_1"], macro["foetus"]["apgar_5"], macro["foetus"]["apgar_10"]) == (0, 9, None)
