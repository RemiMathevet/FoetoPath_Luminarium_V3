from utils.file_ops import list_slides_in, photo_label


def test_dossier_dcm_est_une_lame(tmp_path):
    (tmp_path / "25P1234_1_1.mrxs").write_bytes(b"")
    (tmp_path / "25P1234_2_1").mkdir()
    (tmp_path / "25P1234_2_1" / "DCM_0.dcm").write_bytes(b"")
    (tmp_path / "superpixels").mkdir()          # dossier sans .dcm : ignoré
    slides = {s["name"]: s for s in list_slides_in(str(tmp_path))}
    assert set(slides) == {"25P1234_1_1", "25P1234_2_1"}
    assert slides["25P1234_2_1"]["path"] == str(tmp_path / "25P1234_2_1")
    assert slides["25P1234_2_1"]["extension"] == ".dcm"


def test_libelle_des_cliches_de_tranche():
    assert photo_label("neuropath_tranche_hg_12_2") == "Tranche HG 12 (2)"
    assert photo_label("neuropath_p_tranches_hd") != "Tranche HD"   # clé du Monolithe, laissée telle quelle
