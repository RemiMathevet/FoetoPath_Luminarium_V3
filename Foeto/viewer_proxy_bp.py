"""
FoetoPath — Reverse proxy vers le viewer Luminarium local.

Monte sous /viewer/ — toutes les requêtes sont relayées vers
le viewer local (127.0.0.1:<viewer_port>).
Auth requise : le hub sert de point d'entrée unique.
"""

import logging

import requests as http_requests
from flask import Blueprint, Response, abort, jsonify, request, session, stream_with_context

import db
from auth_bp import login_required

log = logging.getLogger(__name__)

viewer_proxy_bp = Blueprint("viewer_proxy", __name__, url_prefix="/viewer")

VIEWER_LOCAL = "http://127.0.0.1"
TILE_TIMEOUT = 10
DEFAULT_TIMEOUT = 15
DICTEE_TIMEOUT = 95   # Whisper + Voxtral : 15-30 s par clip ; Cloudflare coupe à 100 s

HOP_BY_HOP = frozenset({
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade",
})

# En-têtes sensibles du hub à ne jamais transmettre au viewer local
STRIP_REQ_HEADERS = frozenset({"host", "cookie", "authorization"})

# Endpoints d'écriture côté Lumi interdits au rôle spectator (lecture seule)
LUMI_WRITE_ENDPOINTS = frozenset({
    "api/annotations/save",
    "api/annotations/macro/save",
    "api/slide/label-save",
    "api/slide/grille-save",
    "api/slide/grille-delete",
    "api/slide/organ-status",
    "api/slide/note-save",
    "api/slide/voice-note",
    "api/case/signalements",
})


def _viewer_base() -> str:
    raw_port = str(db.get_setting("viewer_port", "5080")).strip()
    try:
        port = int(raw_port)
        if not (1 <= port <= 65535):
            port = 5080
    except ValueError:
        port = 5080
    return f"{VIEWER_LOCAL}:{port}"


def _proxy(subpath: str):
    if ".." in subpath.split("/"):
        abort(400)
    if request.method == "POST" and session.get("user_role") == "spectator":
        if subpath.strip("/") in LUMI_WRITE_ENDPOINTS:
            return jsonify({"error": "Accès lecture seule"}), 403

    url = f"{_viewer_base()}/{subpath}"
    if request.query_string:
        url += f"?{request.query_string.decode()}"

    timeout = TILE_TIMEOUT if "/tile/" in subpath else \
        DICTEE_TIMEOUT if subpath.endswith("voice-note") else DEFAULT_TIMEOUT

    try:
        resp = http_requests.request(
            method=request.method,
            url=url,
            headers={k: v for k, v in request.headers if k.lower() not in STRIP_REQ_HEADERS},
            data=request.get_data(),
            stream=True,
            timeout=timeout,
        )
    except http_requests.RequestException as e:
        log.warning("Viewer proxy error: %s", e)
        abort(502)

    headers = {
        k: v for k, v in resp.headers.items()
        if k.lower() not in HOP_BY_HOP
    }

    return Response(
        stream_with_context(resp.iter_content(chunk_size=8192)),
        status=resp.status_code,
        headers=headers,
    )


@viewer_proxy_bp.route("/", defaults={"subpath": ""})
@viewer_proxy_bp.route("/<path:subpath>", methods=["GET", "POST"])
@login_required
def proxy_all(subpath):
    return _proxy(subpath)
