"""Relais de dictée des PWA : auth, droits d'écriture, et ce qui part au service (sans service réel)."""
import io

import pytest

import dictee_bp as D


@pytest.fixture()
def envois(flask_app, monkeypatch):
    flask_app.register_blueprint(D.dictee_bp)
    vus = []

    class Rep:
        ok, status_code = True, 200
        def json(self):
            return {"id": 7, "texte_whisper": "Cordon sans particularité.", "etat": "omni"}

    def faux_post(url, data=None, files=None, timeout=None):
        vus.append((url, data, files["audio"][0]))
        return Rep()
    monkeypatch.setattr(D.requests, "post", faux_post)
    return vus


def clip(c, **champs):
    return c.post("/dictee/api/clip", data={"audio": (io.BytesIO(b"son"), "clip.webm"), **champs})


def test_relais(envois, client):
    assert clip(client, dossier="26P0123").status_code == 401                       # pas de session


def test_spectateur(envois, spectator_client):
    assert clip(spectator_client, dossier="26P0123").status_code == 403


def test_envoi(envois, user_client):
    assert clip(user_client).status_code == 400                                     # dossier requis
    r = clip(user_client, dossier=" 26P0123 ", module="macro_frais", champ="remarques_cordon")
    assert r.get_json() == {"id": 7, "texte": "Cordon sans particularité.", "etat": "omni"}
    url, data, nom = envois[-1]
    assert url.endswith("/clip") and nom == "clip.webm"
    assert data == {"source": "pwa", "ref": "26P0123", "module": "macro_frais",
                    "champ": "remarques_cordon", "attendre": "whisper"}
