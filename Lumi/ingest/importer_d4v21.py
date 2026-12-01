#!/usr/bin/env python3
"""Range à côté de chaque lame ingérée ce que la release D4V2.1 (Pipeline_D4V21_WSI) a déjà calculé.

Sortie de la release : <src>/<lame>/mirax/<lame>[_x28].mrxs, <src>/<lame>/heatmaps/<lame>__*.json,
<src>/_d4v21/superpixels/<lame>_sp<um>v<V>_<col>_<row>.geojson (spx90, spx500),
<src>/_d4v21/{gate,villos,sp_d4v2,sp_dims}/<lame>[._]* (caches de nuit_d4v21) et <src>/_d4v21/chroma/<lame>.json.
La release calcule sur la lame du scanner, donc sous son nom d'origine : renommés ici au nom de la lame en
base (suffixe _x28, renommage OCR -> lames.nom_ocr). Geojson et heatmaps vont dans <dossier de la lame>/
superpixels/ et heatmaps/ (là où le viewer les cherche), les caches dans D4V21_RACINE/<sous-dossier>/ et la
calibration dans D4V21_CHROMA/ (là où nuit_d4v21 les relit : --check <lame> ne refait que ce qui manque).
Coordonnées inchangées : une copie _x28 annonce toujours le niveau 0 d'origine.
Un fichier déjà présent n'est pas écrasé. La source est DÉPLACÉE : supprimée une fois la destination en
place (taille vérifiée), pour que la boîte d'entrée se vide à chaque ingestion.

    python importer_d4v21.py SRC nom_lame [nom_lame ...]
"""
from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # Lumi/ : database.py
from database import connect, sqlite3  # noqa: E402  stdlib, ou SQLCipher si FOETOPATH_DB_KEY

DB = Path(os.environ.get("LAMES_DB_PATH", "/media/SSDsamsung/db/lames.db"))
HOT = Path(os.environ.get("LAMES_HOT_DIR", "/media/toshiba1/hot"))   # comme run_ingest (pas de table config sous Windows)
RACINE = Path(os.environ.get("D4V21_RACINE", "/media/toshiba1/hot/_d4v21"))       # comme nuit_d4v21
CHROMA = Path(os.environ.get("D4V21_CHROMA", "/media/SSDsamsung/db/chroma_src"))
CACHES = ("gate", "villos", "sp_d4v2", "sp_dims")


def a_copier(src: Path, nom: str, orig: str, dossier: Path, racine: Path = RACINE, chroma: Path = CHROMA):
    """[(source, destination)] des sorties de la lame `nom` (nom d'origine `orig`)."""
    d4 = src / "_d4v21"
    for base in dict.fromkeys((orig, re.sub(r"_x\d+$", "", orig))):
        # « base_sp » / « base__ » / « base. » : 25P1234_1_1 ne ramasse pas 25P1234_1_10
        paires = [(f, dossier / "superpixels" / (nom + f.name[len(base):]))
                  for f in sorted((d4 / "superpixels").glob(f"{base}_sp*.geojson"))]
        paires += [(f, dossier / "heatmaps" / (nom + f.name[len(base):]))
                   for f in sorted((src / base / "heatmaps").glob(f"{base}__*.json"))]
        paires += [(f, racine / sous / (nom + f.name[len(base):]))
                   for sous in CACHES for motif in (f"{base}.*", f"{base}_*")
                   for f in sorted((d4 / sous).glob(motif))]
        paires += [(f, chroma / (nom + ".json")) for f in (d4 / "chroma" / f"{base}.json",) if f.exists()]
        if paires:
            return paires
    return []


def ranger(f: Path, d: Path) -> bool:
    """Copie f -> d si d manque, puis supprime f quand d est en place. True si copié."""
    copie = not d.exists()
    if copie:
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, d)
    if not copie or d.stat().st_size == f.stat().st_size:
        if copie and hasattr(os, "sync"):
            os.sync()                    # la copie sur disque avant d'effacer la source (comme ingest_mrxs)
        f.unlink()
    return copie


def main(src: Path, noms: list[str]) -> None:
    with connect(f"file:{DB}?mode=ro", uri=True) as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(lames)")}
        ocr = "nom_ocr" if "nom_ocr" in cols else "NULL"
        rows = c.execute(f"SELECT nom_lame, chemin, {ocr} FROM lames WHERE chemin IS NOT NULL").fetchall()
    for nom, chemin, nom_ocr in rows:
        if nom not in noms:
            continue
        paires = a_copier(src, nom, nom_ocr or nom, (HOT / chemin).parent)
        n = sum(ranger(f, d) for f, d in paires)
        if paires:
            print(f"D4V2.1  {nom} : {n} fichiers importés ({len(paires) - n} déjà là)")


def _check():
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        src, dos, rac, chr_ = Path(t) / "src", Path(t) / "hot" / "25P1234", Path(t) / "rac", Path(t) / "chroma"
        for s in ("superpixels", "gate", "sp_dims", "chroma"):
            (src / "_d4v21" / s).mkdir(parents=True)
        (src / "25P1234_1_1" / "heatmaps").mkdir(parents=True)
        for n in ("25P1234_1_1_sp90v3_0_0", "25P1234_1_1_sp500v3_2_1", "25P1234_1_10_sp90v3_0_0"):
            (src / "_d4v21" / "superpixels" / f"{n}.geojson").touch()
        (src / "25P1234_1_1" / "heatmaps" / "25P1234_1_1__villos.json").touch()
        for n in ("gate/25P1234_1_1.npz", "gate/25P1234_1_1_tissu.npz", "gate/25P1234_1_10.npz",
                  "sp_dims/25P1234_1_1.part0of5.npz", "chroma/25P1234_1_1.json"):
            (src / "_d4v21" / n).touch()
        got = {d.relative_to(Path(t)).as_posix()
               for _, d in a_copier(src, "25P1234_1_1_x28", "25P1234_1_1_x28", dos, rac, chr_)}
        assert got == {"hot/25P1234/superpixels/25P1234_1_1_x28_sp90v3_0_0.geojson",
                       "hot/25P1234/superpixels/25P1234_1_1_x28_sp500v3_2_1.geojson",
                       "hot/25P1234/heatmaps/25P1234_1_1_x28__villos.json",
                       "rac/gate/25P1234_1_1_x28.npz", "rac/gate/25P1234_1_1_x28_tissu.npz",
                       "rac/sp_dims/25P1234_1_1_x28.part0of5.npz", "chroma/25P1234_1_1_x28.json"}, got
        # déplacement : source supprimée, destination existante jamais écrasée (mais source quand même vidée)
        f = src / "_d4v21" / "gate" / "25P1234_1_1.npz"
        d = rac / "gate" / "x.npz"
        assert ranger(f, d) and d.exists() and not f.exists()
        f.write_bytes(b"neuf")
        assert not ranger(f, d) and d.read_bytes() == b"" and not f.exists()
        # renommage OCR : nom d'origine « 06 » -> fichiers « 06_* » rangés sous le nouveau nom
        (src / "_d4v21" / "superpixels" / "06_sp90v3_0_0.geojson").touch()
        got = [d.name for _, d in a_copier(src, "25P1234_2_1", "06", dos, rac, chr_)]
        assert got == ["25P1234_2_1_sp90v3_0_0.geojson"], got
        assert a_copier(src, "25P1234_3_1", "25P1234_3_1", dos, rac, chr_) == []
    print("ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        _check()
    else:
        main(Path(sys.argv[1]), sys.argv[2:])
