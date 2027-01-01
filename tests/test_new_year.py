"""January 1: the year tabs, the all-years overview and the weekly feeds have to
roll over on their own, including while the new year has no sales at all."""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from freezegun import freeze_time

from isadash import marketing, schedule
from isadash.store import connect

NEW_YEAR = "2027-01-01 20:00:00"           # noon Pacific
NEW_YEARS_EVE = "2027-01-01 07:30:00"      # already Jan 1 in UTC, still Dec 31 Pacific


@pytest.fixture()
def january_sale(app):
    """One $1,234 office-staff sale on Jan 1, 2027, taken out again afterwards."""
    conn = connect(app._settings.db_path)
    row = conn.execute("SELECT subscription_id, date_added_utc, contract_value FROM subscriptions WHERE sold_by = '9001' "
                       "AND initial_status = 'Completed' AND source IS NULL LIMIT 1").fetchone()
    with conn:
        conn.execute("UPDATE subscriptions SET date_added_utc = ?, contract_value = 1234 WHERE subscription_id = ?",
                     (datetime(2027, 1, 1, 18, tzinfo=timezone.utc).isoformat(), row[0]))
    yield
    with conn:
        conn.execute("UPDATE subscriptions SET date_added_utc = ?, contract_value = ? WHERE subscription_id = ?",
                     (row[1], row[2], row[0]))
    conn.close()


def test_revenue_opens_on_the_new_year_before_any_sale(app):
    with freeze_time(NEW_YEAR):
        d = app.api_revenue(year=0)
        assert d["year"] == 2027 and d["years"][-1] == 2027 and d["months"] == ["Jan"] and d["team_total"] == 0
        assert app.api_revenue(year=2026)["team_total"] > 0
        o = app.api_revenue_overview(by="agent")
        assert o["years"][-1] == 2027 and o["year_totals"][-1] == 0
        assert [(s["agent"], len(s["months"])) for s in o["chart"]["agents"]][-2:] == [("2026", 12), ("2027", 1)]
        assert app.api_source_revenue(year=0, level="channel")["year"] == 2027


def test_the_year_turns_at_midnight_pacific(app):
    with freeze_time(NEW_YEARS_EVE):
        assert app.api_revenue(year=0)["year"] == 2026
        assert app.api_revenue_overview(by="agent")["years"][-1] == 2026


def test_a_january_sale_counts_everywhere(app, january_sale):
    with freeze_time(NEW_YEAR):
        d = app.api_revenue(year=0)
        assert d["team_total"] == 1234
        # named, not folded into "Other" for being under the full-year minimum
        assert [(r["agent"], r["total"]) for r in d["agents"]] == [("Avery Stone", 1234)]
        assert app.api_revenue_overview(by="agent")["year_totals"][-1] == 1234
        y = app.api_home_ytd()
        assert (y["year"], y["revenue"], y["sales"]) == (2027, 1234, 1)


@pytest.mark.parametrize("today", [date(2027, 1, 1), date(2027, 1, 4), date(2026, 10, 20)])
def test_schedule_labels_without_a_year(today):
    """Last January's block must not come back as a made-up week this January."""
    assert schedule._date_for(1, 5, today) == date(2026, 1, 5)
    assert schedule._date_for(12, 28, today) == date(2026, 12, 28)
    assert schedule._date_for(1, 4, today) == date(2027, 1, 4)
    assert schedule._date_for(1, 8, today) == date(2024, 1, 8)


def test_last_years_calls_are_not_frozen_part_counted(app, monkeypatch):
    """2026's last week runs to Jan 2, 2027."""
    asked = []

    class Genesys:
        def __init__(self, *a): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass

    monkeypatch.setattr(marketing, "GenesysClient", Genesys)
    monkeypatch.setattr(marketing, "_queue_agg", lambda *a, **k: asked.append(1) or {})
    monkeypatch.setattr(marketing, "_long", {})
    with freeze_time(NEW_YEAR):
        marketing._genesys_year(app._settings, 2026)
        assert 2026 not in marketing._long
    with freeze_time("2027-01-03 20:00:00"):
        marketing._genesys_year(app._settings, 2026)
        assert 2026 in marketing._long
        marketing._genesys_year(app._settings, 2026)
    assert len(asked) == 2
