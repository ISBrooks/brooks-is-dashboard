"""Where form leads stand in Twine (the CRM that replaced Podium on 2026-12-18).

Stages exist only in the webhook feed Twine sends the sourcing app. Its receiver
keeps every event in one SQLite file (TWINE_EVENTS_DB); this module only READS it.

* Which leads count, and what a real sale is, stays formleads.py's business:
  this only adds each net lead's Twine stage.
* A lead is matched to Twine customers by phone or email, and only stages set
  after the form came in count (an old deal says nothing about a new form).
* Contacted = ever Responsive, Quoted or Won. Quoted = ever Quoted or Won.
* Every net lead has exactly one current stage and one source, so stages add up
  to net leads and so do sources.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

# the day the phone numbers moved and leads started landing in Twine
TWINE_STARTED = datetime(2026, 12, 18, 15, tzinfo=timezone.utc)
TWINE_START_DAY = "2026-12-18"
GRACE = timedelta(hours=2)          # Twine can hear about a lead slightly before our form email

NO_STAGE, NOT_IN_TWINE = "No stage yet", "Not in Twine"
GROUPS = (
    # not "not worked": most New Leads have been called, the stage just never moved
    ("Stage not updated", (NO_STAGE, "New Lead")),
    ("In progress", ("Responsive", "Quoted", "Followup", "Non-responsive")),
    ("Closed out", ("Won", "Lost", "Unqualified", "Do Not Contact", "Spam / Wrong Number", "SNS")),
    ("No match", (NOT_IN_TWINE,)),
)
KNOWN = {s for _g, stages in GROUPS for s in stages}
CONTACTED = {"Responsive", "Quoted", "Won"}
QUOTED = {"Quoted", "Won"}


def _utc(s: str) -> datetime:
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _phone(p) -> str | None:
    digits = "".join(ch for ch in p or "" if ch.isdigit())
    return "+1" + digits[-10:] if len(digits) >= 10 else None


def _email(e) -> str | None:
    return (e or "").strip().lower() or None


def _open(path) -> sqlite3.Connection:
    return sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True, timeout=10)


def fingerprint(path):
    """Changes whenever a new event arrives (cheap: one index lookup)."""
    conn = _open(path)
    try:
        return conn.execute("SELECT MAX(id) FROM twine_events").fetchone()[0]
    finally:
        conn.close()


class TwineStages:
    """Phone/email -> Twine customers -> stage history. The event file is large
    and only grows, so each refresh reads just the events that are new."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self._reset()

    def _reset(self) -> None:
        self.last_id = 0
        self.customers: dict[str, set] = {}
        self.history: dict[str, list] = {}

    def refresh(self) -> None:
        with self.lock:
            conn = _open(self.path)
            try:
                newest = conn.execute("SELECT MAX(id) FROM twine_events").fetchone()[0] or 0
                if newest < self.last_id:       # the file was replaced: start over
                    self._reset()
                for eid, received, body in conn.execute(
                        "SELECT id, received_at, body FROM twine_events WHERE id > ? ORDER BY id", (self.last_id,)):
                    try:
                        self._add(received, body)
                    except (ValueError, KeyError, TypeError, AttributeError):
                        log.warning("twine event %s could not be read, skipped", eid)
                    self.last_id = eid
            finally:
                conn.close()

    def _add(self, received: str, body: str) -> None:
        d = json.loads(body)
        c = d["customer"]
        cid = c["id"]
        at = _utc(received)
        for key in (_phone(c.get("phone_number")), _email(c.get("email"))):
            if key:
                self.customers.setdefault(key, set()).add(cid)
        stage = (d.get("deal") or {}).get("stage")
        if stage:
            self.history.setdefault(cid, []).append((at, stage))

    def lookup(self, event) -> tuple[str, set]:
        """(current stage, every stage reached) for one form lead."""
        keys = {_phone(p) for p in event.phones} | {_email(e) for e in event.emails}
        ids = {i for k in keys if k for i in self.customers.get(k, ())}
        if not ids:
            return NOT_IN_TWINE, set()
        since = event.first_touch_utc - GRACE
        h = sorted(x for i in ids for x in self.history.get(i, ()) if x[0] >= since)
        return (h[-1][1] if h else NO_STAGE), {s for _at, s in h}


_readers: dict[str, TwineStages] = {}
_readers_lock = threading.Lock()


def reader(path) -> TwineStages:
    with _readers_lock:
        return _readers.setdefault(str(path), TwineStages(path))


def source_of(event, group_of: dict, label_to_provider: dict) -> str:
    """The one source a lead is counted under."""
    if event.channel == "meta":
        return "Meta"
    if event.channel == "lsa":
        return "Google LSA"
    for label in sorted(s for s in event.sources if s):
        prov = label_to_provider.get(label.strip(), label.strip())
        return group_of.get(label.strip().lower()) or group_of.get(prov.lower(), prov)
    return "(no source)"


def _blank() -> dict:
    return {"net": 0, "contacted": 0, "quoted": 0, "won": 0, "sold": 0, "stages": {}}


def stage_report(events, twine: TwineStages, start: datetime, end: datetime, source_name) -> dict:
    """Net form leads whose form came in during [start, end), by Twine stage.
    Leads from before Twine have no stages, so they are left out."""
    lo = max(start, TWINE_STARTED)
    total, sources = _blank(), {}
    for ev in events:
        if ev.already_customer or not lo <= ev.first_touch_utc < end:
            continue
        now, ever = twine.lookup(ev)
        name = source_name(ev)
        for b in (total, sources.setdefault(name, {"source": name, **_blank()})):
            b["net"] += 1
            b["contacted"] += bool(ever & CONTACTED)
            b["quoted"] += bool(ever & QUOTED)
            b["won"] += "Won" in ever
            b["sold"] += bool(ev.converted)
            b["stages"][now] = b["stages"].get(now, 0) + 1
    # a stage Twine adds later must show up, not vanish
    new = sorted(set(total["stages"]) - KNOWN)
    groups = [{"label": g, "stages": list(s)} for g, s in GROUPS]
    if new:
        groups.insert(3, {"label": "Other stages", "stages": new})
    return {"total": total, "sources": sorted(sources.values(), key=lambda r: (-r["net"], r["source"])),
            "groups": groups, "twine_start": TWINE_START_DAY, "clipped": start < TWINE_STARTED - timedelta(days=1)}
