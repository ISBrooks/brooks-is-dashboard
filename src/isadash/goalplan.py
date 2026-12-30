"""Recommended goals: gathers the history and runs it through goals.py.

`collect` reads the dashboard's own records (read-only) into plain sections;
`recommend` turns sections into one recommended goal per agent. The review
scripts print and read the same sections (scripts/report_goal_inputs.py,
scripts/goal_table.py), so the table Dallin approved and the goals the
dashboard saves come from one calculation.
"""
from __future__ import annotations

import calendar
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

from . import goals as g

PACIFIC = ZoneInfo("America/Los_Angeles")
FROM = "2024-01-01"
# the same lists as api/common.py
UPSELL = {"MOSQUITO UPSELL CAMPAIGN", "UPSELL", "BOUNCED CHECK FEE"}
RENEWAL = {"ZOLD - RENEWAL", "ZOLDZ - RENEWAL", "RATE RAISE RENEWAL", "RENEWAL - IN CONTRACT",
           "RENEWAL - NO CONTRACT", "RENEWAL - OUT OF CONTRACT"}
OWN_RENEWAL = {"INSIDE SALES RENEWAL", "BAD DEBT RENEWAL"}
PAY_NAMES = {"Micah De Guzman": "Micah Guzman"}        # payroll's spelling of a name


# --- reading ------------------------------------------------------------------
def seller_ids(conn, name: str | None = None) -> dict[str, str]:
    """{FieldRoutes employee id: agent} for tracked agents, as on IS #'s."""
    q, args = "SELECT genesys_name, fr_employee_id FROM agent_map WHERE scorecard = 1 AND fr_employee_id IS NOT NULL", ()
    if name is not None:
        q, args = q + " AND genesys_name = ?", (name,)
    return {fid.strip(): r["genesys_name"] for r in conn.execute(q, args) for fid in r["fr_employee_id"].split(",")}


def read_meta(conn, settings):
    return [["ran", f"{datetime.now(PACIFIC):%Y-%m-%d %H:%M} Pacific"],
            ["newest_sale_utc", conn.execute("SELECT MAX(date_added_utc) FROM subscriptions").fetchone()[0]],
            ["newest_audit_day", conn.execute("SELECT MAX(date) FROM audit_daily").fetchone()[0]],
            ["outbound", "; ".join(settings.outbound_agents)]]


def read_agents(conn, settings):
    def by_name(sql):
        try:
            return {r[0]: tuple(r)[1:] for r in conn.execute(sql)}
        except sqlite3.OperationalError:
            return {}
    role = by_name("SELECT name, role, start_date FROM commission_roster")
    hr = by_name("SELECT agent, start_date, employment_type, weekly_hours FROM agent_hr")
    for r in conn.execute("SELECT genesys_name, fr_name, scorecard, active, team, fr_employee_id "
                          "FROM agent_map WHERE scorecard = 1 AND genesys_name IS NOT NULL ORDER BY genesys_name"):
        yield [r["genesys_name"], r["fr_name"], r["active"], r["team"],
               len((r["fr_employee_id"] or "").split(",")) if r["fr_employee_id"] else 0,
               *role.get(r["genesys_name"], ("", "")), *hr.get(r["genesys_name"], ("", "", ""))]


def read_daily(conn, settings):
    """agent, Pacific day, sales, revenue split into new / IS + bad debt
    renewals / other renewals / upsells"""
    who = seller_ids(conn)
    out: dict = defaultdict(lambda: [0, 0.0, 0.0, 0.0, 0.0])
    for r in conn.execute("SELECT sold_by, date_added_utc, contract_value, source FROM subscriptions "
                          "WHERE date_added_utc >= ? AND initial_status IN ('Completed','Pending')", (FROM,)):
        name = who.get(str(r["sold_by"]))
        if not name:
            continue
        day = datetime.fromisoformat(r["date_added_utc"]).astimezone(PACIFIC).date().isoformat()
        src = (r["source"] or "").upper()
        col = 4 if src in UPSELL else 3 if src in RENEWAL else 2 if src in OWN_RENEWAL else 1
        k = out[(name, day)]
        k[0] += col != 4
        k[col] += r["contract_value"] or 0.0
    for (name, day), k in sorted(out.items()):
        yield [name, day, k[0], *(round(x, 2) for x in k[1:])]


def read_audit_days(conn, settings):
    return conn.execute("SELECT agent, substr(date,1,7), COUNT(DISTINCT date) FROM audit_daily "
                        "WHERE date >= ? AND (qualified > 0 OR sales > 0) GROUP BY 1, 2 ORDER BY 1, 2", (FROM,))


def read_hours(conn, settings):
    return conn.execute("SELECT agent, substr(day,1,7), source, SUM(hours > 0), ROUND(SUM(hours),1) FROM agent_hours "
                        "GROUP BY 1, 2, 3 ORDER BY 1, 2")


def read_time_off(conn, settings):
    return conn.execute("SELECT agent, start_day, end_day, kind, status FROM time_off_requests "
                        "WHERE status IN ('approved','pending') ORDER BY 1, 2")


def read_pay(conn, settings):
    c = sqlite3.connect(f"file:{Path(settings.commissions_db).as_posix()}?mode=ro", uri=True)
    try:
        yield from c.execute("SELECT rep, period, 'manual paid', ROUND(SUM(commission),2) FROM manual_paid GROUP BY 1, 2")
        yield from c.execute("SELECT rep, period_end, 'manual deducted', ROUND(SUM(amount),2) "
                             "FROM manual_deducted WHERE period_end >= '2024-12-28' GROUP BY 1, 2")
        yield from c.execute("SELECT rep, period_end, 'app ' || kind, ROUND(SUM(amount),2) FROM ledger "
                             "WHERE period_end > '2026-10-10' GROUP BY 1, 2, 3 HAVING SUM(amount) != 0")
    finally:
        c.close()


def read_leads(conn, settings):
    """Weekly calls (Genesys) and forms (the tracker sheet): needs the network."""
    from . import marketing
    for r in marketing.volume_history(settings)["rows"]:
        for i, v in enumerate(r["combined"]):
            yield ["calls", r["year"], i + 1, v]
    for year, vals in marketing.history_sheet(settings)["forms"].items():
        for i, v in enumerate(vals):
            yield ["forms (tracker sheet)", year, i + 1, v]


SECTIONS = {"META": read_meta, "AGENTS": read_agents, "DAILY": read_daily, "AUDIT_DAYS": read_audit_days,
            "HOURS": read_hours, "TIME_OFF": read_time_off, "PAY": read_pay, "LEADS": read_leads}
_SAY = {"HOURS": "hours", "TIME_OFF": "time off", "LEADS": "lead volume"}


def collect(conn, settings) -> tuple[dict[str, list[list]], list[str]]:
    """-> (sections, plain warnings). Pay is optional (earnings are hidden
    without it), and so are tables this database has never needed; without
    lead volume nothing is recommended, since every goal would shift."""
    out: dict = {}
    warn = []
    for name, fn in SECTIONS.items():
        try:
            out[name] = [list(r) for r in fn(conn, settings)]
        except sqlite3.Error:
            if name not in ("PAY", "HOURS", "TIME_OFF"):
                raise
            out[name] = []
            warn.append("Payroll couldn't be read, so projected earnings are left out." if name == "PAY"
                        else f"There are no {_SAY[name]} records to read.")
        except Exception as e:                  # noqa: BLE001 - Genesys, Google or a proxy
            if name != "LEADS":
                raise
            raise g.GoalError("Lead volume couldn't be read just now, so no goals were calculated. "
                              "Nothing was changed. Try again in a few minutes.") from e
    return out, warn


# --- calculating --------------------------------------------------------------
def d(s: str) -> date:
    return date.fromisoformat(s)


def recommend(s: dict[str, list[list]], year: int, skip=()) -> dict:
    """s: the sections `collect` or `read` returns. Everyone tracked helps set
    the team's season; anyone in `skip` gets no goal of their own."""
    bad = [k for k, rows in s.items() if rows and str(rows[0][0]) == "ERROR"]
    if bad:
        raise g.GoalError("Couldn't read: " + ", ".join(bad))
    meta = {r[0]: r[1] for r in s["META"]}
    cfg = g.SETTINGS
    as_of = min(d(meta["ran"][:10]), date(year - 1, 12, 31))        # only finished years count
    outbound = {x.strip() for x in meta["outbound"].split(";") if x.strip()}
    rev_day: dict = defaultdict(dict)
    for a, day, _n, new, own, ren, _u in s["DAILY"]:
        rev_day[a][d(day)] = float(new) + float(own) + float(ren)

    # inside-sales start: the commission roster's, else HR's, else the first
    # sale after the last 90-day silence
    start = {}
    for r in s["AGENTS"]:
        a = r[0]
        if r[6] or r[7]:
            start[a] = d(r[6] or r[7])
            continue
        days = sorted(rev_day[a])
        if not days:
            continue                                # never sold, no start date: nothing to go on
        start[a] = days[0]
        for x, y in zip(days, days[1:]):
            if (y - x).days > 90:
                start[a] = y

    audit = {(a, m): int(n) for a, m, n in s["AUDIT_DAYS"]}
    sched: dict = defaultdict(int)
    for a, m, _src, n, _h in s["HOURS"]:
        sched[(a, m)] += int(n or 0)

    # {agent: {year: {month: (revenue, days worked)}}} from the start date on.
    # Days worked = the most any one record shows: days with a sale, audited
    # days, scheduled/clocked days (each has gaps). Outbound: weekdays at least.
    hist: dict = {}
    for a, st in start.items():
        hist[a] = {}
        for y in (year - 1, year - 2):
            for m in range(1, 13):
                days = [x for x in g.month_days(y, m) if st <= x <= as_of]
                if not days:
                    continue
                r = sum(rev_day[a].get(x, 0.0) for x in days)
                n = sum(1 for x in days if rev_day[a].get(x, 0.0) > 0)
                key = (a, f"{y}-{m:02d}")
                if a in outbound:
                    n = max(n, sum(1 for x in days if x.weekday() < 5))
                elif len(days) == calendar.monthrange(y, m)[1] or r:
                    n = max(n, min(len(days), max(audit.get(key, 0), sched.get(key, 0))))
                if r > 0 and n:
                    hist[a].setdefault(y, {})[m] = (r, n)

    # seasons
    rev_idx = g.revenue_season({(a, y, m): v for a, ys in hist.items() if a not in outbound
                                for y, ms in ys.items() for m, v in ms.items()})
    weekly: dict = defaultdict(dict)
    for kind, y, w, c in s["LEADS"]:
        if c:
            weekly[(kind[:5], int(y))][int(w)] = float(c)
    lead_years = []
    for y in (year - 1, year - 2):
        # the volume report leaves a year blank when Genesys fails for it: stop, don't guess
        if len(weekly[("calls", y)]) < 50:
            raise g.GoalError(f"The weekly call counts for {y} came back incomplete, so no goals were calculated. "
                              "Nothing was changed. Try again in a few minutes.")
        jan1 = date(y, 1, 1)
        sunday = jan1 - timedelta(days=(jan1.weekday() + 1) % 7)
        parts = [weekly[("calls", y)]]
        if len(weekly[("forms", y)]) >= 52:         # 2026's form tracker has holes: calls only
            parts.append(weekly[("forms", y)])
        lead_years.append(g._norm(g.spread_weeks(
            sunday, [sum(p.get(i, 0.0) for p in parts) for i in range(1, 53)], y)))
    lead_idx = {m: sum(x[m] for x in lead_years) / len(lead_years) for m in range(1, 13)}
    season = g.team_season(rev_idx, lead_idx)

    # usual week: median days worked in a full month of the last twelve, laid
    # over the weekdays the agent has been selling on since the summer
    weekdays = {k: 1.0 if k < 5 else 0.0 for k in range(7)}

    def pattern(a: str) -> dict[int, float] | None:
        """None: not one full month worked yet."""
        if a in outbound:
            return dict(weekdays)
        per_week = []
        for m, (_, n) in hist[a].get(year - 1, {}).items():
            last = date(year - 1, m, calendar.monthrange(year - 1, m)[1])
            if date(year - 1, m, 1) >= start[a] and last <= as_of + timedelta(days=1) and m != 12 \
                    and n >= cfg["min_month_days"]:
                per_week.append(n / last.day * 7)
        if not per_week:
            return None
        target = min(7.0, median(per_week))
        cnt = [sum(1 for x, v in rev_day[a].items() if v > 0 and x.weekday() == k and x >= date(year - 1, 8, 1))
               for k in range(7)]
        p = {k: 0.0 for k in range(7)}
        for _ in range(20):                         # fill up to the target, one day at most 1
            room = [k for k in p if p[k] < 1 and cnt[k]]
            need = target - sum(p.values())
            if need < 1e-9 or not room:
                break
            tot = sum(cnt[k] for k in room)
            for k in room:
                p[k] = min(1.0, p[k] + need * cnt[k] / tot)
        return p

    off: dict = defaultdict(set)
    for a, x, y, _k, status in s["TIME_OFF"]:
        if status == "approved":
            z = d(x)
            while z <= d(y):
                off[a].add(z)
                z += timedelta(days=1)

    # net commission, last 26 pay periods
    pay: dict = defaultdict(lambda: defaultdict(float))
    for rep, per, _kind, amt in s["PAY"]:
        end = d(per) if "-" in per and len(per) == 10 else \
            datetime.strptime(per.split(" - ")[1].strip(), "%m/%d/%y").date()
        pay[" ".join(rep.split())][end] += float(amt or 0)
    pay_to = max((e for r in pay.values() for e in r), default=as_of)
    pay_from = pay_to - timedelta(days=14 * 26)

    agents = sorted(a for a in start if a not in skip)
    tenure = {a: (as_of - start[a]).days / 30.44 for a in agents}
    usual = {a: pattern(a) for a in agents}
    known = [p for a, p in usual.items() if p and a not in outbound]
    typical = {k: sum(p[k] for p in known) / len(known) for k in range(7)} if known else weekdays
    usual = {a: p or typical for a, p in usual.items()}         # brand new: a typical inside-sales week
    days27 = {a: g.year_days(year, usual[a], time_off=off[a], start=start[a]) for a in agents}
    rates = {}
    for a in agents:
        if tenure[a] >= cfg["min_history_months"]:
            r = g.daily_rate(hist[a].get(year - 1, {}), season)
            if r:
                rates[a] = r
    rows, skipped = [], []
    for a in agents:
        role = a in outbound
        same = [x for x in rates if (x in outbound) == role]
        near = [x for x in same if tenure[x] <= cfg["similar_tenure_months"]]
        b = g.baseline(hist[a], year, days27[a], season, tenure[a], [rates[x] for x in (near or same)])
        if not b["amount"]:
            skipped.append(a)                       # nobody to compare a new agent with yet
            continue
        goal = g.stretch_goal(b["amount"], b["kind"])
        own = g.agent_season(hist[a] if b["kind"] != "provisional" else {}, season)
        norm = g.year_days(year, usual[a], start=start[a])
        months = g.split_year(goal["goal"], g.month_weights(own, days27[a], norm))
        assert sum(months.values()) == goal["goal"]
        size = sum(days27[a][m] * season[m] for m in range(1, 13))
        own_rate = g.daily_rate(hist[a].get(year - 1, {}), season)
        net = sum(v for e, v in pay.get(PAY_NAMES.get(a, a), {}).items() if e > pay_from)
        sold = sum(v for x, v in rev_day[a].items() if x > pay_from and x <= pay_to and x >= start[a])
        e = g.earnings_at_goal(goal["goal"], net, sold)
        rows.append({
            "agent": a, "team": "outbound" if role else "inbound", "start": start[a],
            "rev_2025": sum(v for x, v in rev_day[a].items() if x.year == year - 2),
            "rev_2026": sum(v for x, v in rev_day[a].items() if x.year == year - 1),
            "baseline": b["amount"], "goal": goal["goal"], "stretch": goal["stretch"], "reason": goal["reason"],
            "confidence": {"two years": "High", "one year": "Medium", "provisional": "Provisional"}[b["kind"]],
            "own_pace": own_rate * size if own_rate else None, "years": b["years"],
            "days_2027": sum(days27[a].values()), "months": months, "days": days27[a],
            "season": own, "usual": norm, "pattern": usual[a],
            "earn_rate": e["rate"] if e else None, "earnings": e["amount"] if e else None})
    gone = sum(v for a in start if a in skip for x, v in rev_day[a].items() if x.year == year - 1)
    return {"year": year, "rows": rows, "season": season, "rev_idx": rev_idx, "lead_idx": g._norm(lead_idx),
            "gone_2026": gone, "skipped": skipped, "as_of": as_of, "pay": (pay_from, pay_to)}
