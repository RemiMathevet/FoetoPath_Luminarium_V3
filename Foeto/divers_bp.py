"""
FoetoPath — Blueprint Curetages (divers.db).

Page admin /divers/ + CRUD standard (crud_factory) + lames Lumi du dossier.
Admin fœtus = fœtus entiers expulsés ; tout ce qui est fragmentaire = curetage.
"""

import re

from flask import Blueprint, jsonify, render_template, session

import divers_db as ddb
from auth_bp import make_before_request
from config import KNOWN_MODULES_DIVERS
from crud_factory import register_crud_routes
from i18n import t

divers_bp = Blueprint("divers", __name__, template_folder="templates", url_prefix="/divers")

divers_bp.before_request(make_before_request(api_prefix="/divers/api/", check_mutations=True))


@divers_bp.route("/")
def admin_curetages():
    return render_template("admin_curetages.html")


def _signer(champ):
    def hook(data):
        if session.get("username"):
            data[champ] = session["username"]
    return hook


register_crud_routes(divers_bp, ddb, KNOWN_MODULES_DIVERS, hooks={
    "prepare_create": _signer("created_by"),
    "prepare_update": _signer("modified_by"),
    "list_kwargs": lambda req: {"type_cas": req.args.get("type_cas")},
})


def _lames(case_id):
    case = ddb.get_case(case_id)
    if not case:
        return None
    from services.lumi import get_slides_for_case
    return get_slides_for_case(case["numero_dossier"])


@divers_bp.route("/api/cases/<int:case_id>/lumi-slides")
def api_lumi_slides(case_id):
    data = _lames(case_id)
    if data is None:
        return jsonify({"error": t('errors.case_not_found')}), 404
    import db as foeto_db
    data["viewer_url"] = foeto_db.get_setting("viewer_url", "") or "/viewer"
    return jsonify(data)


_HEURE = re.compile(r"^\s*\[\d{1,2}:\d{2}\]\s*")
_DIVERGENCE = re.compile(r"⟨(.*?) / (.*?)⟩")


def texte_cr(slides):
    """Notes de lame (dictées) mises bout à bout pour le CR : sans [hh:mm] ni nom de lame,
    ⟨whisper / omni⟩ → omni. Une lame = un paragraphe, lames dans l'ordre bloc puis coupe."""
    def ordre(s):
        return [(0, int(x)) if x.isdigit() else (1, x) for x in s["nom_lame"].split("_")[1:]]
    paras = []
    for s in sorted(slides, key=ordre):
        lignes = (_DIVERGENCE.sub(lambda m: "" if m[2] == "∅" else m[2], _HEURE.sub("", l))
                  for l in (s.get("slide_note") or "").splitlines())
        p = " ".join(" ".join(l.split()) for l in lignes if l.strip())
        if p:
            paras.append(p)
    return "\n\n".join(paras)


@divers_bp.route("/api/cases/<int:case_id>/cr")
def api_cr(case_id):
    """Texte refait depuis les dictées + CR retouché enregistré (module cr), s'il existe."""
    data = _lames(case_id)
    if data is None:
        return jsonify({"error": t('errors.case_not_found')}), 404
    cr = ddb.get_all_modules(case_id).get("cr") or {}
    return jsonify({"texte": texte_cr(data["slides"]),
                    "enregistre": (cr.get("data") or {}).get("texte"),
                    "enregistre_le": cr.get("updated_at")})
