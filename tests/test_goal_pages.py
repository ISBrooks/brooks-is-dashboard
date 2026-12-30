"""My Goals on the server: the saved goals, the refresh, and who may see what."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import sample_data
from isadash import auth, goalbook, goalpay, goalplan, goalsales, store, sync
from isadash import goals as g

YEAR = 2026
TODAY = date(2026, 11, 10)                       # a Tuesday; see sample_data.NOW
ME, OTHER, THIRD, OUTBOUND = "Avery Stone", "Blake Rivers", "Casey Flint", "Robin Vale"
WEEK = {k: 1.0 if k < 5 else 0.0 for k in range(7)}
TABLES = ("agent_goals", "agent_goal_history", "goal_live_sales")


@pytest.fixture()
def conn(app):
    c = store.connect(app._settings.db_path)
    goalsales._state.update(at=None, ok_utc=None, error=None)
    yield c
    c.rollback()
    for t in TABLES:
        c.execute(f"DELETE FROM {t}")
    c.execute("DELETE FROM app_config WHERE key = 'sync_delta_watermark'")
    c.commit()
    c.close()
    goalsales._state.update(at=None, ok_utc=None, error=None)


def seed(conn, agent=ME, goal=120_000, status="Recommended", year=YEAR, rate=0.07):
    usual = g.year_days(year, WEEK)
    calc = {"season": {m: 1.0 for m in range(1, 13)}, "usual": usual, "days": usual, "pattern": WEEK, "baseline": goal,
            "stretch": 0.1, "confidence": "High", "earn_rate": rate, "start": "2024-01-01", "outbound": False, "as_of": "2025-12-31"}
    row = {"year": year, "agent": agent, "recommended": goal, "active": goal, "months": g.split_year(goal, goalbook.weights(calc)),
           "manual_months": {}, "manual_days": {}, "calc": calc, "reason": "Test", "status": status, "edited": 0, "note": None}
    with conn:
        goalbook._write(conn, row, None, "recommended", "test")
    return goalbook.get(conn, year, agent)


def sale(sid, value=500.0, seller="9001", when="2026-11-10 09:00:00", status="Pending", source="Source 21"):
    """A subscription as FieldRoutes returns it."""
    return {"subscriptionID": sid, "soldBy": seller, "dateAdded": when, "contractValue": str(value),
            "initialStatusText": status, "source": source}


def bookmark(conn, when: datetime):
    store.set_config(conn, "sync_delta_watermark", json.dumps(when.isoformat()))
    conn.commit()


def pull(rows, calls=None):
    def fn(settings, since, until):
        if calls is not None:
            calls.append((since, until))
        return rows
    return fn


def sold(conn, agent=ME, day=TODAY):
    return goalsales.sold_by_day(conn, YEAR, agent).get(agent, {}).get(day, 0.0)


# --- the numbers match the IS #'s tab ---
@pytest.mark.parametrize("a,b", [("2026-11-01", "2026-11-10"), ("2026-01-01", "2026-11-10"), ("2026-06-01", "2026-06-30")])
def test_sold_matches_the_scorecard_for_every_agent(app, conn, a, b):
    want = {r["agent"]: r["rev"] or 0 for r in app.api_scorecard(start_day=a, end_day=b, mode="sold")["rows"]}
    got = goalsales.sold_by_day(conn, YEAR)
    assert len(want) >= 8 and sum(want.values()) > 0
    for agent, rev in want.items():
        mine = sum(v for d, v in got.get(agent, {}).items() if a <= d.isoformat() <= b)
        assert mine == pytest.approx(rev, abs=0.51), agent
        one = goalsales.sold_by_day(conn, YEAR, agent).get(agent, {})
        assert one == got.get(agent, {})


# --- the refresh ---
def test_refresh_adds_a_new_sale(app, conn):
    before = sold(conn)
    assert goalsales.refresh(app._settings, pull=pull([sale("new-1", 750)]))["state"] == "updated"
    assert sold(conn) == before + 750


def test_refresh_never_counts_a_sale_twice(app, conn):
    r = conn.execute("SELECT * FROM subscriptions WHERE sold_by = '9001' AND initial_status = 'Completed' "
                     "AND source = 'Source 21' AND date_added_utc >= '2026-02-01' ORDER BY date_added_utc DESC LIMIT 1").fetchone()
    when = datetime.fromisoformat(r["date_added_utc"]).astimezone(goalplan.PACIFIC)
    before = sold(conn, day=when.date())
    again = sale(r["subscription_id"], r["contract_value"], when=f"{when:%Y-%m-%d %H:%M:%S}", status="Completed")
    goalsales.refresh(app._settings, pull=pull([again]))
    assert sold(conn, day=when.date()) == pytest.approx(before)
    # and the newer record wins: the contract value was corrected in FieldRoutes
    goalsales._state["at"] = None
    goalsales.refresh(app._settings, pull=pull([{**again, "contractValue": str(r["contract_value"] + 100)}]))
    assert sold(conn, day=when.date()) == pytest.approx(before + 100)


def test_refresh_uses_the_same_counting_rules(app, conn):
    before = sold(conn)
    goalsales.refresh(app._settings, pull=pull([
        sale("r1", 100, source="Mosquito upsell Campaign"), sale("r2", 100, source="Upsell"),
        sale("r3", 100, status="No Appointment"), sale("r4", 100, status="Cancelled"),
        sale("r5", 100, seller="9003"), sale("r6", 40, source="Inside Sales Renewal"), sale("r7", 5, source=None),
        sale("r8", 100, when="0000-00-00 00:00:00")]))
    assert sold(conn) == before + 45


def test_full_sync_takes_over_from_the_refresh(app, conn):
    before = sold(conn)
    goalsales.refresh(app._settings, pull=pull([sale("new-1", 750)]))
    bookmark(conn, sample_data.NOW + timedelta(minutes=5))           # a sync that started after the refresh
    assert sold(conn) == before                                      # the sync's own rows are the ones that count now


def test_refresh_asks_only_for_sales_since_the_last_sync(app, conn):
    calls: list = []
    bookmark(conn, datetime(2026, 11, 10, 13, 0, tzinfo=timezone.utc))
    goalsales.refresh(app._settings, pull=pull([], calls))
    goalsales._state["at"] = None
    bookmark(conn, datetime(2026, 8, 1, tzinfo=timezone.utc))        # sync down for months: only two weeks back
    goalsales.refresh(app._settings, pull=pull([], calls))
    assert calls == [("2026-11-10", "2026-11-10"), ("2026-10-27", "2026-11-10")]


def test_clicks_inside_a_minute_share_one_pull(app, conn, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(goalsales.time, "monotonic", lambda: clock[0])
    calls: list = []
    fn = pull([], calls)
    states = [goalsales.refresh(app._settings, pull=fn)["state"] for _ in range(24)]
    assert states == ["updated"] + ["recent"] * 23 and len(calls) == 1
    clock[0] += 61
    assert goalsales.refresh(app._settings, auto=True, pull=fn)["state"] == "recent"     # the page's own refresh waits longer
    assert goalsales.refresh(app._settings, pull=fn)["state"] == "updated" and len(calls) == 2


def test_two_people_at_once_make_one_pull(app, conn):
    inside, go = threading.Event(), threading.Event()
    calls: list = []

    def slow(settings, since, until):
        calls.append(1)
        inside.set()
        assert go.wait(10)
        return []
    out: list = []
    t = threading.Thread(target=lambda: out.append(goalsales.refresh(app._settings, pull=slow)["state"]))
    t.start()
    assert inside.wait(10)
    assert goalsales.refresh(app._settings, pull=slow)["state"] == "working"
    go.set()
    t.join(10)
    assert out == ["updated"] and len(calls) == 1


def test_a_failed_refresh_keeps_the_last_numbers(app, conn):
    goalsales.refresh(app._settings, pull=pull([sale("new-1", 750)]))
    good, when = sold(conn), goalsales.as_of(conn)
    goalsales._state["at"] = None

    def down(*a):
        raise RuntimeError("FieldRoutes is down")
    assert goalsales.refresh(app._settings, pull=down)["state"] == "failed"
    assert sold(conn) == good and goalsales.as_of(conn) == when
    assert goalsales.refresh(app._settings, pull=down)["state"] == "failed"              # and doesn't hammer it


def test_refresh_waits_for_a_full_sync(app, conn, monkeypatch):
    calls: list = []
    monkeypatch.setitem(sync.STATE, "running", True)
    assert goalsales.refresh(app._settings, pull=pull([], calls))["state"] == "syncing" and not calls


def test_refresh_leaves_every_other_tab_and_the_sync_alone(app, conn):
    """The promise to Dallin: refreshing My Goals can't change another tab."""
    def everything_else():
        return {t: list(map(tuple, conn.execute(f"SELECT * FROM {t}"))) for (t,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall()
            if t not in TABLES + ("table_versions",)}

    def tabs():
        return [json.dumps(x, default=str, sort_keys=True) for x in (
            app.api_scorecard(start_day="2026-11-01", end_day="2026-11-10", mode="sold"), app.api_revenue(year=2026),
            app.api_home(), app.api_source_revenue(year=2026, level="channel"))]
    app.cache.clear()
    tables, shown = everything_else(), tabs()
    versions = {r[0]: r[1] for r in conn.execute("SELECT name, v FROM table_versions")}
    # it only holds one lock, on its own table, and nothing in the module names another
    goalsales.refresh(app._settings, pull=pull([sale(f"n{i}", 900) for i in range(50)]))
    assert everything_else() == tables
    assert {r[0]: r[1] for r in conn.execute("SELECT name, v FROM table_versions")} == versions     # no saved result redone
    app.cache.clear()
    assert tabs() == shown


# --- saved goals ---
def test_months_set_by_hand_are_kept_and_the_rest_adjust(conn):
    seed(conn)
    r = goalbook.save(conn, YEAR, ME, {"active": 150_000, "manual_months": {"7": 30_000}, "manual_days": {}, "note": "Big July"}, "boss")
    assert r["months"][7] == 30_000 and sum(r["months"].values()) == 150_000 == r["active"]
    assert r["status"] == "Recommended" and r["edited"] == 1 and r["note"] == "Big July"


@pytest.mark.parametrize("body,say", [
    ({"active": "abc"}, "needs to be a number"), ({"active": 0}, "more than $0"), ({"active": -5}, "below 0"),
    ({"active": 100_000, "manual_months": {"1": 60_000, "2": 60_000}}, "leaves nothing for the other 10 months"),
    ({"active": 100_000, "manual_months": {str(m): 5_000 for m in range(1, 13)}}, "add up to $60,000"),
    ({"active": 100_000, "manual_days": {"2": 30}}, "February only has 28 days"),
    ({"active": 900_000_000}, "extra zero")])
def test_a_goal_that_cant_add_up_is_not_saved(conn, body, say):
    old = seed(conn)
    with pytest.raises(g.GoalError) as e:
        goalbook.save(conn, YEAR, ME, body, "boss", confirm=True)
    assert say in str(e.value)
    assert goalbook.get(conn, YEAR, ME) == old


def test_fewer_working_days_move_that_months_goal_to_the_others(conn):
    old = seed(conn)
    r = goalbook.save(conn, YEAR, ME, {"active": old["active"], "manual_days": {"9": 5}}, "boss")
    assert r["months"][9] < old["months"][9] / 3 and r["months"][10] > old["months"][10]
    assert sum(r["months"].values()) == old["active"]
    days = goalbook.Calendar(conn).days(r, 9)
    assert sum(days.values()) == pytest.approx(5)


def test_confirm_then_reset(conn):
    seed(conn)
    r = goalbook.save(conn, YEAR, ME, {"active": 130_000}, "boss", confirm=True)
    assert (r["status"], r["confirmed_by"]) == ("Confirmed", "boss") and r["confirmed_at"]
    r = goalbook.save(conn, YEAR, ME, {"active": 140_000}, "boss")            # a later edit doesn't take it away from the agent
    assert r["status"] == "Confirmed"
    r = goalbook.reset(conn, YEAR, ME, "boss")
    assert (r["active"], r["status"], r["edited"], r["confirmed_by"]) == (120_000, "Recommended", 0, None)
    h = goalbook.history(conn, YEAR, ME)
    assert [x["action"] for x in h] == ["reset", "edited", "confirmed", "recommended"]
    assert (h[0]["was"], h[0]["active"], h[0]["who"]) == (140_000, 120_000, "boss")


def test_a_first_goal_for_a_new_hire(conn):
    seed(conn)
    new = goalbook._missing(conn, YEAR)[0]
    with pytest.raises(g.GoalError, match="needs to be a number"):
        goalbook.add(conn, YEAR, new, "", "boss", date(YEAR, 1, 1))
    r = goalbook.add(conn, YEAR, new, "$240,000", "boss", date(YEAR, 1, 1))
    assert (r["active"], r["recommended"], r["status"]) == (240_000, 240_000, "Recommended")
    assert sum(r["months"].values()) == 240_000 and min(r["months"].values()) > 0
    assert new not in goalbook._missing(conn, YEAR)
    with pytest.raises(g.GoalError, match="already has"):
        goalbook.add(conn, YEAR, new, 1, "boss", date(YEAR, 1, 1))
    assert goalbook.history(conn, YEAR, new)[0]["action"] == "added"


def test_someone_added_during_the_year_has_no_earlier_months(conn, monkeypatch):
    seed(conn)
    monkeypatch.setattr(goalsales, "sold_by_day", lambda *a: {})
    r = goalbook.add(conn, YEAR, goalbook._missing(conn, YEAR)[0], 90_000, "boss", date(YEAR, 9, 1))
    assert r["months"][8] == 0 < r["months"][9] and sum(r["months"].values()) == 90_000


def test_the_year_shown_and_last_years_sales(app, conn):
    on = date(YEAR, 12, 30)
    seed(conn, year=YEAR), seed(conn, year=YEAR + 1)
    assert goalbook.goal_year(conn, on) == YEAR + 1                         # nothing confirmed this year: next year's are the ones in use
    t = goalbook.overview(conn, app._settings, YEAR + 1, on)
    assert t["years"] == [YEAR + 1]
    sold = sum(goalsales.sold_by_day(conn, YEAR, ME)[ME].values())
    assert sold > 0 and next(r for r in t["rows"] if r["agent"] == ME)["last_year"] == round(sold)
    goalbook.save(conn, YEAR, ME, {}, "boss", confirm=True)
    assert goalbook.goal_year(conn, on) == YEAR
    assert goalbook.overview(conn, app._settings, YEAR, on)["years"] == [YEAR, YEAR + 1]


def test_two_managers_editing_at_once(conn, monkeypatch):
    old = seed(conn)
    with conn:
        conn.execute("UPDATE agent_goals SET updated_at = 'later'")
    with pytest.raises(g.GoalError, match="Someone else changed"):
        goalbook.save(conn, YEAR, ME, {"active": 1, "version": old["updated_at"]}, "boss")


def sections(goal_scale=1.0, extra=()):
    """Two made-up agents with two full years, in goalplan's shape."""
    daily, agents = [], []
    for a, base, start in [("Old Hand", 4000, "2023-01-02"), ("Second Hand", 3000, "2023-01-02"), *extra]:
        agents.append([a, a, 1, "x", 1, "inbound", start, ""])
        d = max(date.fromisoformat(start), date(2025, 1, 1))
        while d <= date(2026, 12, 31):
            if d.weekday() < 5:
                daily.append([a, d.isoformat(), 1, base * goal_scale, 0, 0, 0])
            d += timedelta(days=1)
    leads = [["calls", y, w, 100] for y in (2025, 2026) for w in range(1, 53)]
    return {"META": [["ran", "2027-01-05 09:00 Pacific"], ["outbound", ""]], "AGENTS": agents, "DAILY": daily, "AUDIT_DAYS": [],
            "HOURS": [], "TIME_OFF": [], "LEADS": leads}


def test_recalculating_leaves_a_managers_goal_alone(app, conn):
    goalbook.recalculate(conn, app._settings, 2027, "boss", sections())
    a, b = goalbook.get(conn, 2027, "Old Hand"), goalbook.get(conn, 2027, "Second Hand")
    assert a["active"] == a["recommended"] and sum(a["months"].values()) == a["active"]
    goalbook.save(conn, 2027, "Old Hand", {"active": 777_000}, "boss")
    out = goalbook.recalculate(conn, app._settings, 2027, "boss", sections(1.3))
    a2, b2 = goalbook.get(conn, 2027, "Old Hand"), goalbook.get(conn, 2027, "Second Hand")
    assert a2["active"] == 777_000 and sum(a2["months"].values()) == 777_000 and a2["recommended"] > a["recommended"]
    assert b2["active"] == b2["recommended"] > b["active"]
    assert out["kept"] == 1 and out["changed"] == 2
    n = conn.execute("SELECT COUNT(*) FROM agent_goal_history").fetchone()[0]
    goalbook.recalculate(conn, app._settings, 2027, "boss", sections(1.3))              # nothing new: nothing logged
    assert conn.execute("SELECT COUNT(*) FROM agent_goal_history").fetchone()[0] == n


def test_new_hire_with_no_sales_yet():
    t = goalplan.recommend(sections(extra=[("Brand New", 0, "2027-03-01")]), 2027)
    r = next(x for x in t["rows"] if x["agent"] == "Brand New")
    assert r["confidence"] == "Provisional" and "a manager should set this" in r["reason"]
    assert r["months"][1] == r["months"][2] == 0 < r["months"][3] and sum(r["months"].values()) == r["goal"]
    full = next(x for x in t["rows"] if x["agent"] == "Old Hand")
    assert r["goal"] < full["goal"]


def test_lead_volume_down_changes_nothing(app, conn, monkeypatch):
    seed(conn, year=2027)

    def down(*a):
        raise RuntimeError("no Genesys")
    monkeypatch.setitem(goalplan.SECTIONS, "LEADS", down)
    with pytest.raises(g.GoalError, match="Nothing was changed"):
        goalbook.recalculate(conn, app._settings, 2027, "boss")
    assert conn.execute("SELECT COUNT(*) FROM agent_goals").fetchone()[0] == 1


def test_a_year_missing_from_the_lead_report_stops_the_calculation():
    s = sections()
    s["LEADS"] = [r for r in s["LEADS"] if r[1] == 2026]
    with pytest.raises(g.GoalError, match="2025 came back incomplete"):
        goalplan.recommend(s, 2027)


def test_collecting_from_the_dashboards_own_records(app, conn, monkeypatch, override_settings, tmp_path):
    override_settings(commissions_db=str(tmp_path / "no_payroll.sqlite"))
    monkeypatch.setitem(goalplan.SECTIONS, "LEADS", lambda *a: [["calls", y, w, 100] for y in (2025, 2026) for w in range(1, 53)])
    s, warn = goalplan.collect(conn, app._settings)
    assert {r[0] for r in s["AGENTS"]} >= {ME, OUTBOUND} and s["DAILY"]
    assert len(goalplan.recommend(s, 2027)["rows"]) >= 8


# --- where an agent stands ---
def cal(conn, off=(), weeks=None):
    c = goalbook.Calendar(conn)
    c.off, c.weeks = {ME: {d: "pto" for d in off}}, weeks or {}
    return c


def test_standing_on_a_work_day(conn):
    r = seed(conn)
    s = goalbook.standing(r, cal(conn), {TODAY: 300.0, date(2026, 11, 3): 1000.0, date(2026, 2, 3): 5000.0}, TODAY)
    left = sum(1 for d in g.month_days(2026, 11) if d >= TODAY and d.weekday() < 5)
    assert s["today"]["works"] and s["today"]["needed"] == round((r["months"][11] - 1000) / left)
    assert s["today"]["sold"] == 300 and s["today"]["to_go"] == s["today"]["needed"] - 300
    assert s["month"]["sold"] == 1300 and s["ytd"]["sold"] == 6300 and s["ytd"]["goal"] == 120_000
    assert [m["sold"] for m in s["months"]][10:] == [1300, None]
    assert s["earnings"] is None


def test_standing_on_a_day_off_shows_the_next_working_day(conn):
    s = goalbook.standing(seed(conn), cal(conn, off=["2026-11-10", "2026-11-11"]), {}, TODAY)
    assert not s["today"]["works"] and s["today"]["day"] == "2026-11-12" and s["today"]["needed"] > 0


def test_last_day_off_of_the_month_looks_at_next_month(conn):
    r = seed(conn)
    s = goalbook.standing(r, cal(conn), {}, date(2026, 10, 31))             # a Saturday
    assert s["today"]["day"] == "2026-11-02" and s["month"]["days_left"] == 0 and s["month"]["needed_per_day"] is None
    assert s["today"]["needed"] == round(r["months"][11] / 21)


def test_posted_schedule_beats_the_usual_week(conn):
    mon = date(2026, 11, 9)
    r = seed(conn)
    c = cal(conn, weeks={mon: {ME: ["9-5", "", "9-5", "", "", "9-5", ""], OTHER: ["9-5"] * 7}})
    s = goalbook.standing(r, c, {}, TODAY)
    assert not s["today"]["works"] and s["today"]["day"] == "2026-11-11"
    assert date(2026, 11, 14) in c.days(r, 11) and date(2026, 11, 13) not in c.days(r, 11)
    c = cal(conn, weeks={mon: {OTHER: ["9-5"] * 7}})                       # someone who is never on the schedule
    assert goalbook.standing(r, c, {}, TODAY)["today"]["works"]


def test_goal_hit_and_before_the_year_starts(conn):
    r = seed(conn)
    s = goalbook.standing(r, cal(conn), {date(2026, 11, 2): 50_000.0}, TODAY)
    assert s["month"]["hit"] and s["today"]["needed"] == 0 and s["today"]["to_go"] == 0
    r = seed(conn, year=2027)
    s = goalbook.standing(r, cal(conn), {}, TODAY)
    assert s["phase"] == "before" and s["today"]["day"] == "2027-01-01" and s["month"]["n"] == 1 and s["month"]["needed_per_day"] > 0


# --- estimated income ---------------------------------------------------------------
@pytest.fixture()
def payroll(app, conn, override_settings, tmp_path):
    """A made-up commissions database: ends(state, rate) for each of ME's
    settled sales, everyone else's vest at 9%."""
    def make(ends):
        db = tmp_path / "pay.sqlite"
        db.unlink(missing_ok=True)
        c = sqlite3.connect(db)
        c.execute("CREATE TABLE sub_status (subscription_id TEXT PRIMARY KEY, state TEXT, rate REAL)")
        for r in conn.execute("SELECT subscription_id, sold_by FROM subscriptions"):
            c.execute("INSERT INTO sub_status VALUES (?,?,?)", (r[0], *(ends if str(r[1]) in ids else ("vested", 0.09))))
        c.commit()
        c.close()
        goalpay._cache.clear()
        override_settings(commissions_db=str(db))
        return app._settings
    ids = goalplan.seller_ids(conn, ME)
    yield make
    goalpay._cache.clear()


def kept(conn, settings, who=ME):
    return goalpay.measured(conn, settings, TODAY)["kept"][who]


def test_commission_follows_how_sales_ended(conn, payroll, monkeypatch):
    monkeypatch.setattr(goalpay, "TEAM_SALES", 0)                          # only the agent's own record
    assert kept(conn, payroll(("vested", 0.09)))["net"] == pytest.approx(0.09)
    half = kept(conn, payroll(("half_kept_fee_paid", 0.03)))               # card gone since: half of the 9% it was paid at
    assert 0.025 < half["net"] < 0.045 and half["half"] == 1                # a few of these are renewals, paid at 5%
    assert kept(conn, payroll(("clawed_back", 0.03)))["net"] == 0
    assert kept(conn, payroll(("vested", 0.05)))["net"] == pytest.approx(0.05)
    assert kept(conn, payroll(("excluded_moved", 0.09)))["full"] == 1


def test_a_few_sales_lean_on_the_team(conn, payroll):
    k = kept(conn, payroll(("clawed_back", 0.09)))
    assert 0 < k["net"] < kept(conn, payroll(("clawed_back", 0.09)), OTHER)["net"]
    assert k["full"] + k["half"] + k["lost"] == pytest.approx(1)


def test_income_is_commission_plus_hours(conn, payroll, monkeypatch):
    s, r = payroll(("vested", 0.09)), seed(conn)
    monkeypatch.setattr(goalpay, "_hours", lambda *a: {ME: 7.0, "": 6.0})
    e = goalpay.estimate(conn, s, r, TODAY)
    days = sum(r["calc"]["days"].values())
    assert e["hourly"] == round(days * 70, -2) and e["amount"] == e["commission"] + e["hourly"] and e["wage"] == 10
    assert e["commission"] == round(120_000 * kept(conn, s)["net"], -2) and e["note"].startswith("Estimated only")
    store.set_config(conn, "goal_wages", json.dumps({ME: 15}))
    try:
        assert goalpay.estimate(conn, s, r, TODAY)["hourly"] == round(days * 105, -2)
    finally:
        with conn:
            conn.execute("DELETE FROM app_config WHERE key = 'goal_wages'")
    assert goalpay.estimate(conn, s, {**r, "agent": OUTBOUND}, TODAY)["commission"] == 3600         # flat 3%
    assert goalpay.estimate(conn, s, {**r, "agent": OUTBOUND}, TODAY)["hourly"] is None


def test_no_payroll_records_hides_the_income(conn, app, override_settings, tmp_path):
    override_settings(commissions_db=str(tmp_path / "nothing.sqlite"))
    goalpay._cache.clear()
    assert goalpay.estimate(conn, app._settings, seed(conn), TODAY) is None
    assert not (tmp_path / "nothing.sqlite").exists()



# --- who may see what ---
@pytest.fixture()
def login(app, conn, override_settings):
    override_settings(app_password="wall-on")
    made = []

    def make(kind="staff", agent=None, permissions=(), status="active"):
        token = f"goal-session-{len(made)}"
        cur = conn.execute("INSERT INTO users (email, name, kind, agent, permissions, is_owner, status) VALUES (?,?,?,?,?,0,?)",
                           (f"goal{len(made)}@example.test", "Goal User", kind, agent, json.dumps(list(permissions)), status))
        now = sample_data.NOW.isoformat()
        conn.execute("INSERT INTO sessions (token_hash, user_id, created_at, last_seen_at, expires_at) VALUES (?,?,?,?,?)",
                     (auth._hash(token), cur.lastrowid, now, now, "2027-06-01T00:00:00+00:00"))
        conn.commit()
        made.append(cur.lastrowid)
        client = TestClient(app.app)
        client.cookies.set(auth.SESSION_COOKIE, token)
        return client

    yield make
    for uid in made:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
        conn.execute("DELETE FROM users WHERE id = ?", (uid,))
    conn.commit()
    auth.forget_cached_sessions()


@pytest.fixture()
def no_pull(monkeypatch):
    monkeypatch.setattr(goalsales.refresh, "__defaults__", (False, pull([])))


MANAGER_CALLS = [("GET", "/api/goals"), ("GET", f"/api/goals/agent?agent=Blake%20Rivers&year={YEAR}"),
                 ("POST", "/api/goals/preview"), ("POST", "/api/goals/save"), ("POST", "/api/goals/reset"),
                 ("POST", "/api/goals/visible"), ("POST", "/api/goals/add")]


def test_an_agent_only_ever_gets_their_own_goal(conn, login, no_pull):
    seed(conn, ME, 120_000, "Confirmed")
    seed(conn, OTHER, 990_000, "Confirmed")
    me = login("agent", ME, [*auth.ISA_TAB_KEYS, "me.goals"])
    for r in (me.get("/api/my/goals"), me.get("/api/my/goals?as_agent=Blake%20Rivers"),
              me.post("/api/my/goals/refresh?as_agent=Blake%20Rivers", json={"agent": OTHER, "as_agent": OTHER})):
        assert r.status_code == 200 and r.json()["agent"] == ME == r.json()["goal"]["agent"]
        assert r.json()["goal"]["ytd"]["goal"] == 120_000
        assert OTHER not in r.text and "990000" not in r.text and "recommended" not in r.text.lower()
    body = {"agent": ME, "year": YEAR, "active": 1, "on": True, "confirm": True}
    for method, path in MANAGER_CALLS:
        assert me.request(method, path, json=body if method == "POST" else None).status_code == 403, path
    assert goalbook.get(conn, YEAR, ME)["active"] == 120_000


def test_my_goals_is_off_until_switched_on(conn, login, no_pull):
    seed(conn, ME, status="Confirmed")
    assert "me.goals" not in auth.ISA_TAB_KEYS and "me.goals" not in auth.OUTBOUND_TAB_KEYS
    me = login("agent", ME, auth.ISA_TAB_KEYS)
    assert "me.goals" not in me.get("/api/my/tabs").json()["tabs"]
    assert me.get("/api/my/goals").status_code == 403 and me.post("/api/my/goals/refresh").status_code == 403
    boss = login("staff", None, ["settings.goals"])
    assert boss.post("/api/goals/visible", json={"agent": ME, "on": True}).json()["ok"]
    assert me.get("/api/my/goals").json()["goal"] and me.get("/api/my/tabs").json()["tabs"] == [*auth.ISA_TAB_KEYS, "me.goals"]
    boss.post("/api/goals/visible", json={"agent": ME, "on": False})
    assert me.get("/api/my/goals").status_code == 403
    assert "doesn't have a login" in boss.post("/api/goals/visible", json={"agent": THIRD, "on": True}).json()["error"]


def test_nobody_but_a_manager_sees_an_unconfirmed_goal(conn, login, no_pull):
    seed(conn, ME)
    me, boss = login("agent", ME, ["me.goals"]), login("staff", None, ["settings.goals"])
    assert me.get("/api/my/goals").json() == {"agent": ME, "year": YEAR, "goal": None}
    d = boss.get("/api/my/goals?as_agent=Avery%20Stone").json()
    assert d["goal"]["ytd"]["goal"] == 120_000 and d["hidden_why"] == "not confirmed"
    boss.post("/api/goals/save", json={"agent": ME, "year": YEAR, "active": 125_000, "confirm": True})
    assert me.get("/api/my/goals").json()["goal"]["ytd"]["goal"] == 125_000


def test_staff_without_the_goals_key_get_nothing(conn, login):
    seed(conn, ME, status="Confirmed")
    mgr = login("staff", None, auth.PRESETS["Manager"])
    for method, path in MANAGER_CALLS + [("GET", "/api/my/goals?as_agent=Avery%20Stone")]:
        assert mgr.request(method, path, json={} if method == "POST" else None).status_code == 403, path


def test_todays_admins_stay_admins(app):
    assert "settings.goals" in auth.ALL_KEYS and "settings.goals" not in auth.ADMIN_KEYS + auth.PRESETS["Manager"]


def test_a_goals_manager_previews_that_tab_only(conn, login):
    boss = login("staff", None, ["settings.goals"])
    assert boss.get("/api/my/tabs?as_agent=Avery%20Stone").json()["tabs"] == ["me.goals"]
    assert boss.get("/api/my/ytd?as_agent=Avery%20Stone").status_code == 403


def test_the_manager_table_and_form(conn, login):
    seed(conn, ME, 120_000)
    login("agent", OTHER, ["me.numbers"], status="disabled")             # left the team
    boss = login("staff", None, ["settings.goals"])
    d = boss.get("/api/goals").json()
    assert [r["agent"] for r in d["rows"]] == [ME] and d["rows"][0]["visible"] is None and d["total"] == 120_000
    assert THIRD in d["missing"] and OTHER not in d["missing"]
    f = boss.get(f"/api/goals/agent?agent=Avery%20Stone&year={YEAR}").json()
    assert sum(m["goal"] for m in f["months"]) == 120_000 and f["history"]
    p = boss.post("/api/goals/preview", json={"agent": ME, "year": YEAR, "active": 100_000, "manual_months": {"7": 9_000}}).json()
    assert p["months"]["7"] == 9_000 and sum(p["months"].values()) == 100_000 and goalbook.get(conn, YEAR, ME)["active"] == 120_000
    bad = boss.post("/api/goals/save", json={"agent": ME, "year": YEAR, "active": 1000, "manual_months": {"7": 9_000}})
    assert bad.status_code == 400 and "leaves nothing" in bad.json()["error"]
    assert boss.post("/api/goals/save", json={"nope": 1}).status_code == 400
