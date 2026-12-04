"""The outbound agents' page: reading the payroll workbooks, and who may see it.

Workbooks here are built on the spot with made-up names and numbers (real
customer and commission detail never goes into git).
"""
from __future__ import annotations

import base64
import io
import json
import sqlite3
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from isadash import auth, outbound_pay

NOW = "2026-11-10T20:00:00+00:00"
HEAD = ["Customer ID", "Customer", "Subscription", "Active", "Sales Rep", "Date Sold",
        "Initial Service Date", "Status", "APay", "Balance", "Contract",
        "Initial Service Price", "Recurring", "Services", "Contract Value", "Service Plan",
        "Card/Account Number", "Card/Bank Type", "Card/Account Holder's Name"]


def _manual_sheet(ws, rep, sales, bonus_rows=(), header_row=21, write_totals=True):
    """A hand-run sheet: header part-way down, Commission Paid / Bonses and
    Incentives / TOTAL in columns N:O underneath (numbers, not formulas)."""
    for j, h in enumerate(HEAD, 1):
        ws.cell(row=header_row, column=j, value=h)
    r = header_row + 1
    for cid, cv, sold in sales:
        row = [cid, "Doe, Pat", "QUARTERLY PEST", "Yes", rep, datetime.fromisoformat(sold),
               datetime.fromisoformat(sold), "Serviced", "CC", 0, 12, 49, 33, 4, cv, "No",
               4242, "Visa", "Pat Doe"]
        for j, v in enumerate(row, 1):
            ws.cell(row=r, column=j, value=v)
        r += 1
    comm = round(0.03 * sum(cv for _, cv, _ in sales), 4)
    r += 3
    ws.cell(row=r, column=14, value="Commission Paid")
    ws.cell(row=r, column=15, value=comm if write_totals else None)
    r += 2
    ws.cell(row=r, column=14, value="Bonses and Incentives")
    first = True
    for amt in bonus_rows:
        if first:
            ws.cell(row=r, column=15, value=amt)
            first = False
        else:
            r += 1
            ws.cell(row=r, column=15, value=amt)
    r += 3
    ws.cell(row=r, column=14, value="TOTAL ")
    if write_totals:
        ws.cell(row=r, column=15, value=comm + sum(bonus_rows))
    return comm


def _workbook_bytes(sheets) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for title, rep, sales, bonus in sheets:
        _manual_sheet(wb.create_sheet(title), rep, sales, bonus)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize("title,end", [
    ("93026-102726", "2026-10-27"), ("831-929", "2026-09-29"), ("728-830", "2026-08-30"),
    ("09302026 - 10272026", "2026-10-27"), ("Start - 62926", "2026-06-29"),
    ("1126-52826", "2026-05-28"), ("Sheet1", None), ("1-15", None)])
def test_a_sheet_name_maps_to_its_manual_pay_date(title, end):
    assert outbound_pay.manual_end(title) == end


def test_a_manual_sheet_reads_lines_bonuses_and_totals_without_card_details():
    wb = Workbook()
    ws = wb.active
    comm = _manual_sheet(ws, "Robin Vale", [(1001, 400.0, "2026-09-02"), (1002, 600.0, "2026-09-10")],
                         bonus_rows=(25.0, 10.0))
    p = outbound_pay.parse_sheet(ws)
    assert p["rep"] == "Robin Vale"
    assert [x["customer_id"] for x in p["lines"]] == ["1001", "1002"]
    assert p["lines"][0]["amount"] == 12.0 and p["lines"][1]["sold"] == "2026-09-10"
    assert p["commission"] == round(comm, 2) == 30.0
    assert p["bonus"] == 35.0 and p["total"] == 65.0
    # card number, card type and card holder are never read
    assert all(set(x) == {"customer_id", "customer", "service", "sold", "initial", "cv", "amount", "note"}
               for x in p["lines"])


def test_an_app_workbook_with_formula_totals_is_recomputed():
    wb = Workbook()
    ws = wb.active
    _manual_sheet(ws, "Robin Vale", [(2001, 500.0, "2026-11-02")], bonus_rows=(10.0,),
                  header_row=5, write_totals=False)
    p = outbound_pay.parse_sheet(ws)
    assert p["commission"] == 15.0 and p["bonus"] == 10.0 and p["total"] == 25.0


def test_import_matches_a_nickname_and_starts_the_first_sheet_on_the_roster_date():
    data = _workbook_bytes([
        ("Start - 62926", "Robin Vale", [(3001, 300.0, "2026-06-20")], ()),
        ("630-727", "Robin Vale", [(3002, 700.0, "2026-07-01")], (40.0,)),
    ])
    plan = outbound_pay.plan_import(data, ["Robin A Vale", "Sam Hill"], {"Robin A Vale": "2026-06-08"})
    assert plan["agent"] == "Robin A Vale" and plan["problems"] == []
    assert [(p["start"], p["end"]) for p in plan["periods"]] == [
        ("2026-06-08", "2026-06-29"), ("2026-06-30", "2026-07-27")]
    assert plan["periods"][1]["total"] == 61.0


def test_import_refuses_someone_who_is_not_on_the_outbound_team():
    data = _workbook_bytes([("831-929", "Avery Stone", [(4001, 300.0, "2026-09-01")], ())])
    assert "error" in outbound_pay.plan_import(data, ["Robin Vale"], {})


def test_reimporting_replaces_an_agents_history(tmp_path):
    conn = sqlite3.connect(tmp_path / "t.sqlite")
    conn.row_factory = sqlite3.Row
    one = outbound_pay.plan_import(_workbook_bytes(
        [("831-929", "Robin Vale", [(5001, 100.0, "2026-09-01")], ())]), ["Robin Vale"], {})
    outbound_pay.save_import(conn, one, "test")
    two = outbound_pay.plan_import(_workbook_bytes(
        [("831-929", "Robin Vale", [(5001, 100.0, "2026-09-01"), (5002, 200.0, "2026-09-03")], ()),
         ("93026-102726", "Robin Vale", [(5003, 300.0, "2026-10-01")], ())]), ["Robin Vale"], {})
    outbound_pay.save_import(conn, two, "test")
    got = outbound_pay.manual_periods(conn, "Robin Vale")
    assert [(p["end"], p["accounts"], p["total"]) for p in got] == [
        ("2026-10-27", 1, 9.0), ("2026-09-29", 2, 9.0)]
    assert outbound_pay.summary(conn)[0]["periods"] == 2


# ---------------------------------------------------------------- access --

@pytest.fixture()
def login(app, override_settings):
    override_settings(app_password="wall-on")
    db = app._settings.db_path
    made = []

    def make(kind="staff", agent=None, permissions=()):
        token = f"ob-session-{len(made)}"
        c = sqlite3.connect(db)
        cur = c.execute(
            "INSERT INTO users (email, name, kind, agent, permissions, is_owner, status) "
            "VALUES (?,?,?,?,?,0,'active')",
            (f"ob{len(made)}@example.test", f"Ob User {len(made)}", kind, agent,
             json.dumps(list(permissions))))
        c.execute("INSERT INTO sessions (token_hash, user_id, created_at, last_seen_at, expires_at) "
                  "VALUES (?,?,?,?,?)",
                  (auth._hash(token), cur.lastrowid, NOW, NOW, "2027-06-01T00:00:00+00:00"))
        c.commit()
        c.close()
        made.append(cur.lastrowid)
        client = TestClient(app.app)
        client.cookies.set(auth.SESSION_COOKIE, token)
        return client

    yield make
    c = sqlite3.connect(db)
    for uid in made:
        c.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
        c.execute("DELETE FROM users WHERE id = ?", (uid,))
    c.commit()
    c.close()
    auth.forget_cached_sessions()


RANGE = "start_day=2026-10-11&end_day=2026-10-24"


def test_an_outbound_login_gets_its_page_against_the_outbound_team(app, login):
    ob = login(kind="agent", agent="Robin Vale", permissions=["me.outbound"])
    assert ob.get("/api/my/tabs").json()["tabs"] == ["me.outbound"]
    d = ob.get(f"/api/my/outbound/metrics?{RANGE}").json()
    assert [r["agent"] for r in d["rows"]] == ["Robin Vale"]
    assert {r["agent"] for r in d["everyone"]} == {"Robin Vale"}      # the outbound team only
    assert "calls_made" in d["rows"][0] and "total_obs" in d["rows"][0]
    assert ob.get("/api/my/ytd").status_code == 200
    assert ob.get("/api/my/outbound/payroll").json()["agent"] == "Robin Vale"
    # none of the inside-sales pages
    assert ob.get(f"/api/my/scorecard?{RANGE}").status_code == 403
    assert ob.get("/api/my/payroll/periods").status_code == 403
    assert ob.get("/api/my/schedule").status_code == 403


def test_an_inside_sales_login_cannot_open_the_outbound_page(login):
    isa = login(kind="agent", agent="Avery Stone", permissions=list(auth.ISA_TAB_KEYS))
    assert isa.get(f"/api/my/outbound/metrics?{RANGE}").status_code == 403
    assert isa.get("/api/my/outbound/payroll").status_code == 403
    # even if someone ticked the box, the page is only for the outbound team
    odd = login(kind="agent", agent="Avery Stone", permissions=["me.outbound"])
    assert odd.get("/api/my/outbound/payroll").status_code == 403


def test_only_payroll_runners_can_upload_history(login):
    data = base64.b64encode(_workbook_bytes(
        [("831-929", "Robin Vale", [(6001, 100.0, "2026-09-01")], ())])).decode()
    viewer = login(permissions=["payroll.downloads"])
    assert viewer.post("/api/commissions/outbound/import", json={"data": data}).status_code == 403
    runner = login(permissions=["payroll.run"])
    d = runner.post("/api/commissions/outbound/import", json={"data": data}).json()
    assert d["agent"] == "Robin Vale" and not d.get("saved")


def test_an_app_run_workbook_is_read_per_agent(tmp_path):
    """The engine's layout: a Summary, then a sheet per agent titled in A1
    ('Sold Subscriptions — Name'), header on row 5, formula totals, one
    bonus per row under 'Bonuses and Incentives'."""
    wb = Workbook()
    wb.active.title = "Summary"
    for agent, sales, bonuses in (("Robin Vale", [(8001, 468.0), (8002, 404.0)], [10.0, 5.0]),
                                  ("Sam Hill", [(8003, 700.0)], [0.0])):
        ws = wb.create_sheet(agent)
        ws["A1"] = f"Sold Subscriptions — {agent}"
        for j, h in enumerate(HEAD + ["Note"], 1):
            ws.cell(row=5, column=j, value=h)
        r = 6
        for cid, cv in sales:
            ws.cell(row=r, column=1, value=cid)
            ws.cell(row=r, column=15, value=cv)
            ws.cell(row=r, column=20, value="Outbound split" if cid == 8002 else "")
            r += 1
        r += 2
        ws.cell(row=r, column=14, value="Commission Paid")
        ws.cell(row=r, column=15, value=f"=0.03*(SUM(O6:O{r - 3}))")
        r += 2
        ws.cell(row=r, column=14, value="Bonuses and Incentives")
        for b in bonuses:
            ws.cell(row=r, column=15, value=b)
            r += 1
        ws.cell(row=r + 1, column=14, value="TOTAL")
        ws.cell(row=r + 1, column=15, value="=SUM(O1:O2)")
    path = tmp_path / "run.xlsx"
    wb.save(path)
    robin = outbound_pay.app_period(path, "Robin Vale")
    assert (robin["commission"], robin["bonus"], robin["total"]) == (26.16, 15.0, 41.16)
    assert robin["lines"][1]["note"] == "Outbound split"
    assert outbound_pay.app_period(path, "Sam Hill")["total"] == 21.0
    assert outbound_pay.app_period(path, "Nobody Here") is None


def test_a_login_spelled_differently_from_the_payroll_still_finds_its_pay(tmp_path):
    """FieldRoutes and the payroll roster say 'Micah Guzman'; the login says
    'Micah De Guzman'. Both the uploaded history and the run sheet must be found."""
    conn = sqlite3.connect(tmp_path / "t.sqlite")
    conn.row_factory = sqlite3.Row
    plan = outbound_pay.plan_import(_workbook_bytes(
        [("831-929", "Micah Guzman", [(9001, 100.0, "2026-09-01")], ())]),
        ["Micah Guzman", "Seyj Dungao"], {})
    assert plan["agent"] == "Micah Guzman"
    outbound_pay.save_import(conn, plan, "test")
    assert len(outbound_pay.manual_periods(conn, "Micah De Guzman")) == 1
    assert outbound_pay.manual_periods(conn, "Seyj Dungao") == []

    wb = Workbook()
    wb.active.title = "Summary"
    ws = wb.create_sheet("Micah Guzman")
    ws["A1"] = "Sold Subscriptions — Micah Guzman"
    for j, h in enumerate(HEAD, 1):
        ws.cell(row=5, column=j, value=h)
    ws.cell(row=6, column=1, value=9002)
    ws.cell(row=6, column=15, value=500.0)
    path = tmp_path / "run.xlsx"
    wb.save(path)
    assert outbound_pay.app_period(path, "Micah De Guzman")["commission"] == 15.0
    assert outbound_pay.app_period(path, "Seyj Dungao") is None
