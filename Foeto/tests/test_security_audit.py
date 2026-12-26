"""Tests de régression sécurité et fiabilité (audit FoetoPath Luminarium)."""

import io
import json
import sys
from pathlib import Path

import pyotp
import pytest


# ── 1. Enforcement 2FA (TOTP) sur tous les blueprints ───────────────────────

class TestTotpEnforcement:

    def test_2fa_blocks_blueprints_until_verified(self, flask_app, client):
        import auth_db
        import db as foetopath_db
        from pediatrique_bp import pediatrique_bp
        import pediatrique_db

        pediatrique_db.init_db(flask_app.config["DATA_DIR"])
        if "pediatrique" not in flask_app.blueprints:
            flask_app.register_blueprint(pediatrique_bp)

        foetopath_db.set_setting("totp_required", "1")
        uid = auth_db.create_user("totp_user", "secretpass", "admin")
        secret = auth_db.totp_generate_secret()
        auth_db.totp_enroll(uid, secret)

        # Étape 1 : login mot de passe uniquement
        resp = client.post("/auth/login", json={
            "username": "totp_user",
            "password": "secretpass",
        })
        assert resp.status_code == 200
        assert resp.get_json().get("totp_required") is True

        # Tant que le TOTP n'est pas validé, aucun blueprint API n'est accessible
        assert client.get("/admin/api/cases").status_code == 401
        assert client.get("/placenta/api/cases").status_code == 401
        assert client.get("/divers/api/cases").status_code == 401
        assert client.get("/pediatrique/api/cases").status_code == 401
        # Page HTML redirigée vers /auth/totp
        r_page = client.get("/admin/", follow_redirects=False)
        assert r_page.status_code == 302
        assert "/auth/totp" in r_page.headers["Location"]

        # Étape 2 : validation du code TOTP
        code = pyotp.TOTP(secret).now()
        resp2 = client.post("/auth/totp", json={"code": code})
        assert resp2.status_code == 200
        assert resp2.get_json().get("ok") is True

        # Désormais tous les blueprints sont accessibles
        assert client.get("/admin/api/cases").status_code == 200
        assert client.get("/placenta/api/cases").status_code == 200
        assert client.get("/divers/api/cases").status_code == 200

    def test_2fa_blocks_when_setup_incomplete(self, client):
        import auth_db
        import db as foetopath_db

        foetopath_db.set_setting("totp_required", "1")
        auth_db.create_user("no_setup_user", "secretpass", "user")

        resp = client.post("/auth/login", json={
            "username": "no_setup_user",
            "password": "secretpass",
        })
        assert resp.status_code == 200
        assert resp.get_json().get("totp_setup_required") is True

        assert client.get("/admin/api/cases").status_code == 401
        r_page = client.get("/admin/", follow_redirects=False)
        assert r_page.status_code == 302
        assert "/auth/totp/setup" in r_page.headers["Location"]

    def test_totp_verify_rate_limited(self, client):
        import auth_db
        import auth_bp
        import db as foetopath_db

        foetopath_db.set_setting("totp_required", "1")
        uid = auth_db.create_user("totp_rl_user", "secretpass", "user")
        secret = auth_db.totp_generate_secret()
        auth_db.totp_enroll(uid, secret)
        auth_bp.totp_limiter._records.clear()

        client.post("/auth/login", json={
            "username": "totp_rl_user",
            "password": "secretpass",
        })
        for _ in range(3):
            r = client.post("/auth/totp", json={"code": "000000"})
            assert r.status_code == 401

        r4 = client.post("/auth/totp", json={"code": "000000"})
        assert r4.status_code == 429
        assert "retry_after" in r4.get_json()
        auth_bp.totp_limiter._records.clear()

    @pytest.mark.parametrize("bad_next", [
        "//evil.example/phish",
        "/\\evil.example",
        "https://evil.example/x",
        "javascript:alert(1)",
    ])
    def test_open_redirect_blocked(self, client, bad_next):
        import auth_db
        import db as foetopath_db

        foetopath_db.set_setting("totp_required", "0")
        auth_db.create_user(f"redir_{abs(hash(bad_next)) % 100000}", "pass", "user")
        uname = f"redir_{abs(hash(bad_next)) % 100000}"
        resp = client.post("/auth/login", data={
            "username": uname,
            "password": "pass",
            "next": bad_next,
        }, follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers["Location"].endswith("/")


# ── 2. Path traversal (PWA, photos, import JSON, sync, feedback, Litanicus) ─

class TestPathTraversal:

    def test_admin_pwa_submit_rejects_traversal_dossier_and_module(self, user_client, tmp_path):
        import db
        db.set_setting("data_root", str(tmp_path))

        r1 = user_client.post("/admin/api/pwa/submit", data={
            "dossier": "../escape",
            "module": "macro_frais",
            "json_data": "{}",
        })
        assert r1.status_code == 400

        r2 = user_client.post("/admin/api/pwa/submit", data={
            "dossier": "25P0001",
            "module": "../../evil",
            "json_data": "{}",
        })
        assert r2.status_code == 400

    def test_admin_pwa_submit_ignores_traversal_photo_keys(self, user_client, tmp_path):
        import db
        db.set_setting("data_root", str(tmp_path))

        r = user_client.post("/admin/api/pwa/submit", data={
            "dossier": "25P1234",
            "module": "macro_frais",
            "json_data": "{}",
            "photo_../../escape": (io.BytesIO(b"\xff\xd8\xff\xd9"), "a.jpg"),
            "b64_../../escape2": "data:image/jpeg;base64,/9j/",
        }, content_type="multipart/form-data")
        assert r.status_code == 200
        assert r.get_json()["photos_saved"] == 0
        assert not (tmp_path / "Foetus" / "escape.jpg").exists()

    def test_placenta_pwa_submit_rejects_traversal_and_bad_filenames(self, user_client, tmp_path):
        import db
        db.set_setting("data_root", str(tmp_path))

        r1 = user_client.post("/placenta/api/cases/submit", data={
            "dossier": "../escape",
            "module": "macro_frais",
            "json_data": "{}",
        })
        assert r1.status_code == 400

        r2 = user_client.post("/placenta/api/cases/submit", data={
            "dossier": "25P5678",
            "module": "../evil",
            "json_data": "{}",
        })
        assert r2.status_code == 400

        # Fichier avec traversal dans filename + extension non image dans photo_*
        r3 = user_client.post("/placenta/api/cases/submit", data={
            "dossier": "25P5678",
            "module": "macro_frais",
            "json_data": json.dumps({"dossier": "25P5678"}),
            "photo_face": (io.BytesIO(b"print(1)"), "evil.py"),
            "photos": (io.BytesIO(b"\xff\xd8\xff\xd9"), "../../../escaped.jpg"),
        }, content_type="multipart/form-data")
        assert r3.status_code == 200
        # evil.py ignoré ; escaped.jpg est nettoyé en basename dans photos/ (pas hors dossier)
        assert not (tmp_path / "escaped.jpg").exists()
        assert not (tmp_path / "Placentas" / "escaped.jpg").exists()
        photos_dir = tmp_path / "Placentas" / "25P5678" / "photos"
        assert not list(photos_dir.glob("*.py"))

    def test_import_json_blocks_unconfigured_or_outside_data_root(self, admin_client, tmp_path):
        import db

        outside = tmp_path / "secret.json"
        outside.write_text('{"numero_dossier": "SECRET"}', encoding="utf-8")

        # Sans data_root configuré → 403
        db.set_setting("data_root", "")
        r1 = admin_client.post("/admin/api/import-json", json={"path": str(outside)})
        assert r1.status_code == 403

        # Avec data_root différent → 403
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        db.set_setting("data_root", str(allowed))
        r2 = admin_client.post("/admin/api/import-json", json={"path": str(outside)})
        assert r2.status_code == 403

    def test_photos_list_blocks_outside_data_root(self, admin_client, tmp_path):
        import db

        allowed = tmp_path / "allowed"
        outside = tmp_path / "outside"
        allowed.mkdir()
        outside.mkdir()
        db.set_setting("data_root", str(allowed))

        r = admin_client.post("/admin/api/photos/list", json={"path": str(outside)})
        assert r.status_code == 403

    def test_feedback_sanitizes_filename(self, flask_app, user_client, tmp_path, monkeypatch):
        import feedback_bp

        if "feedback" not in flask_app.blueprints:
            flask_app.register_blueprint(feedback_bp.feedback_bp)
        monkeypatch.setattr(feedback_bp, "FEEDBACK_DIR", str(tmp_path / "fb"))

        r = user_client.post("/api/feedback", json={
            "text": "test",
            "type": "../../escape",
            "page": "../admin",
            "name": "../../bob",
        })
        assert r.status_code == 200
        files = list((tmp_path / "fb").iterdir())
        assert len(files) == 1
        assert files[0].parent.resolve() == (tmp_path / "fb").resolve()

    def test_litanicus_rejects_dotdot_ref(self, tmp_path, monkeypatch):
        litanicus_dir = str(Path(__file__).resolve().parents[2] / "Litanicus")
        if litanicus_dir not in sys.path:
            sys.path.insert(0, litanicus_dir)
        import importlib.util
        spec = importlib.util.spec_from_file_location("litanicus_app", Path(litanicus_dir) / "app.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        monkeypatch.setattr(mod, "DB_PATH", str(tmp_path / "dictees.db"))
        monkeypatch.setattr(mod, "DICTEE_DIR", tmp_path / "clips")
        mod.init_db()
        c = mod.app.test_client()
        for bad_ref in ("..", ".", "a..b"):
            resp = c.post("/clip", data={
                "source": "pwa",
                "ref": bad_ref,
                "audio": (io.BytesIO(b"data"), "a.webm"),
            })
            assert resp.status_code == 400


# ── 3. Contrôles d'accès & anti-SSRF ────────────────────────────────────────

class TestAccessControlAndSSRF:

    def test_pediatrique_page_requires_login(self, flask_app, client):
        import pediatrique_db
        from pediatrique_bp import pediatrique_bp

        pediatrique_db.init_db(flask_app.config["DATA_DIR"])
        if "pediatrique" not in flask_app.blueprints:
            flask_app.register_blueprint(pediatrique_bp)

        r = client.get("/pediatrique/", follow_redirects=False)
        assert r.status_code == 302
        assert "/auth/login" in r.headers["Location"]

    def test_admin_users_and_test_path_restricted_to_admin(self, user_client):
        r_users = user_client.get("/admin/users", follow_redirects=False)
        assert r_users.status_code == 302

        r_tp = user_client.post("/admin/api/settings/test-path", json={"path": "/etc"})
        assert r_tp.status_code == 403

    @pytest.mark.parametrize("key,val", [
        ("magos_url", "http://169.254.169.254"),
        ("dictee_url", "http://169.254.169.254"),
        ("viewer_port", "22"),
        ("data_root", "/etc"),
        ("idle_timeout_min", "9999"),
    ])
    def test_regular_user_cannot_modify_sensitive_settings(self, user_client, key, val):
        r = user_client.put("/admin/api/settings", json={key: val})
        assert r.status_code == 403

    def test_regular_user_cannot_override_magos_url_via_llm_status(self, user_client):
        r = user_client.post("/admin/api/llm/status", json={"url": "http://169.254.169.254"})
        assert r.status_code == 403

    def test_regular_user_cannot_pass_custom_source_dir_to_sync(self, user_client, tmp_path):
        r1 = user_client.post("/admin/api/sync", json={"source_dir": str(tmp_path)})
        assert r1.status_code == 403
        r2 = user_client.post("/placenta/api/sync", json={"source_dir": str(tmp_path)})
        assert r2.status_code == 403

    def test_viewer_proxy_strips_cookies_blocks_spectator_writes_and_traversal(
        self, flask_app, admin_client, spectator_client, monkeypatch
    ):
        import viewer_proxy_bp as vp

        captured = []

        class _Resp:
            status_code = 200
            headers = {"Content-Type": "application/json"}

            def iter_content(self, chunk_size=8192):
                yield b'{"ok":true}'

        def _fake_req(**kw):
            captured.append(kw)
            return _Resp()

        monkeypatch.setattr(vp.http_requests, "request", _fake_req)
        if "viewer_proxy" not in flask_app.blueprints:
            flask_app.register_blueprint(vp.viewer_proxy_bp)

        # Cookie et Authorization ne doivent PAS être transmis au viewer local
        r = admin_client.get("/viewer/api/config/labels", headers={
            "Authorization": "Bearer secret",
        })
        assert r.status_code == 200
        _ = r.get_data()
        sent_headers = {k.lower() for k in captured[-1]["headers"]}
        assert "cookie" not in sent_headers
        assert "authorization" not in sent_headers

        # Spectator bloqué sur les endpoints d'écriture Lumi
        r_w = spectator_client.post("/viewer/api/annotations/save", json={})
        assert r_w.status_code == 403
        r_n = spectator_client.post("/viewer/api/slide/note-save", json={})
        assert r_n.status_code == 403

        # Spectator autorisé sur les endpoints POST de lecture Lumi
        r_rd = spectator_client.post("/viewer/api/slides", json={"folder": "/tmp"})
        assert r_rd.status_code == 200
        _ = r_rd.get_data()

        # Path traversal bloqué
        r_trav = admin_client.get("/viewer/a/../../etc/passwd")
        assert r_trav.status_code == 400


# ── 4. XSS & Fiabilité ──────────────────────────────────────────────────────

class TestXssAndReliability:

    def test_viewer_photos_escapes_js_context(self, admin_client):
        r = admin_client.get("/admin/viewer-photos?case_id=\\&path=foo'\"<script>")
        assert r.status_code == 200
        html = r.get_data(as_text=True)
        # Avec |tojson, le backslash est sérialisé en "\\" et ne casse pas la chaîne JS
        assert '"\\\\"' in html
        assert "escHtml(" in html

    def test_clamp_thumbnail_dim(self):
        from utils.file_ops import clamp_thumbnail_dim
        assert clamp_thumbnail_dim("abc", default=160) == 160
        assert clamp_thumbnail_dim(None, default=160) == 160
        assert clamp_thumbnail_dim("999999", default=160) == 2048
        assert clamp_thumbnail_dim("-50", default=160) == 16
        assert clamp_thumbnail_dim("320", default=160) == 320

    def test_dictee_handles_non_json_upstream(self, flask_app, user_client, monkeypatch):
        import dictee_bp as D

        if "dictee" not in flask_app.blueprints:
            flask_app.register_blueprint(D.dictee_bp)

        class _BadRep:
            ok, status_code = False, 502

            def json(self):
                raise ValueError("not json")

        monkeypatch.setattr(D.requests, "post", lambda *a, **kw: _BadRep())
        r = user_client.post("/dictee/api/clip", data={
            "dossier": "26P0123",
            "audio": (io.BytesIO(b"son"), "clip.webm"),
        })
        assert r.status_code == 502


def test_pwa_load_module_facultatif(admin_client, tmp_path):
    """L'accueil de la PWA fœtus et la page neuropath lisent un dossier sans préciser de module."""
    import db
    db.set_setting("data_root", str(tmp_path))
    admin_client.post("/admin/api/pwa/submit", data={
        "dossier": "25P1234", "module": "neuropath", "json_data": json.dumps({"sa": "25"})})
    r = admin_client.get("/admin/api/pwa/load?dossier=25P1234").get_json()
    assert r["found"] and r["modules"]["neuropath"]["data"]["sa"] == "25"
    assert admin_client.get("/admin/api/pwa/load?dossier=25P1234&module=../x").status_code == 400
