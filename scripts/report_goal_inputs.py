"""Inputs for the 2027 agent goals (READ-ONLY).

Prints plain CSV sections the goal calculation is built and checked from:

  ## META        when it ran, newest sale, newest audit day
  ## AGENTS      tracked agents: flags, team, commission role, start dates
  ## LOGINS      agent logins: agent, status, tabs (no email addresses)
  ## DAILY       agent, Pacific day, sales, revenue split into new / IS + bad
                 debt renewals / other renewals / upsells
  ## AUDIT_DAYS  agent, month, days with an audited call
  ## HOURS       agent, month, source, days, hours
  ## TIME_OFF    agent, start, end, kind, status (no notes)
  ## WEEKS       schedule-builder weeks and whether each is published
  ## SHIFTS      agent, month, scheduled days in the builder
  ## SHEET_WEEKS weeks still on the old schedule sheet
  ## PAY         rep, period end, kind, amount (totals only, no accounts)
  ## LEADS       kind, year, week number, count

No customer details. Opens every database read-only and writes nothing.

    .venv/bin/python scripts/report_goal_inputs.py [--no-network]
"""
from __future__ import annotations

import csv
import json
import sqlite3
import sys
from pathlib import Path

APP = Path("/home/isdash/brooks-is-dash")
if not APP.exists():  # local checkout
    APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP / "src"))

from isadash import goalplan as gp  # noqa: E402
from isadash.config import load_settings  # noqa: E402

w = csv.writer(sys.stdout, lineterminator="\n")


def ro(path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def section(name: str, header: list[str], rows) -> None:
    """One section; a missing table or feed is reported, never hidden."""
    print(f"## {name}")
    w.writerow(header)
    try:
        for r in rows():
            w.writerow(list(r))
    except Exception as e:                    # noqa: BLE001
        w.writerow(["ERROR", type(e).__name__, str(e)[:200]])


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    s = load_settings()
    conn = ro(s.db_path)

    section("META", ["key", "value"], lambda: gp.read_meta(conn, s))
    section("AGENTS", ["agent", "fr_name", "active", "team", "fr_ids", "commission_role",
                       "is_start_date", "hr_start_date", "employment_type", "weekly_hours"], lambda: gp.read_agents(conn, s))
    section("LOGINS", ["agent", "status", "tabs"], lambda: (
        [r["agent"], r["status"], " ".join(json.loads(r["permissions"] or "[]"))]
        for r in conn.execute("SELECT agent, status, permissions FROM users WHERE kind = 'agent' ORDER BY agent")))
    section("DAILY", ["agent", "day", "sales_ex_upsell", "new", "is_or_bad_debt_renewal",
                      "other_renewal", "upsell"], lambda: gp.read_daily(conn, s))
    section("AUDIT_DAYS", ["agent", "month", "days"], lambda: gp.read_audit_days(conn, s))
    section("HOURS", ["agent", "month", "source", "days", "hours"], lambda: gp.read_hours(conn, s))
    section("TIME_OFF", ["agent", "start", "end", "kind", "status"], lambda: gp.read_time_off(conn, s))
    section("WEEKS", ["monday", "published"], lambda: conn.execute(
        "SELECT monday, published FROM schedule_weeks ORDER BY 1"))
    section("SHIFTS", ["agent", "month", "days"], lambda: conn.execute(
        "SELECT agent, substr(day,1,7), COUNT(*) FROM shifts GROUP BY 1, 2 ORDER BY 1, 2"))

    section("PAY", ["rep", "period", "kind", "amount"], lambda: gp.read_pay(conn, s))

    if "--no-network" in sys.argv:
        return

    def sheet_weeks():
        from isadash import schedule
        for monday, people in sorted(schedule.website_schedule(s)["weeks"].items()):
            yield [monday, len(people)]
    section("SHEET_WEEKS", ["monday", "people"], sheet_weeks)

    section("LEADS", ["kind", "year", "week", "count"], lambda: gp.read_leads(conn, s))


if __name__ == "__main__":
    main()
