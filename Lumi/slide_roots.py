#!/usr/bin/env python3
"""Racines de stockage des lames — lues dans lames.db, qui est la source de vérité.

Un déplacement de tier (hot vers un autre disque) se fait en changeant la ligne
config de lames.db, pas en éditant les scripts.
"""
import os
from database import connect, sqlite3
from pathlib import Path

DB = Path(os.environ.get("LAMES_DB_PATH", "/media/SSDsamsung/db/lames.db"))

# ponytail: filets si lames.db est absent/illisible, pas une seconde source de vérité
FALLBACK_HOT = "/media/toshiba1/hot"
FALLBACK_COLD = "/media/toshiba2/cold_storage"


def _config(key: str, fallback: str) -> str:
    try:
        con = connect(f"file:{DB}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
        finally:
            con.close()
        return row[0] if row and row[0] else fallback
    except sqlite3.Error:
        return fallback


def hot_root() -> Path:
    return Path(os.environ.get("LAMES_HOT_DIR") or _config("hot_root", FALLBACK_HOT))


def cold_root() -> Path:
    return Path(os.environ.get("LAMES_COLD_DIR") or _config("cold_root", FALLBACK_COLD))


def slide_path(chemin: str, storage: str = "hot", cold_root_per_lame: str | None = None) -> Path:
    """Chemin absolu d'une lame depuis son `chemin` relatif et son tier."""
    if chemin.startswith("/"):
        return Path(chemin)
    if storage == "cold":
        root = Path(cold_root_per_lame) if cold_root_per_lame else cold_root()
    else:
        root = hot_root()
    return root / chemin


def demo():
    assert slide_path("/abs/x.mrxs") == Path("/abs/x.mrxs")
    assert slide_path("26P1/a.mrxs") == hot_root() / "26P1/a.mrxs"
    assert slide_path("26P1/a.mrxs", "cold") == cold_root() / "26P1/a.mrxs"
    assert slide_path("26P1/a.mrxs", "cold", "/media/toshiba2/autre") == Path("/media/toshiba2/autre/26P1/a.mrxs")
    os.environ["LAMES_HOT_DIR"] = "/tmp/override"
    assert hot_root() == Path("/tmp/override")
    del os.environ["LAMES_HOT_DIR"]
    print(f"OK  hot={hot_root()}  cold={cold_root()}")


if __name__ == "__main__":
    demo()
