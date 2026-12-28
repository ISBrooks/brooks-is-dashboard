"""Form leads by Twine stage: matching, what counts as contacted, and that the
stages and the sources always add up to the net leads shown beside them."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import sample_data
from isadash import cache, twinestages as ts
from isadash.formleads import LeadEvent

T0 = ts.TWINE_STARTED + timedelta(days=1)
FAR = T0 + timedelta(days=30)


def twine_db(path, events):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS twine_events (id INTEGER PRIMARY KEY, received_at TEXT, body TEXT)")
    for at, cid, phone, email, stage in events:
        conn.execute("INSERT INTO twine_events (received_at, body) VALUES (?,?)", (at.isoformat(), json.dumps(
            {"customer": {"id": cid, "phone_number": phone, "email": email}, "deal": {"stage": stage} if stage else None})))
    conn.commit()
    conn.close()


def lead(phone=None, email=None, at=T0, channel="gmail", source="Source 1", **kw):
    return LeadEvent(first_touch_utc=at, channel=channel, raw_count=1, sources={source},
                     phones={phone} if phone else set(), emails={email} if email else set(), **kw)


def report(path, events, start=T0 - timedelta(hours=1)):
    r = ts.reader(path)
    r.refresh()
    return ts.stage_report(events, r, start, FAR, lambda ev: ts.source_of(ev, {}, {}))


def test_furthest_and_current_stage(tmp_path):
    p, h = tmp_path / "t.sqlite", timedelta(hours=1)
    twine_db(p, [(T0, "a", "(555) 200-0001", None, "New Lead"), (T0 + h, "a", "5552000001", None, "Quoted"),
                 (T0 + 2 * h, "a", "5552000001", None, "Lost"),
                 (T0, "b", None, "B@Example.test", None),
                 (T0 - timedelta(days=5), "c", "5552000003", None, "Won")])
    d = report(p, [lead("+15552000001"), lead(email="b@example.test"), lead("+15552000003"), lead("+15552000004", converted=True),
                   lead("+15552000001", already_customer=True), lead("+15552000001", at=ts.TWINE_STARTED - timedelta(days=9))],
               start=ts.TWINE_STARTED - timedelta(days=20))
    t = d["total"]
    # c's Won came before this form, so it says nothing about it
    assert t["stages"] == {"Lost": 1, "No stage yet": 2, "Not in Twine": 1}
    assert (t["net"], t["contacted"], t["quoted"], t["won"], t["sold"]) == (4, 1, 1, 0, 1)
    assert d["clipped"] is True


def test_new_events_are_picked_up_and_a_new_stage_is_shown(tmp_path):
    p = tmp_path / "t.sqlite"
    twine_db(p, [(T0, "a", "5552000001", None, "New Lead")])
    assert report(p, [lead("+15552000001")])["total"]["stages"] == {"New Lead": 1}
    twine_db(p, [(T0 + timedelta(hours=1), "a", "5552000001", None, "Brand New Stage")])
    d = report(p, [lead("+15552000001")])
    assert d["total"]["stages"] == {"Brand New Stage": 1}
    assert {"label": "Other stages", "stages": ["Brand New Stage"]} in d["groups"]


def test_an_unreadable_event_is_skipped(tmp_path):
    p = tmp_path / "t.sqlite"
    twine_db(p, [(T0, "a", "5552000001", None, "Won")])
    conn = sqlite3.connect(p)
    conn.execute("INSERT INTO twine_events (received_at, body) VALUES ('x', 'not json')")
    conn.commit()
    conn.close()
    assert report(p, [lead("+15552000001")])["total"]["won"] == 1


@pytest.fixture()
def connected(app, tmp_path, monkeypatch, override_settings):
    since = sample_data.NOW - timedelta(days=30)
    monkeypatch.setattr(ts, "TWINE_STARTED", since)
    p = tmp_path / "twine.sqlite"
    sample_data.build_twine(p, app._settings.formleads_db, since)
    override_settings(twine_events_db=str(p))
    cache.clear()
    yield app
    cache.clear()


def test_screens_add_up_and_agree_with_form_conversion(connected):
    a, b = "2026-10-20", "2026-11-10"
    d = connected.api_marketing_formleads(start_day=a, end_day=b)
    t = d["total"]
    assert t["net"] > 50 and t["contacted"] > 0
    assert sum(t["stages"].values()) == t["net"] == sum(r["net"] for r in d["sources"])
    shown = [s for g in d["groups"] for s in g["stages"]]
    assert set(t["stages"]) <= set(shown) and len(shown) == len(set(shown))
    for k in ("contacted", "quoted", "won", "sold"):
        assert t[k] == sum(r[k] for r in d["sources"])
    # the same net leads and sales the tiles above the breakdown show
    f = connected.api_range(a, b)["forms"]
    assert (t["net"], t["sold"]) == (f["net"], f["converted"]) and d["clipped"] is False
    team = connected.api_formstages(start_day=a, end_day=b)
    assert team["total"] == t and "sources" not in team


def test_not_connected_says_so(app, override_settings):
    override_settings(twine_events_db="")
    cache.clear()
    assert "connected" in app.api_formstages(start_day="2026-11-01", end_day="2026-11-10")["error"]
    assert app.api_formstages(start_day="x", end_day="y").status_code == 400
