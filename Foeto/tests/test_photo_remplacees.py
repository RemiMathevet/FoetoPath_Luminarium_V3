"""Une photo écrasée par la PWA part dans photos/remplacees/ ; un renvoi identique ne laisse rien."""
from pathlib import Path

from utils.file_ops import save_keeping_previous


def test_photo_remplacees(tmp_path):
    p = tmp_path / "DOSSIER_tranches_vue_ensemble.jpg"
    save_keeping_previous(p, lambda f: Path(f).write_bytes(b"original"))
    assert not (tmp_path / "remplacees").exists()

    save_keeping_previous(p, lambda f: Path(f).write_bytes(b"original"))  # renvoi du même cliché
    assert list((tmp_path / "remplacees").iterdir()) == []

    save_keeping_previous(p, lambda f: Path(f).write_bytes(b"autre placenta"))
    gardees = list((tmp_path / "remplacees").iterdir())
    assert p.read_bytes() == b"autre placenta"
    assert [g.read_bytes() for g in gardees] == [b"original"]

    def casse(f):
        raise OSError("disque plein")
    try:
        save_keeping_previous(p, casse)
    except OSError:
        pass
    assert p.read_bytes() == b"autre placenta"  # échec d'écriture : l'actuelle reste en place
    assert sorted(g.read_bytes() for g in (tmp_path / "remplacees").iterdir()) == [b"original"]
