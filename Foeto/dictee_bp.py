"""Dictée des PWA : relais vers Litanicus, le service de dictée du P620 (Litanicus/app.py, setting dictee_url).

Le clip part au service (source pwa, ref = n° de dossier, module, champ) ; le texte Whisper revient tout de
suite pour le champ, sans ⟨⟩ (ils sont pour Rémi, pas pour la salle). Omni écoute ensuite côté service ;
clip et deux écoutes restent dans dictees.db pour la passe de nuit.
"""
import requests
from flask import Blueprint, jsonify, request

import db
from auth_bp import make_before_request

dictee_bp = Blueprint("dictee", __name__, url_prefix="/dictee")
dictee_bp.before_request(make_before_request(api_prefix="/dictee/api/", check_mutations=True,
                                             redirect_on_unauth=False))


def _url():
    return db.get_setting("dictee_url", "http://127.0.0.1:5092")


@dictee_bp.route("/api/clip", methods=["POST"])
def clip():
    f, audio = request.form, request.files.get("audio")
    if not f.get("dossier") or audio is None:
        return jsonify({"error": "dossier et audio requis"}), 400
    try:
        r = requests.post(f"{_url()}/clip", timeout=90,
                          data={"source": "pwa", "ref": f["dossier"].strip(), "module": f.get("module", ""),
                                "champ": f.get("champ", ""), "attendre": "whisper"},
                          files={"audio": (audio.filename or "clip.webm", audio.read(), audio.mimetype)})
    except requests.RequestException as e:
        return jsonify({"error": f"service de dictée indisponible : {e}"}), 503
    try:
        d = r.json()
    except ValueError:
        return jsonify({"error": "réponse invalide du service de dictée"}), 502
    if not r.ok:
        return jsonify(d), r.status_code
    return jsonify({"id": d["id"], "texte": d.get("texte_whisper") or "", "etat": d["etat"]})


@dictee_bp.route("/api/reveil", methods=["POST"])
def reveil():
    """Un formulaire à dictée s'ouvre : Omni se charge avant le premier clip (veille 45 min).
    service = false si Litanicus ne répond pas : la PWA n'affiche alors pas ses boutons 🎙."""
    try:
        return jsonify(requests.post(f"{_url()}/reveil", timeout=5).json())
    except (requests.RequestException, ValueError) as e:
        return jsonify({"reveil": False, "service": False, "error": str(e)})
