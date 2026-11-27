"""
FoetoPath — Base des cas « divers » : curetages (gémellaires plus tard).

Règle (Rémi, 2026-11-27) : admin fœtus = fœtus entiers expulsés ;
tout ce qui est fragmentaire est un curetage, et vit ici.

DB indépendante (divers.db), même modèle que pediatrique_db.py :
divers_cases (une ligne par dossier) + divers_modules (un JSON par module).
Un module non rempli n'a pas de ligne.
"""

import logging
from pathlib import Path
from typing import Optional

from config import KNOWN_MODULES_DIVERS
from db_core import DatabaseManager, _now, _row_to_dict

log = logging.getLogger(__name__)

_mgr = DatabaseManager(
    db_name="divers.db",
    cases_table="divers_cases",
    modules_table="divers_modules",
)

KNOWN_MODULES = KNOWN_MODULES_DIVERS
TYPES_CAS = ("curetage", "gemellaire")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS divers_cases (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    numero_dossier    TEXT UNIQUE NOT NULL,
    type_cas          TEXT NOT NULL DEFAULT 'curetage'
                      CHECK(type_cas IN ('curetage', 'gemellaire')),
    type_prelevement  TEXT,               -- IMG, FCS, IVG, GEU, môle… (texte libre)
    terme_sa          INTEGER,
    terme_jours       INTEGER,
    indication_examen TEXT,
    statut            TEXT DEFAULT 'en_cours',
    assigned_to       TEXT DEFAULT '',
    notes             TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,
    created_by        TEXT DEFAULT '',
    modified_by       TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS divers_modules (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL REFERENCES divers_cases(id) ON DELETE CASCADE,
    module_name TEXT NOT NULL,
    data_json   TEXT NOT NULL DEFAULT '{}',
    updated_at  TEXT NOT NULL,
    modified_by TEXT DEFAULT '',
    UNIQUE(case_id, module_name)
);

CREATE INDEX IF NOT EXISTS idx_divers_type ON divers_cases(type_cas);
"""

_SCALARS = ("numero_dossier", "type_cas", "type_prelevement", "terme_sa", "terme_jours",
            "indication_examen", "statut", "assigned_to", "notes")


def init_db(base_dir: str | Path) -> Path:
    db_path = _mgr.set_path(base_dir)
    with _mgr.connect() as conn:
        conn.executescript(_SCHEMA)
    return db_path


def get_db_path() -> Path:
    return _mgr.get_db_path()


# ── Cas ─────────────────────────────────────────────────────────────────

def create_case(data: dict, user: str = "") -> int:
    if not data.get("numero_dossier"):
        raise ValueError("numero_dossier requis")
    vals = {k: data.get(k) for k in _SCALARS}
    vals["type_cas"] = vals["type_cas"] or "curetage"
    vals["statut"] = vals["statut"] or "en_cours"
    vals["assigned_to"] = vals["assigned_to"] or ""
    now = _now()
    user = user or data.get("created_by", "")
    vals.update(created_at=now, updated_at=now, created_by=user, modified_by=user)
    with _mgr.connect() as conn:
        cur = conn.execute(
            f"INSERT INTO divers_cases ({', '.join(vals)}) VALUES ({', '.join('?' * len(vals))})",
            list(vals.values()))
        return cur.lastrowid


def update_case(case_id: int, data: dict, user: str = "") -> bool:
    sets = {k: data[k] for k in _SCALARS if k in data}
    if not sets:
        return False
    sets["updated_at"] = _now()
    user = user or data.get("modified_by", "")
    if user:
        sets["modified_by"] = user
    with _mgr.connect() as conn:
        conn.execute(f"UPDATE divers_cases SET {', '.join(k + ' = ?' for k in sets)} WHERE id = ?",
                     [*sets.values(), case_id])
    return True


def get_case(case_id: int) -> Optional[dict]:
    return _mgr.get_case(case_id)


def get_case_by_numero(numero: str) -> Optional[dict]:
    return _mgr.get_case_by_numero(numero)


def list_cases(statut: str = None, search: str = None, type_cas: str = None) -> list[dict]:
    clauses, params = [], []
    if statut:
        clauses.append("statut = ?")
        params.append(statut)
    if type_cas:
        clauses.append("type_cas = ?")
        params.append(type_cas)
    if search:
        from services.lumi import clause_notes
        notes_sql, notes = clause_notes("numero_dossier", search)
        clauses.append("(numero_dossier LIKE ? OR indication_examen LIKE ?" + notes_sql + ")")
        params += [f"%{search}%"] * 2 + notes
    query = "SELECT * FROM divers_cases"
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    with _mgr.connect() as conn:
        return [_row_to_dict(r) for r in
                conn.execute(query + " ORDER BY updated_at DESC", params).fetchall()]


def delete_case(case_id: int) -> bool:
    return _mgr.delete_case(case_id)


# ── Modules (JSON) ──────────────────────────────────────────────────────

def save_module_data(case_id: int, module_name: str, data: dict, user: str = "") -> bool:
    return _mgr.save_module_data(case_id, module_name, data, user)


def get_module_data(case_id: int, module_name: str) -> Optional[dict]:
    return _mgr.get_module_data(case_id, module_name)


def get_all_modules(case_id: int) -> dict:
    return _mgr.get_all_modules(case_id)
