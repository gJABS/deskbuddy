"""The research page and its API: 404 unless DESK_BUDDY_RESEARCH_KEY is set."""

from __future__ import annotations

import hmac
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import IO

from flask import Blueprint, Response, abort, jsonify, request, send_file, send_from_directory, session

from . import config, export, study
from .app import DeskBuddy
from .hub import Hub
from .study import Conflict, NotEnrolled

STATIC = Path(__file__).parent / "static"
LOGIN_S = 12 * 3600  # a working day
SPOOL_BYTES = 16 * 1024 * 1024  # larger zips go to a temp file
MAX_NOTE_CHARS = 500


def send_zip(write: Callable[[IO[bytes]], None], name: str) -> Response:
    out = tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES)
    write(out)
    out.seek(0)
    return send_file(out, mimetype="application/zip", as_attachment=True, download_name=name, max_age=0)


def research_blueprint(hub: Hub, key: str | None) -> Blueprint:
    bp = Blueprint("research", __name__)

    @bp.before_request
    def gate():
        if key is None:
            abort(404)
        open_to_all = request.endpoint in ("research.page", "research.login")
        if not open_to_all and session.get("researcher_until", 0) < time.time():
            return jsonify(ok=False, error="Log in with the research key."), 401
        return None

    def body() -> dict:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        return data

    def participant(pid: str) -> dict:
        record = study.load_participant(config.study_dir(), pid)
        if record is None:
            raise NotEnrolled(f"There's no participant {pid}.")
        return record

    def live(pid: str) -> DeskBuddy:
        participant(pid)
        sessions = hub.participant(pid)
        if not sessions:
            raise Conflict(f"{pid} doesn't have Desk Buddy open right now.")
        return sessions[0]

    @bp.errorhandler(ValueError)
    def bad_request(e):
        return jsonify(ok=False, error=str(e)), 400

    @bp.get("/research")
    def page():
        return send_from_directory(STATIC, "research.html")

    @bp.post("/api/research/login")
    def login():
        given = (request.get_json(silent=True) or {}).get("key")
        if not isinstance(given, str) or not hmac.compare_digest(given.encode(), key.encode()):
            return jsonify(ok=False, error="That isn't the research key."), 403
        session.permanent = True
        session["researcher_until"] = time.time() + LOGIN_S
        return jsonify(ok=True)

    @bp.post("/api/research/logout")
    def logout():
        session.pop("researcher_until", None)
        return jsonify(ok=True)

    @bp.get("/api/research/protocol")
    def get_protocol():
        root = config.study_dir()
        return jsonify(protocol=study.load_protocol(root), saved=study.protocol_saved(root))

    @bp.put("/api/research/protocol")
    def put_protocol():
        return jsonify(ok=True, protocol=study.save_protocol(config.study_dir(), body()), saved=True)

    @bp.get("/api/research/participants")
    def participants():
        root = config.study_dir()
        protocol = study.load_protocol(root)
        rows = [_row(record, hub.participant(record["id"]), key) for record in study.list_participants(root)]
        return jsonify(participants=rows, suggested_id=study.suggest_id(root),
                       conditions=list(protocol["conditions"]), now=time.time())

    @bp.post("/api/research/participants")
    def add_participant():
        root = config.study_dir()
        pid = body().get("id") or study.suggest_id(root)
        record = study.create_participant(root, pid)
        return jsonify(ok=True, participant=record, invite=study.invite_code(key, record["id"]))

    @bp.put("/api/research/participants/<pid>")
    def edit_participant(pid):
        data = body()
        record = study.update_plan(config.study_dir(), pid, data.get("order"), data.get("schedule"))
        return jsonify(ok=True, participant=record)

    @bp.delete("/api/research/participants/<pid>")
    def delete_participant(pid):
        participant(pid)
        for buddy in hub.participant(pid):
            buddy.leave_study(delete=False)
        study.withdraw(config.study_dir(), pid)
        return jsonify(ok=True)

    @bp.post("/api/research/participants/<pid>/block")
    def start_block(pid):
        condition = body().get("condition")
        if not isinstance(condition, str):
            raise ValueError("condition must be a condition name")
        live(pid).start_block(condition)
        return jsonify(ok=True)

    @bp.delete("/api/research/participants/<pid>/block")
    def end_block(pid):
        live(pid).end_block()
        return jsonify(ok=True)

    @bp.post("/api/research/participants/<pid>/mark")
    def mark(pid):
        note = body().get("note", "")
        if not isinstance(note, str) or len(note) > MAX_NOTE_CHARS:
            raise ValueError(f"note must be text of at most {MAX_NOTE_CHARS} characters")
        live(pid).mark(note)
        return jsonify(ok=True)

    @bp.get("/api/research/participants/<pid>/summary")
    def summary(pid):
        participant(pid)
        return jsonify(export.participant_summary(config.study_dir(), pid))

    @bp.get("/api/research/participants/<pid>/export")
    def export_participant(pid):
        participant(pid)
        return send_zip(lambda out: export.participant_zip(config.study_dir(), pid, out), f"desk-buddy-{pid}.zip")

    @bp.get("/api/research/export")
    def export_all():
        return send_zip(lambda out: export.study_zip(config.study_dir(), out), "desk-buddy-study.zip")

    return bp


def _row(record: dict, sessions: list[DeskBuddy], key: str) -> dict:
    done = Counter(record.get("done", []))
    upcoming = []
    for condition in record.get("order", []):
        if done[condition]:
            done[condition] -= 1
        else:
            upcoming.append(condition)
    today = study.local_day(time.time(), record.get("utc_offset_min") or 0)
    return {
        **record,
        "invite": study.invite_code(key, record["id"]),
        "next": upcoming[0] if upcoming else None,
        "today": today,
        "today_condition": record.get("schedule", {}).get(today),
        "schedule_stopped": record.get("schedule_stopped") == today,
        "live": sessions[0].research_status() if sessions else None,
    }
