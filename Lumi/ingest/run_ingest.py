#!/usr/bin/env python3
"""
run_ingest.py — point d'entrée UNIQUE de la CHAÎNE JOUR (CPU) pour Lumi2.

Remplace les pipelines éparpillés (tmux_supervisor/omezarr, Lumi_v3/V4…).
Enchaîne 5 étapes vérifiées et idempotentes :

  1. ingest    : rsync --checksum SRC -> hot (flat), insère row storage='hot',
                 supprime la source APRÈS vérif. SKIP si nom_lame déjà en base.
  2. sort      : range les .mrxs flat en <cas>/ ET fixe lames.chemin.
  2b. ocr      : lames au nom atypique (« 06 », « DS_B08R_01S ») renommées d'après l'étiquette,
                 lames.nom_ocr = ancien nom (renommer_ocr.py).
  2c. d4v21    : source = sortie de la release D4V2.1 -> superpixels et heatmaps rangés à côté des lames
                 (importer_d4v21.py).
  3. integrity : check_mrxs_integrity sur les SEULES lames de ce passage -> table integrite + TSV.
  4. mask      : masque tissu (vignette sous-échantillonnée), mêmes lames -> GeoJSON + TSV.
  5. blur      : OPT-IN (--with-blur) seulement, mêmes lames. CPU lent (décode plein-format) ;
                 la netteté utile se dérive des embeddings la nuit.

La partie NUIT (chroma -> embeddings, GPU) est dans run_night.py, lancée par
cron à 22h — PAS ici.

Chemins via env (défauts = infra P620) :
  LAMES_DB_PATH    registre réel (jamais le stub 0-octet de Lames/)
  LAMES_HOT_DIR    SSD hot
  LAMES_MASK_DIR   sortie masques tissu GeoJSON
  LAMES_REPORTS_DIR  TSV integrite/blur

Usage :
    python run_ingest.py /media/mathevet/SSD_2024/Lames
    python run_ingest.py /media/mathevet/SSD_2024/Lames --dry-run   # ingest+sort seuls
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # Lumi/ : database.py
from database import connect, sqlite3  # noqa: E402  stdlib, ou SQLCipher si FOETOPATH_DB_KEY

HERE = Path(__file__).parent
HOT = Path(os.environ.get("LAMES_HOT_DIR", "/media/toshiba1/hot"))
DB = Path(os.environ.get("LAMES_DB_PATH", "/media/SSDsamsung/db/lames.db"))
# doit matcher MASKS_DIR d'embed_cron.py (masque nommé {nom_lame}.geojson)
MASK_DIR = Path(os.environ.get("LAMES_MASK_DIR", "/media/SSDsamsung/Lames/masks"))
REPORTS = Path(os.environ.get("LAMES_REPORTS_DIR", "/media/SSDsamsung/pipeline_reports"))


def run(cmd: list[str]) -> None:
    print(f"\n$ {' '.join(str(c) for c in cmd)}\n", flush=True)
    r = subprocess.run(cmd)
    if r.returncode != 0:
        sys.exit(f"[ABANDON] échec (code {r.returncode}) : {Path(cmd[1]).name}")


def vider(src: Path) -> None:
    """Boîte d'entrée vidée après chaque passage : ingest et importer_d4v21 DÉPLACENT, il ne reste que des
    dossiers vides et l'index de la release (_d4v21/lames.json|lames.db), supprimé quand plus rien n'y renvoie.
    Ce qui n'a pas été pris (lame déjà en base, nom non rattaché) reste en place."""
    d4 = src / "_d4v21"
    if d4.is_dir() and not any(f.is_file() for f in d4.rglob("*") if f.parent != d4):
        for f in ("lames.json", "lames.db"):
            (d4 / f).unlink(missing_ok=True)
    for d in sorted((p for p in src.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        if not any(d.iterdir()):
            d.rmdir()
    reste = sum(1 for p in src.rglob("*") if p.is_file())
    print(f"\n[vider] {src} : {reste} fichier(s) restant(s)" + (" — non pris, à regarder" if reste else ""))


def main() -> None:
    ap = argparse.ArgumentParser(description="Chaîne JOUR ingestion MRXS Lumi2.")
    ap.add_argument("src", type=Path, help="Dossier source des .mrxs")
    ap.add_argument("--dry-run", action="store_true",
                    help="ingest+sort en dry-run, saute integrity/mask")
    ap.add_argument("--with-blur", action="store_true",
                    help="ajoute le blur_detect CPU (lent, décode plein-format) — "
                         "off par défaut : la netteté se dérive des embeddings la nuit")
    args = ap.parse_args()

    if not args.src.is_dir():
        sys.exit(f"Source introuvable : {args.src}")

    py = sys.executable
    dry = ["--dry-run"] if args.dry_run else []
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    def ids():
        with connect(f"file:{DB}?mode=ro", uri=True) as c:
            return {i for (i,) in c.execute("SELECT id FROM lames")}
    avant = ids()

    # 1. SRC -> hot (flat), insert rows
    run([py, HERE / "ingest_mrxs.py", args.src, HOT, "--db", DB, *dry])

    # 2. hot flat -> hot/<cas>/, set chemin. input==output==hot : sort ne relit
    #    que les .mrxs au top-level, pas ceux déjà rangés.
    run([py, HERE / "sort_mrxs_by_case.py", HOT, HOT, "--db", DB, *dry])

    if args.dry_run:
        print("\n[OK] Dry-run terminé (integrity/blur/mask sautés).")
        return

    def nouvelles(col):
        with connect(f"file:{DB}?mode=ro", uri=True) as c:
            return [v for i, v in c.execute(f"SELECT id, {col} FROM lames WHERE chemin IS NOT NULL") if i not in avant]

    # 2b. noms atypiques de CE passage -> nom lu sur l'étiquette
    if nouvelles("nom_lame"):
        run([py, HERE / "renommer_ocr.py", *nouvelles("nom_lame")])

    # 2c. source = sortie de la release D4V2.1 : superpixels (spx90, spx500) et overlays déjà calculés
    #     au CHU, rangés à côté des lames sous leur nom en base
    if (args.src / "_d4v21").is_dir() and nouvelles("nom_lame"):
        run([py, HERE / "importer_d4v21.py", args.src, *nouvelles("nom_lame")])
    vider(args.src)

    # contrôle prospectif seulement (décision e8e404567ffa) : les lames ajoutées par CE passage
    chemins = [HOT / ch for ch in nouvelles("chemin")]
    if not chemins:
        print("\n[OK] Aucune lame nouvelle : intégrité et masque sautés.")
        return
    REPORTS.mkdir(parents=True, exist_ok=True)
    MASK_DIR.mkdir(parents=True, exist_ok=True)

    # 3. intégrité (récursif) -> table integrite + TSV
    run([py, HERE / "check_mrxs_integrity.py", *chemins, REPORTS / f"integrity_{ts}.tsv", "--db", DB])

    # 4. masque tissu (vignette sous-échantillonnée = rapide) -> GeoJSON + TSV
    run([py, HERE / "Preanalytique_integrite_mask.py", *chemins, MASK_DIR])

    # 5. blur CPU : opt-in seulement. Décode plein-format (lent). La netteté
    #    utile se dérive des patch-embeddings la nuit ; blur_detect reste un
    #    outil de diagnostic standalone.
    if args.with_blur:
        run([py, HERE / "blur_detect.py", HOT, "--db", DB, "--lames", *nouvelles("nom_lame")])

    print("\n[OK] Chaîne jour terminée. Nuit (chroma+embeddings) : run_night.py @22h.")


if __name__ == "__main__":
    main()
