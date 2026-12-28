"""Podium's numbers stop when the team moved to Twine (2026-12-18).

From that day the outbound numbers must be blank, not the near-zero leftovers
Podium still reports, and earlier ranges must keep reading the saved history
even when Podium can no longer be reached.
"""
from __future__ import annotations

import sqlite3
from datetime import date
from types import SimpleNamespace

import pytest

from isadash import mastermetric, podium

SETTINGS = SimpleNamespace(podium_client_id="id", podium_client_secret="s", podium_refresh_token="rt")
TODAY = date(2026, 12, 28)


@pytest.fixture
def conn(monkeypatch):
    def no_podium(*a, **k):
        raise AssertionError("Podium must not be asked")
    monkeypatch.setattr(podium, "sync", no_podium)
    monkeypatch.setattr(podium, "_get", no_podium)
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(podium._SCHEMA + """
        CREATE TABLE podium_conv_touch (day TEXT, user_uid TEXT, conversation_uid TEXT, messages INTEGER);
        CREATE TABLE podium_conv_days (day TEXT, collected_at TEXT, scanned INTEGER, skipped INTEGER);
        INSERT INTO podium_users VALUES ('u1', 'Pat Example');
        INSERT INTO podium_calls VALUES ('old', '2026-08-30T00:00:00Z', 'x', 'u1', 'outbound', 'e', 5);
        INSERT INTO podium_calls VALUES ('a', '2026-12-17T20:00:00Z', 'x', 'u1', 'outbound', 'e', 5);
        INSERT INTO podium_calls VALUES ('b', '2026-12-18T20:00:00Z', 'x', 'u1', 'outbound', 'e', 5);
        INSERT INTO podium_conv_touch VALUES ('2026-12-17', 'u1', 'c1', 2), ('2026-12-17', 'u1', 'c2', 1);
        INSERT INTO podium_conv_days VALUES ('2026-12-17', 'x', 2, 0);
    """)
    return c


def counts(conn, a, b):
    return mastermetric.podium_counts(conn, SETTINGS, a, b, ["Pat Example"], TODAY)


def test_last_podium_day_still_reads_from_the_saved_copy(conn):
    calls, convs, notes = counts(conn, date(2026, 12, 17), date(2026, 12, 17))
    assert calls == {"Pat Example": 1} and convs == {"Pat Example": 2} and notes == []


@pytest.mark.parametrize("a,b", [
    (date(2026, 12, 18), date(2026, 12, 18)),      # the switch day itself
    (date(2026, 12, 1), date(2026, 12, 31)),       # a month that straddles it
    (TODAY, TODAY),
])
def test_blank_with_a_reason_from_the_switch_on(conn, a, b):
    assert counts(conn, a, b) == (None, None, [mastermetric.PODIUM_ENDED_NOTE])


def test_blank_counts_blank_the_master_metric():
    row = mastermetric._row("Pat Example", 10, 1, 8.0, 3.6e6, 10, 0, 0, None, None)
    assert [row[k] for k in ("mm", "ob_hr", "total_obs", "avail_ob_rate")] == [None] * 4
    assert row["calls_hr"] == 1.25                 # Genesys numbers stay
