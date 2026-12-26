"""Litanicus — service de dictée : un seul point d'entrée pour toutes nos dictées (viewer, PWA, imports Monolithe).

Un clip déposé (POST /clip) est rangé sur disque et dans dictees.db, puis écouté deux fois, en file :
Whisper large-v3-turbo (CPU, ~6 s fixes) puis Qwen3-Omni (omni-dictee.service, ~0,45 × la durée à chaud).
Accord = texte tel quel ; divergence = ⟨whisper / omni⟩, départagée par les CR placenta (arbitrage_cr.py, s'il est présent)
quand les deux versions se ressemblent à l'oreille. Jamais de correction automatique : c'est Rémi qui tranche.

La file vit dans la base : un clip déposé pendant un arrêt est repris au démarrage. Le service ne fait que
transcrire ; le sens du texte (note de lame, label, champ macro) reste chez l'appelant.

    .venv/bin/python app.py [--port 5092]   # 127.0.0.1 seulement : le hub et le viewer le relaient
    .venv/bin/python test_service.py        # contrôle (base et dossier temporaires)
Son propre venv (.venv, requirements.txt) : à l'abri des mises à jour du venv commun.
Absent ou arrêté, les appelants cachent leurs boutons de dictée et gardent les clips pour plus tard.
"""
from __future__ import annotations

import argparse
import base64
import difflib
import io
import json
import os
import queue
import re
import threading
import time
import urllib.request
import wave
from datetime import datetime
from pathlib import Path

import numpy as np
from flask import Flask, jsonify, request

try:
    from arbitrage_cr import arbitrer   # départage par les CR du service : privé, absent du miroir public
except ImportError:
    def arbitrer(note: str) -> str:     # sans corpus de CR, les divergences restent ⟨whisper / omni⟩
        return note

DB_PATH = os.environ.get("DICTEE_DB", "/media/SSDsamsung/db/dictees.db")
DICTEE_DIR = Path(os.environ.get("DICTEE_DIR", "/media/SSDsamsung/db/dictees"))
OMNI_URL = os.environ.get("OMNI_URL", "http://127.0.0.1:8083")
WHISPER = os.environ.get("DICTEE_WHISPER", "large-v3-turbo")   # nom Hugging Face ou dossier du modèle (release Windows)
FILS = int(os.environ.get("DICTEE_FILS", min(16, os.cpu_count() or 4)))
# ponytail: un vocabulaire pour tout le service ; par clip (curetage, fœtus) si les appelants envoient le domaine
VOCABULAIRE = os.environ.get("DICTEE_VOCABULAIRE", "pathologie placentaire")
SOURCES = ("lumi", "pwa", "monolithe")
REF_OK = re.compile(r"[\w.-]{1,80}")      # lame ou n° de dossier : sert de nom de dossier sur disque

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024


# Chiffrement SQLCipher facultatif de dictees.db (n° de dossier + texte dicté), même
# logique que Foeto/db_core.py : sans FOETOPATH_DB_KEY, sqlite3 de la stdlib.
DB_KEY = os.environ.get("FOETOPATH_DB_KEY", "")
if DB_KEY:
    if not re.fullmatch(r"[0-9a-fA-F]{64}", DB_KEY):
        raise ValueError("FOETOPATH_DB_KEY : 64 caractères hexadécimaux attendus")
    from sqlcipher3 import dbapi2 as sqlite3
else:
    import sqlite3


def _db():
    con = sqlite3.connect(DB_PATH, timeout=10)
    if DB_KEY:
        con.execute(f"PRAGMA key = \"x'{DB_KEY}'\"")
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with _db() as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("""CREATE TABLE IF NOT EXISTS clips (
            id INTEGER PRIMARY KEY,
            source TEXT NOT NULL,            -- lumi | pwa | monolithe
            ref TEXT NOT NULL,               -- lame (slide_id) ou n° de dossier
            module TEXT, champ TEXT,         -- où l'appelant range le texte
            ext_id TEXT UNIQUE,              -- id du clip chez l'appelant : un import rejoué ne retranscrit pas
            audio_path TEXT NOT NULL,
            created_at TEXT NOT NULL,
            texte_whisper TEXT, texte_omni TEXT, fusion TEXT,
            etat TEXT NOT NULL DEFAULT 'attente'   -- attente → omni → fini (erreur si l'audio est illisible)
        )""")
        con.execute("CREATE INDEX IF NOT EXISTS clips_ref ON clips(ref)")


def _ligne(cid):
    with _db() as con:
        r = con.execute("SELECT * FROM clips WHERE id=?", (cid,)).fetchone()
    return dict(r) if r else None


def _maj(cid, **champs):
    with _db() as con:
        con.execute(f"UPDATE clips SET {', '.join(k + '=?' for k in champs)} WHERE id=?", (*champs.values(), cid))


# ── Les deux écoutes ─────────────────────────────────────────────────────────
def _omni_transcrire(pcm):
    """Transcription Qwen3-Omni (audio seul, sans amorce) ; None si le service ne répond pas.
    Après 45 min sans requête il dort : /reveil le recharge, sinon le premier clip attend ~19 s."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes((pcm * 32767).astype(np.int16).tobytes())
    body = {"messages": [{"role": "user", "content": [
                {"type": "input_audio", "input_audio": {"data": base64.b64encode(buf.getvalue()).decode(), "format": "wav"}},
                {"type": "text", "text": "Transcris exactement ce qui est dit dans cet enregistrement, en français. "
                                         + (f"Vocabulaire de {VOCABULAIRE}. " if VOCABULAIRE else "")
                                         + "Réponds uniquement par la transcription."}]}],
            "temperature": 0, "max_tokens": 1024}
    try:
        req = urllib.request.Request(f"{OMNI_URL}/v1/chat/completions", json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        r = json.load(urllib.request.urlopen(req, timeout=60))
        return r["choices"][0]["message"]["content"].strip().strip("«»\"").strip() or None
    except Exception as e:
        print(f"[dictee] Omni indisponible : {e}", flush=True)
        return None


def _fusion_ecoutes(w, v):
    """Texte Whisper ; les passages où la 2e écoute entend autre chose deviennent ⟨whisper / omni⟩.
    Casse et ponctuation ignorées pour la comparaison."""
    if not v:
        return w
    wt, vt = w.split(), v.split()
    cle = lambda t: re.sub(r"[^\w'-]", "", t.lower())
    sm = difflib.SequenceMatcher(None, [cle(t) for t in wt], [cle(t) for t in vt], autojunk=False)
    ops = []   # un seul mot commun entre deux divergences (« Par en chyme ») : un seul bloc
    for op in sm.get_opcodes():
        if ops and op[0] != "equal" and len(ops) >= 2 and ops[-1][0] == "equal" \
                and ops[-1][2] - ops[-1][1] == 1 and ops[-2][0] != "equal":
            ops.pop(); prev = ops.pop()
            op = ("replace", prev[1], op[2], prev[3], op[4])
        ops.append(op)
    out = []
    for op, i1, i2, j1, j2 in ops:
        if op == "equal":
            out += wt[i1:i2]
        else:
            out.append(f"⟨{' '.join(wt[i1:i2]) or '∅'} / {' '.join(vt[j1:j2]) or '∅'}⟩")
    return " ".join(out)


# ponytail: un ouvrier par écoute ; Whisper du clip suivant peut chevaucher Omni du précédent
# (16 + 12 threads sur 24). Un pool par écoute si la charge le demande un jour.
_file_whisper, _file_omni = queue.Queue(), queue.Queue()
_fait = threading.Condition()     # réveille les appelants qui attendent une étape
_whisper = None


def _signaler():
    with _fait:
        _fait.notify_all()


def _ouvrier_whisper():
    global _whisper
    from faster_whisper import WhisperModel, decode_audio
    _whisper = WhisperModel(WHISPER, device="cpu", compute_type="int8", cpu_threads=FILS)
    while True:
        cid = _file_whisper.get()
        try:
            pcm = decode_audio(_ligne(cid)["audio_path"])
            # sans amorce : amorcé par les CR, Whisper recopiait l'amorce sur un clip (#12 du banc 27731f1)
            segs, _ = _whisper.transcribe(pcm, language="fr", beam_size=1, vad_filter=True)
            texte = " ".join(s.text.strip() for s in segs).strip()
            if texte:
                _maj(cid, texte_whisper=texte, etat="omni")
                _file_omni.put(cid)
            else:
                _maj(cid, texte_whisper="", fusion="", etat="fini")
        except Exception as e:
            print(f"[dictee] Whisper {cid} : {e}", flush=True)
            _maj(cid, etat="erreur")
        _signaler()


def _ouvrier_omni():
    from faster_whisper import decode_audio
    while True:
        cid = _file_omni.get()
        try:
            r = _ligne(cid)
            o = _omni_transcrire(decode_audio(r["audio_path"]))
            # ponytail: Omni absent = Whisper seul (texte_omni NULL), pas de nouvel essai ; la passe de nuit
            # pourra reprendre les texte_omni NULL si on y tient.
            _maj(cid, texte_omni=o, fusion=arbitrer(_fusion_ecoutes(r["texte_whisper"], o)) if o
                 else r["texte_whisper"], etat="fini")
        except Exception as e:
            print(f"[dictee] Omni {cid} : {e}", flush=True)
            _maj(cid, etat="erreur")
        _signaler()


def _attendre(cid, etape, delai):
    """Rend la ligne dès que l'étape est passée (whisper : texte Whisper prêt ; fini : 2e écoute faite)."""
    passe = {"whisper": ("omni", "fini", "erreur"), "fini": ("fini", "erreur")}.get(etape)
    fin = time.monotonic() + delai
    r = _ligne(cid)
    with _fait:
        while passe and r["etat"] not in passe and time.monotonic() < fin:
            _fait.wait(min(5, max(0.1, fin - time.monotonic())))
            r = _ligne(cid)
    return r


# ── Routes ───────────────────────────────────────────────────────────────────
@app.route("/clip", methods=["POST"])
def deposer():
    """Dépôt d'un clip. Champs : source, ref (requis), module, champ, ext_id, created_at ;
    attendre = whisper | fini pour une réponse synchrone (délai : 90 s)."""
    f = request.form
    source, ref, audio = f.get("source", ""), f.get("ref", ""), request.files.get("audio")
    if source not in SOURCES or not REF_OK.fullmatch(ref) or ref in (".", "..") or ".." in ref or audio is None:
        return jsonify({"error": f"source ({'|'.join(SOURCES)}), ref et audio requis"}), 400
    ext_id = f.get("ext_id") or None
    with _db() as con:
        deja = ext_id and con.execute("SELECT id FROM clips WHERE ext_id=?", (ext_id,)).fetchone()
    if deja:
        cid = deja["id"]
    else:
        now = datetime.now()
        ext = Path(audio.filename or "").suffix.lower()
        ext = ext if re.fullmatch(r"\.\w{2,5}", ext) else ".webm"
        d = DICTEE_DIR / ref
        d.mkdir(parents=True, exist_ok=True)
        chemin = d / f"{now.strftime('%Y%m%d_%H%M%S_%f')}{ext}"
        audio.save(chemin)
        with _db() as con:
            cid = con.execute(
                "INSERT INTO clips (source, ref, module, champ, ext_id, audio_path, created_at) VALUES (?,?,?,?,?,?,?)",
                (source, ref, f.get("module") or None, f.get("champ") or None, ext_id, str(chemin),
                 f.get("created_at") or now.isoformat())).lastrowid
        _file_whisper.put(cid)
    return jsonify(_attendre(cid, f.get("attendre", ""), 90))


@app.route("/clip/<int:cid>")
def lire(cid):
    if not _ligne(cid):
        return jsonify({"error": "clip inconnu"}), 404
    return jsonify(_attendre(cid, request.args.get("attendre", ""), min(request.args.get("delai", 90, type=float), 900)))


_dernier_reveil = [0.0]


@app.route("/reveil", methods=["POST"])
def reveil():
    """Une lame ou un formulaire s'ouvre : un token demandé à Omni, en tâche de fond, pour qu'il soit
    chargé avant la première dictée. Au plus un réveil toutes les 5 min : sa veille est de 45 min."""
    if time.monotonic() - _dernier_reveil[0] < 300:
        return jsonify({"reveil": False, "service": True})
    _dernier_reveil[0] = time.monotonic()
    corps = json.dumps({"messages": [{"role": "user", "content": "ok"}], "max_tokens": 1}).encode()

    def _ping():
        try:
            urllib.request.urlopen(urllib.request.Request(f"{OMNI_URL}/v1/chat/completions", corps,
                                                          {"Content-Type": "application/json"}), timeout=90).read()
        except Exception as e:
            print(f"[dictee] réveil Omni : {e}", flush=True)
    threading.Thread(target=_ping, daemon=True).start()
    return jsonify({"reveil": True, "service": True})


def demarrer():
    init_db()
    DICTEE_DIR.mkdir(parents=True, exist_ok=True)
    with _db() as con:   # la file vit dans la base : on reprend ce qu'un arrêt a laissé
        for r in con.execute("SELECT id, etat FROM clips WHERE etat IN ('attente','omni') ORDER BY id"):
            (_file_whisper if r["etat"] == "attente" else _file_omni).put(r["id"])
    threading.Thread(target=_ouvrier_whisper, daemon=True, name="whisper").start()
    threading.Thread(target=_ouvrier_omni, daemon=True, name="omni").start()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("DICTEE_PORT", 5092)))
    demarrer()
    app.run(host="127.0.0.1", port=ap.parse_args().port, threaded=True)
