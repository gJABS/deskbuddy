"""Every table is recomputed from the append-only log in one streaming pass per download."""

from __future__ import annotations

import csv
import io
import json
import statistics
import zipfile
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import IO

from . import study
from .judge import POSTURE_QUESTION

KINDS = ("posture", "phone")
DELAY_SETTING = {"posture": "slouch_delay_s", "phone": "phone_delay_s"}
POSTURE_LABELS = tuple(POSTURE_QUESTION["criteria"])
BAD_LABELS = tuple(label for label in POSTURE_LABELS if label != "upright")
# a longer silence (restart, recalibration) ends an open episode as interrupted
GAP_S = 3.0
END_REASONS = {"away": "away", "paused": "paused", "no_feed": "no_feed"}

TICK_COLUMNS = (
    "time_utc", "time_local", "t", "session", "visit", "block", "condition", "status",
    "posture", "rule", "source", *(f"p_{label}" for label in POSTURE_LABELS),
    "phone", "phone_p", "phone_place", "head", "lean", "tilted", "looking_down",
    "head_drop", "lean_frac", "tilt", "look_down", "posture_ep", "phone_ep", "rate",
)
EVENT_COLUMNS = ("time_utc", "time_local", "t", "type", "session", "visit", "block", "condition", "details")
REMINDER_COLUMNS = (
    "time_utc", "time_local", "t", "session", "visit", "block", "condition", "id", "kind", "delivered",
    "asked", "episode_s", "message", "answer", "answer_delay_s", "receipt_notification", "receipt_sound",
    "receipt_visible", "corrected_after_s", "episode_end_reason",
)
EPISODE_COLUMNS = (
    "participant", "session", "visit", "block", "condition", "kind", "start_utc", "start_local",
    "duration_s", "end_reason", "posture_type", "max_head_level", "reminders", "first_reminder_s",
    "first_reminder_delivered", "corrected_after_reminder_s", "upright_after_s",
)
SUMMARY_COLUMNS = (
    "participant", "scope", "key", "condition", "scheduled_day", "repeat", "start_utc", "end_utc",
    "logged_s", "judged_s", "good_pct", "bad_posture_pct", "slouch_min_per_hour",
    *(f"{label}_s" for label in BAD_LABELS), "phone_s", "away_s", "unclear_s", "paused_s", "pauses",
    "posture_reminders", "phone_reminders", "suppressed_reminders", "reminders_per_hour",
    "answered_right", "answered_wrong", "unanswered", "self_precision_pct",
    "posture_episodes", "sustained_episodes", "sustained_per_hour", "mean_episode_s",
    "reminded_episodes", "median_response_s", "corrected_within_window_pct",
    "laya_rule_agree_pct", "source_laya_pct", "source_stored_pct", "source_rule_pct",
)
EFFECT_COLUMNS = (
    "participant", "kind", "condition", "delay_s", "window_s", "n_reminded", "n_censored",
    "median_response_s", "corrected_within_window_pct",
    "off_n", "off_censored", "off_median_response_s", "off_corrected_within_window_pct",
)


@dataclass
class Episode:

    participant: str
    session: str
    visit: int
    block: int | None
    condition: str | None
    kind: str
    start: float
    utc_offset_min: int
    end: float | None = None
    end_reason: str | None = None
    corrected_at: float | None = None
    labels: Counter = field(default_factory=Counter)
    max_head: int | None = None
    reminders: int = 0
    first_reminder_t: float | None = None
    first_reminder_delivered: bool | None = None
    upright_after_s: float | None = None
    # where the correction began, if one comes
    _good_since: float | None = None

    @property
    def duration_s(self) -> float:
        return (self.corrected_at if self.corrected_at is not None else self.end) - self.start

    @property
    def response_s(self) -> float | None:
        if self.first_reminder_t is None or self.end_reason != "corrected":
            return None
        return self.corrected_at - self.first_reminder_t


@dataclass
class Analysis:
    participant: str
    episodes: list[Episode]
    reminders: list[dict]
    events: list[dict]
    summary: list[dict]
    effect: list[dict]


def read_log(path: Path) -> Iterator[dict]:
    """Skips a line cut short by a crash."""
    try:
        f = path.open()
    except FileNotFoundError:
        return
    with f:
        for line in f:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                yield record


def iso_utc(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def local_time(t: float, utc_offset_min: int) -> str:
    local = datetime.fromtimestamp(t, timezone.utc) + timedelta(minutes=utc_offset_min)
    return local.strftime("%Y-%m-%d %H:%M:%S")


class _Session:

    def __init__(self):
        self.open: dict[str, Episode | None] = {kind: None for kind in KINDS}
        self.pending: dict[str, dict | None] = {kind: None for kind in KINDS}
        self.last: dict | None = None
        self.utc_offset_min = 0


class _Totals:

    def __init__(self):
        self.first = self.last = None
        self.ticks = self.judged = self.good = self.phone = self.agree = 0
        self.status: Counter = Counter()
        self.labels: Counter = Counter()
        self.sources: Counter = Counter()
        self.reminders: Counter = Counter()
        self.answers: Counter = Counter()
        self.asked = 0
        self.pauses = 0
        self.episodes: list[Episode] = []

    def seen(self, t: float) -> None:
        self.first = t if self.first is None else min(self.first, t)
        self.last = t if self.last is None else max(self.last, t)


def analyze(participant: str, records: Iterable[dict], params: dict,
            on_tick: Callable[[dict, int], None] | None = None) -> Analysis:
    """`on_tick` sees each tick as it streams past, so ticks.csv never holds the whole log in memory."""
    sessions: dict[str, _Session] = defaultdict(_Session)
    totals: dict[tuple, _Totals] = defaultdict(_Totals)
    episodes: list[Episode] = []
    reminders: list[dict] = []
    reminder_index: dict[tuple, dict] = {}
    events: list[dict] = []
    blocks: dict[int, dict] = {}

    def close(ep: Episode, reason: str, t: float, s: _Session) -> None:
        ep.end, ep.end_reason = t, reason
        if reason == "corrected":
            ep.corrected_at = ep._good_since if ep._good_since is not None else t
        s.open[ep.kind] = None

    for rec in records:
        t, kind = rec.get("t"), rec.get("type")
        if not isinstance(t, (int, float)) or not isinstance(kind, str):
            continue
        s = sessions[rec.get("session")]
        if kind in ("join", "visit_start") and isinstance(rec.get("utc_offset_min"), int):
            s.utc_offset_min = rec["utc_offset_min"]
        groups = _groups(rec, s.utc_offset_min)
        for g in groups:
            totals[g].seen(t)

        if kind == "tick":
            if on_tick is not None:
                on_tick(rec, s.utc_offset_min)
            _count_tick(rec, [totals[g] for g in groups])
            _track_episodes(participant, rec, s, episodes, close)
            s.last = rec
        elif kind == "reminder":
            row = {**rec, "_offset": s.utc_offset_min}
            reminders.append(row)
            # ids restart with the server: match the latest reminder with this id
            reminder_index[(rec.get("session"), rec.get("id"))] = row
            for g in groups:
                totals[g].reminders[(rec.get("kind"), bool(rec.get("delivered")))] += 1
                totals[g].asked += bool(rec.get("asked"))
            ep = s.open.get(rec.get("kind"))
            if ep is not None:
                _attach(ep, row)
            elif rec.get("kind") in KINDS:
                s.pending[rec["kind"]] = row
        else:
            events.append({**rec, "_offset": s.utc_offset_min})
            target = reminder_index.get((rec.get("session"), rec.get("id")))
            if kind == "feedback" and target is not None:
                target["answer"], target["answer_delay_s"] = rec.get("answer"), rec.get("delay_s")
                for g in _groups(target, target["_offset"]):
                    totals[g].answers[rec.get("answer")] += 1
            elif kind == "delivered" and target is not None:
                target["receipt"] = rec
            elif kind == "pause":
                for g in groups:
                    totals[g].pauses += 1
            elif kind == "block_start" and isinstance(rec.get("block"), int):
                blocks[rec["block"]] = {"condition": rec.get("condition"), "start": t,
                                        "reminders": rec.get("switches", {}).get("reminders", True),
                                        "settings": rec.get("settings", {}), "day": rec.get("day"),
                                        "repeat": rec.get("repeat", False)}

    for s in sessions.values():
        for ep in s.open.values():
            if ep is not None:
                close(ep, "interrupted", s.last["t"] if s.last else ep.start, s)

    _fill_upright_after(episodes)
    window = params["response_window_s"]
    for ep in episodes:
        if ep.kind == "posture":
            for g in _groups({"t": ep.start, "session": ep.session, "visit": ep.visit, "block": ep.block,
                              "condition": ep.condition}, ep.utc_offset_min):
                totals[g].episodes.append(ep)

    summary = [_summary_row(participant, key, tot, blocks, params) for key, tot in _ordered(totals)]
    effect = _effect_rows(participant, episodes, blocks, window)
    return Analysis(participant, episodes, reminders, events, summary, effect)


def _groups(rec: dict, utc_offset_min: int) -> list[tuple]:
    """Block, visit, local day, and condition rows. Visit 0 (joining) has no row of its own."""
    groups = [("day", study.local_day(rec["t"], utc_offset_min))]
    if rec.get("visit"):
        groups.append(("visit", f"{rec.get('session')}#{rec['visit']}"))
    if rec.get("block") is not None:
        groups += [("block", rec["block"]), ("condition", rec.get("condition"))]
    return groups


def _count_tick(rec: dict, targets: list[_Totals]) -> None:
    judged = "posture" in rec
    for tot in targets:
        tot.ticks += 1
        tot.status[rec.get("status")] += 1
        if judged:
            tot.judged += 1
            tot.labels[rec["posture"]] += 1
            tot.good += rec["posture"] == "upright"
            tot.phone += bool(rec.get("phone"))
            tot.agree += rec["posture"] == rec.get("rule")
            tot.sources[rec.get("source")] += 1


def _track_episodes(participant: str, rec: dict, s: _Session, episodes: list[Episode], close) -> None:
    t, last = rec["t"], s.last
    judged = "posture" in rec
    for kind in KINDS:
        running = rec.get(f"{kind}_ep")
        ep = s.open[kind]
        if ep is not None and last is not None and (
                t - last["t"] > GAP_S or rec.get("block") != ep.block or rec.get("visit") != ep.visit):
            close(ep, "block_end" if rec.get("block") != ep.block else "interrupted", last["t"], s)
            ep = None
        if ep is None and running is not None:
            ep = Episode(participant, rec.get("session"), rec.get("visit"), rec.get("block"), rec.get("condition"),
                         kind, start=round(t - running, 3), utc_offset_min=s.utc_offset_min)
            episodes.append(ep)
            s.open[kind] = ep
            pending = s.pending[kind]
            if pending is not None and pending["t"] >= ep.start - 1:
                _attach(ep, pending)
        s.pending[kind] = None
        if ep is None:
            continue
        if judged:
            bad = rec["posture"] != "upright" if kind == "posture" else bool(rec.get("phone"))
            if bad:
                ep._good_since = None
                if kind == "posture":
                    ep.labels[rec["posture"]] += 1
                    ep.max_head = max(ep.max_head or 0, rec.get("head") or 0)
            elif ep._good_since is None:
                ep._good_since = t
        if running is None:
            reason = "corrected" if judged else END_REASONS.get(rec.get("status"), "interrupted")
            close(ep, reason, t, s)


def _attach(ep: Episode, reminder: dict) -> None:
    ep.reminders += 1
    reminder["episode"] = ep
    if ep.first_reminder_t is None:
        ep.first_reminder_t, ep.first_reminder_delivered = reminder["t"], bool(reminder.get("delivered"))


def _fill_upright_after(episodes: list[Episode]) -> None:
    by_run: dict[tuple, list[Episode]] = defaultdict(list)
    for ep in episodes:
        by_run[(ep.session, ep.visit, ep.block, ep.kind)].append(ep)
    for run in by_run.values():
        run.sort(key=lambda e: e.start)
        for ep, nxt in zip(run, run[1:]):
            if ep.end_reason == "corrected":
                ep.upright_after_s = round(nxt.start - ep.corrected_at, 1)


def _pct(part: float, whole: float) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def _per_hour(count: float, seconds: float) -> float | None:
    return round(count * 3600 / seconds, 2) if seconds else None


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 1) if values else None


def _responses(episodes: list[Episode], window: float) -> tuple[list[float], int, float | None]:
    responses = [ep.response_s for ep in episodes if ep.response_s is not None]
    censored = len(episodes) - len(responses)
    return responses, censored, _pct(sum(r <= window for r in responses), len(responses))


def _summary_row(participant: str, key: tuple, tot: _Totals, blocks: dict, params: dict) -> dict:
    scope, value = key
    block = blocks.get(value, {}) if scope == "block" else {}
    reference, window = params["reference_episode_s"], params["response_window_s"]
    eps = tot.episodes
    sustained = [ep for ep in eps if ep.duration_s >= reference]
    reminded = [ep for ep in eps if ep.first_reminder_delivered]
    responses, _, within = _responses(reminded, window)
    bad = tot.judged - tot.good
    delivered = tot.reminders[("posture", True)] + tot.reminders[("phone", True)]
    answered = tot.answers["right"] + tot.answers["wrong"]
    return {
        "participant": participant, "scope": scope, "key": value,
        "condition": value if scope == "condition" else block.get("condition"),
        "scheduled_day": block.get("day"), "repeat": block.get("repeat"),
        "start_utc": iso_utc(tot.first), "end_utc": iso_utc(tot.last),
        "logged_s": tot.ticks, "judged_s": tot.judged,
        "good_pct": _pct(tot.good, tot.judged), "bad_posture_pct": _pct(bad, tot.judged),
        "slouch_min_per_hour": _per_hour(bad / 60, tot.judged),
        **{f"{label}_s": tot.labels[label] for label in BAD_LABELS},
        "phone_s": tot.phone, "away_s": tot.status["away"], "unclear_s": tot.status["unclear"],
        "paused_s": tot.status["paused"], "pauses": tot.pauses,
        "posture_reminders": tot.reminders[("posture", True)], "phone_reminders": tot.reminders[("phone", True)],
        "suppressed_reminders": tot.reminders[("posture", False)] + tot.reminders[("phone", False)],
        "reminders_per_hour": _per_hour(delivered, tot.judged),
        "answered_right": tot.answers["right"], "answered_wrong": tot.answers["wrong"],
        "unanswered": max(tot.asked - answered, 0),
        "self_precision_pct": _pct(tot.answers["right"], answered),
        "posture_episodes": len(eps), "sustained_episodes": len(sustained),
        "sustained_per_hour": _per_hour(len(sustained), tot.judged),
        "mean_episode_s": round(statistics.fmean(ep.duration_s for ep in eps), 1) if eps else None,
        "reminded_episodes": len(reminded), "median_response_s": _median(responses),
        "corrected_within_window_pct": within,
        "laya_rule_agree_pct": _pct(tot.agree, tot.judged),
        **{f"source_{src}_pct": _pct(tot.sources[src], tot.judged) for src in ("laya", "stored", "rule")},
    }


def _ordered(totals: dict[tuple, _Totals]) -> list[tuple[tuple, _Totals]]:
    order = {"block": 0, "condition": 1, "day": 2, "visit": 3}
    return sorted(totals.items(), key=lambda item: (order[item[0][0]], item[1].first or 0))


def _effect_rows(participant: str, episodes: list[Episode], blocks: dict, window: float) -> list[dict]:
    """Off-block episodes still going at an on-condition's delay are the unprompted baseline."""
    rows = []
    for kind in KINDS:
        reminded: dict[tuple, list[Episode]] = defaultdict(list)
        off: list[Episode] = []
        for ep in episodes:
            info = blocks.get(ep.block) if ep.kind == kind else None
            if info is None:
                continue
            if not info["reminders"]:
                off.append(ep)
            elif ep.first_reminder_delivered:
                reminded[(ep.condition, info["settings"].get(DELAY_SETTING[kind]))].append(ep)
        for (condition, delay), group in sorted(reminded.items(), key=lambda item: str(item[0])):
            responses, censored, within = _responses(group, window)
            row = {"participant": participant, "kind": kind, "condition": condition, "delay_s": delay,
                   "window_s": window, "n_reminded": len(group), "n_censored": censored,
                   "median_response_s": _median(responses), "corrected_within_window_pct": within,
                   "off_n": 0, "off_censored": 0, "off_median_response_s": None,
                   "off_corrected_within_window_pct": None}
            if isinstance(delay, (int, float)):
                shadow = [ep for ep in off if ep.duration_s >= delay]
                off_responses = [ep.corrected_at - (ep.start + delay) for ep in shadow
                                 if ep.end_reason == "corrected"]
                row.update(off_n=len(shadow), off_censored=len(shadow) - len(off_responses),
                           off_median_response_s=_median(off_responses),
                           off_corrected_within_window_pct=_pct(sum(r <= window for r in off_responses),
                                                                len(off_responses)))
            rows.append(row)
    return rows


def tick_row(rec: dict, utc_offset_min: int) -> list:
    t = rec["t"]
    values = {**rec, "time_utc": iso_utc(t), "time_local": local_time(t, utc_offset_min)}
    return [values.get(col) for col in TICK_COLUMNS]


def event_row(rec: dict) -> dict:
    fixed = ("t", "type", "session", "visit", "block", "condition")
    details = {k: v for k, v in rec.items() if k not in fixed and k != "_offset"}
    return {"time_utc": iso_utc(rec["t"]), "time_local": local_time(rec["t"], rec["_offset"]),
            **{k: rec.get(k) for k in fixed}, "details": json.dumps(details, separators=(",", ":"))}


def reminder_row(rec: dict) -> dict:
    ep: Episode | None = rec.get("episode")
    receipt = rec.get("receipt") or {}
    corrected = ep is not None and ep.end_reason == "corrected"
    return {
        **{k: rec.get(k) for k in REMINDER_COLUMNS},
        "time_utc": iso_utc(rec["t"]), "time_local": local_time(rec["t"], rec["_offset"]),
        "receipt_notification": receipt.get("notification"), "receipt_sound": receipt.get("sound"),
        "receipt_visible": receipt.get("visible"),
        "corrected_after_s": round(ep.corrected_at - rec["t"], 1) if corrected else None,
        "episode_end_reason": ep.end_reason if ep is not None else None,
    }


def episode_row(ep: Episode) -> dict:
    first = None if ep.first_reminder_t is None else round(ep.first_reminder_t - ep.start, 1)
    response = ep.response_s
    return {
        "participant": ep.participant, "session": ep.session, "visit": ep.visit, "block": ep.block,
        "condition": ep.condition, "kind": ep.kind, "start_utc": iso_utc(ep.start),
        "start_local": local_time(ep.start, ep.utc_offset_min), "duration_s": round(ep.duration_s, 1),
        "end_reason": ep.end_reason,
        "posture_type": ep.labels.most_common(1)[0][0] if ep.labels else None,
        "max_head_level": ep.max_head, "reminders": ep.reminders, "first_reminder_s": first,
        "first_reminder_delivered": ep.first_reminder_delivered,
        "corrected_after_reminder_s": None if response is None else round(response, 1),
        "upright_after_s": ep.upright_after_s,
    }


def _write_csv(zf: zipfile.ZipFile, name: str, columns: tuple, rows: Iterable[dict]) -> None:
    with io.TextIOWrapper(zf.open(name, "w"), encoding="utf-8", newline="") as text:
        writer = csv.DictWriter(text, columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _write_participant(zf: zipfile.ZipFile, root: Path, pid: str, params: dict) -> Analysis:
    path = study.log_path(root, pid)
    with io.TextIOWrapper(zf.open(f"{pid}/ticks.csv", "w"), encoding="utf-8", newline="") as text:
        writer = csv.writer(text)
        writer.writerow(TICK_COLUMNS)
        result = analyze(pid, read_log(path), params, on_tick=lambda rec, off: writer.writerow(tick_row(rec, off)))
    _write_csv(zf, f"{pid}/episodes.csv", EPISODE_COLUMNS, map(episode_row, result.episodes))
    _write_csv(zf, f"{pid}/reminders.csv", REMINDER_COLUMNS, map(reminder_row, result.reminders))
    _write_csv(zf, f"{pid}/events.csv", EVENT_COLUMNS, map(event_row, result.events))
    _write_csv(zf, f"{pid}/summary.csv", SUMMARY_COLUMNS, result.summary)
    _write_csv(zf, f"{pid}/effect.csv", EFFECT_COLUMNS, result.effect)
    if path.is_file():
        zf.write(path, f"{pid}/log.jsonl")
    return result


def participant_zip(root: Path, pid: str, out: IO[bytes]) -> None:
    params = study.load_protocol(root)["analysis"]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        _write_participant(zf, root, pid, params)


def study_zip(root: Path, out: IO[bytes]) -> None:
    protocol = study.load_protocol(root)
    params = protocol["analysis"]
    summary, episodes, effect = [], [], []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for record in study.list_participants(root):
            if record.get("withdrawn"):
                continue
            result = _write_participant(zf, root, record["id"], params)
            summary += result.summary
            episodes += map(episode_row, result.episodes)
            effect += result.effect
        _write_csv(zf, "all_summary.csv", SUMMARY_COLUMNS, summary)
        _write_csv(zf, "all_episodes.csv", EPISODE_COLUMNS, episodes)
        _write_csv(zf, "all_effect.csv", EFFECT_COLUMNS, effect)
        _write_csv(zf, "by_condition.csv", SUMMARY_COLUMNS, (r for r in summary if r["scope"] == "condition"))
        zf.writestr("protocol.json", json.dumps(protocol, indent=2))


def participant_summary(root: Path, pid: str) -> dict:
    result = analyze(pid, read_log(study.log_path(root, pid)), study.load_protocol(root)["analysis"])
    return {"summary": result.summary, "effect": result.effect}
