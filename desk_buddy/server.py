"""Web UI and API. Only landmark coordinates arrive here; video never leaves the browser."""

from __future__ import annotations

import os
import secrets
from datetime import timedelta
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory, session

from . import assets, config, export, study
from .app import DeskBuddy
from .feed import parse_box, parse_points
from .hub import Busy, Hub
from .research import research_blueprint, send_zip
from .study import Conflict, NotEnrolled

STATIC = Path(__file__).parent / "static"


def create_app(hub: Hub, research_key: str | None = None) -> Flask:
    app = Flask(__name__, static_folder=str(STATIC), static_url_path="/static")
    app.secret_key = config.load_secret_key()
    app.config.update(
        SESSION_COOKIE_NAME="desk_buddy",
        SESSION_COOKIE_SAMESITE="Lax",
        # HTTPS only: browsers drop Secure cookies sent over plain HTTP
        SESSION_COOKIE_SECURE=bool(os.environ.get("DESK_BUDDY_SECURE_COOKIES")),
        PERMANENT_SESSION_LIFETIME=timedelta(days=365),
        # readings arrive 15 times a second
        SESSION_REFRESH_EACH_REQUEST=False,
        # anonymous visitors can write settings to disk
        MAX_CONTENT_LENGTH=64 * 1024,
    )
    # keep conditions in the order researchers wrote them
    app.json.sort_keys = False

    def buddy() -> DeskBuddy:
        """The cookie is signed, so the id is always one issued here."""
        if "id" not in session:
            session.permanent = True
            session["id"] = secrets.token_urlsafe(16)
        return hub.get(session["id"])

    def body() -> dict:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        return data

    @app.errorhandler(Busy)
    def busy(e):
        return jsonify(ok=False, error=str(e)), 503

    @app.errorhandler(Conflict)
    def conflict(e):
        return jsonify(ok=False, error=str(e)), 409

    @app.errorhandler(NotEnrolled)
    def not_enrolled(e):
        return jsonify(ok=False, error=str(e)), 404

    @app.get("/")
    def index():
        return send_from_directory(STATIC, "index.html")

    @app.get("/vendor/<path:path>")
    def vendor(path):
        root = assets.web_dir()
        if not (root / path).is_file():
            abort(404)
        response = send_from_directory(root, path, max_age=86400)
        if path.endswith(".wasm"):
            response.mimetype = "application/wasm"
        return response

    @app.get("/api/config")
    def page_config():
        st = buddy().status()
        return jsonify(assets=assets.asset_paths(), settings=st["settings"], study=st["study"],
                       research=research_key is not None)

    @app.post("/api/reading")
    def reading():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(ok=False, error="expected a JSON object"), 400
        try:
            buddy().add_reading(parse_points(data.get("points")), data.get("width"), parse_box(data.get("phone")))
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        return "", 204

    @app.get("/api/status")
    def status():
        return jsonify(buddy().status())

    @app.post("/api/calibrate")
    def calibrate():
        result = buddy().calibrate()
        return jsonify(result), 200 if result["ok"] else 409

    @app.post("/api/pause")
    def pause():
        buddy().set_paused(True)
        return jsonify(ok=True)

    @app.post("/api/resume")
    def resume():
        buddy().set_paused(False)
        return jsonify(ok=True)

    @app.post("/api/settings")
    def set_settings():
        try:
            me = buddy()
            me.update_settings(request.get_json(force=True) or {})
        except (TypeError, ValueError) as e:
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True, settings=me.status()["settings"])

    @app.post("/api/test-alert")
    def test_alert():
        buddy().test_alert()
        return jsonify(ok=True)

    @app.post("/api/reset-stats")
    def reset_stats():
        buddy().reset_stats()
        return jsonify(ok=True)

    @app.post("/api/recheck-laya")
    def recheck_laya():
        return jsonify(hub.laya.check())

    @app.post("/api/study/join")
    def study_join():
        if research_key is None:
            abort(404)
        try:
            data = body()
            offset = study.check_utc_offset(data.get("utc_offset_min", 0))
            pid = study.check_invite(research_key, data.get("invite"))
            if pid is None:
                error = "This invite link isn't valid. Ask the researcher for a new one."
                return jsonify(ok=False, error=error), 403
            me = buddy()
            me.join_study(pid, offset)
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        except NotEnrolled as e:
            return jsonify(ok=False, error=str(e)), 403
        return jsonify(ok=True, study=me.status()["study"])

    @app.post("/api/study/visit")
    def study_visit():
        try:
            offset = study.check_utc_offset(body().get("utc_offset_min", 0))
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        buddy().start_visit(offset)
        return jsonify(ok=True)

    @app.post("/api/study/leave")
    def study_leave():
        data = request.get_json(silent=True)
        buddy().leave_study(delete=isinstance(data, dict) and data.get("delete") is True)
        return jsonify(ok=True)

    @app.get("/api/study/export")
    def study_export():
        pid = buddy().study.participant
        if pid is None:
            raise NotEnrolled("This browser isn't in the study.")
        return send_zip(lambda out: export.participant_zip(config.study_dir(), pid, out), f"desk-buddy-{pid}.zip")

    @app.post("/api/study/feedback")
    def study_feedback():
        try:
            data = body()
            buddy().feedback(_reminder_id(data), data.get("answer"))
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        except LookupError as e:
            return jsonify(ok=False, error=str(e)), 404
        return jsonify(ok=True)

    @app.post("/api/study/delivered")
    def study_delivered():
        try:
            data = body()
            flags = [data.get(k) for k in ("notification", "sound", "visible")]
            if not all(isinstance(f, bool) for f in flags):
                raise ValueError("notification, sound, and visible must be true or false")
            buddy().delivered(_reminder_id(data), *flags)
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        return "", 204

    app.register_blueprint(research_blueprint(hub, research_key))
    return app


def _reminder_id(data: dict) -> int:
    value = data.get("id")
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("id must be a reminder's id")
    return value
