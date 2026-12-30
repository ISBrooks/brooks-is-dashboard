"""My Goals: the saved goals, who changed what, and where each agent stands.

Saved in `agent_goals` (one row per agent per year) with every change in
`agent_goal_history`. The arithmetic is goals.py, the recommendation is
goalplan.py, and the sales come from goalsales.py.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from statistics import median

from . import auth, goalplan, goalsales, shiftplan, timeoff
from . import goals as g

MONTHS = range(1, 13)
NAMES = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September",
         "October", "November", "December"]


def today() -> date:
    return datetime.now(timezone.utc).astimezone(goalplan.PACIFIC).date()


def _ints(d) -> dict:
    return {int(k): v for k, v in d.items()}


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    for k in ("months", "manual_months", "manual_days"):
        d[k] = _ints(json.loads(d[k]))
    c = json.loads(d["calc"])
    d["calc"] = {k: _ints(v) if k in ("season", "usual", "days", "pattern") else v for k, v in c.items()}
    return d


def get(conn, year: int, agent: str) -> dict | None:
    r = conn.execute("SELECT * FROM agent_goals WHERE year = ? AND agent = ?", (year, agent)).fetchone()
    return _row(r) if r else None


def goal_year(conn, on: date) -> int:
    """The year to show: this one, or next year's when only that one is in use
    (this year has no confirmed goal)."""
    have = {r[0]: r[1] for r in conn.execute("SELECT year, SUM(status = 'Confirmed') FROM agent_goals GROUP BY year")}
    return on.year + 1 if on.year + 1 in have and not have.get(on.year) else on.year


# --- saving -------------------------------------------------------------------
_KEPT = ("recommended", "active", "months", "manual_months", "manual_days", "status", "note")


def _write(conn, row: dict, before: dict | None, action: str, who: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    row = {**row, "updated_by": who, "updated_at": now}
    cols = ("year", "agent", "recommended", "active", "months", "manual_months", "manual_days", "calc", "reason",
            "status", "edited", "note", "confirmed_by", "confirmed_at", "updated_by", "updated_at")
    vals = [json.dumps(row[c]) if isinstance(row.get(c), dict) else row.get(c) for c in cols]
    conn.execute(f"INSERT OR REPLACE INTO agent_goals ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)
    conn.execute("INSERT INTO agent_goal_history (at, who, year, agent, action, before, after) VALUES (?,?,?,?,?,?,?)",
                 (now, who, row["year"], row["agent"], action,
                  json.dumps({k: before[k] for k in _KEPT}) if before else None,
                  json.dumps({k: row.get(k) for k in _KEPT})))


def weights(calc: dict, manual_days: dict | None = None) -> dict[int, float]:
    days = {**calc["days"], **(manual_days or {})}
    w = g.month_weights(calc["season"], days, calc["usual"])
    # a month the agent usually has no days in, but a manager gave some
    return {m: w[m] if calc["usual"][m] else calc["season"][m] * days[m] for m in MONTHS}


def recalculate(conn, settings, year: int, who: str, sections: dict | None = None) -> dict:
    """Work out every agent's recommendation again. A goal a manager edited
    or confirmed keeps its amount and months; only its recommendation moves."""
    warn: list[str] = []
    if sections is None:
        sections, warn = goalplan.collect(conn, settings)
    t = goalplan.recommend(sections, year, set(g.SETTINGS["no_goal"]) | _gone(conn))
    new = moved = kept = 0
    with conn:
        for r in t["rows"]:
            old = get(conn, year, r["agent"])
            fresh = {"recommended": r["goal"], "months": r["months"], "reason": r["reason"]}
            row = {"manual_months": {}, "manual_days": {}, "note": None, "confirmed_by": None, "confirmed_at": None,
                   **g.apply_recalculation(old, fresh), "year": year, "agent": r["agent"],
                   "calc": {"season": r["season"], "usual": r["usual"], "days": r["days"], "pattern": r["pattern"],
                            "baseline": round(r["baseline"]), "stretch": r["stretch"], "confidence": r["confidence"],
                            "start": r["start"].isoformat(), "outbound": r["team"] == "outbound",
                            "as_of": t["as_of"].isoformat()}}
            row["edited"] = int(bool(row["edited"]))
            if old and old["recommended"] == row["recommended"] and old["months"] == row["months"]:
                conn.execute("UPDATE agent_goals SET calc = ?, reason = ? WHERE year = ? AND agent = ?",
                             (json.dumps(row["calc"]), row["reason"], year, r["agent"]))
                continue
            _write(conn, row, old, "recommended", who)
            new += old is None
            moved += old is not None
            kept += bool(old and old["active"] == row["active"])
    return {"new": new, "changed": moved, "kept": kept, "agents": len(t["rows"]), "skipped": t["skipped"], "warnings": warn}


def _whole(v, what: str) -> int:
    try:
        n = round(float(str(v).replace("$", "").replace(",", "").strip()))
    except (ValueError, OverflowError):
        raise g.GoalError(f"{what} needs to be a number.") from None
    if n < 0:
        raise g.GoalError(f"{what} can't be below 0.")
    return n


def edited(old: dict, body: dict) -> dict:
    """The goal as it would be saved from the manager's form. Raises GoalError
    with a message for the manager if the numbers can't work."""
    annual = _whole(body.get("active", old["active"]), "The year goal")
    if annual <= 0:
        raise g.GoalError("The year goal needs to be more than $0.")
    if annual > 20_000_000:
        raise g.GoalError("That year goal is higher than the whole team's. Check for an extra zero.")
    months = {int(m): _whole(v, f"The {NAMES[int(m)]} goal") for m, v in (body.get("manual_months") or {}).items()}
    days = {}
    for m, v in (body.get("manual_days") or {}).items():
        n, last = _whole(v, f"{NAMES[int(m)]} working days"), len(g.month_days(old["year"], int(m)))
        if n > last:
            raise g.GoalError(f"{NAMES[int(m)]} only has {last} days.")
        days[int(m)] = n
    w = weights(old["calc"], days)
    note = (body.get("note") or "").strip()[:500] or None
    return {**old, "active": annual, "months": g.split_year(annual, w, months), "manual_months": months,
            "manual_days": days, "note": note}


def save(conn, year: int, agent: str, body: dict, who: str, confirm: bool = False) -> dict:
    old = get(conn, year, agent)
    if not old:
        raise g.GoalError(f"{agent} has no {year} goal yet.")
    if body.get("version") and body["version"] != old["updated_at"]:
        raise g.GoalError("Someone else changed this goal while you had it open. Open it again to see their change.")
    row = edited(old, body)
    changed = [k for k in ("active", "months", "manual_months", "manual_days") if row[k] != old[k]]
    row["edited"] = int(bool(old["edited"] or changed))
    if confirm:
        row.update(status="Confirmed", confirmed_by=who, confirmed_at=datetime.now(timezone.utc).isoformat())
    with conn:
        _write(conn, row, old, "confirmed" if confirm else "edited", who)
    return get(conn, year, agent)


def _missing(conn, year: int) -> list[str]:
    """Agents on the scorecard who have no goal for the year."""
    skip = _gone(conn) | set(g.SETTINGS["no_goal"]) | {r[0] for r in conn.execute("SELECT agent FROM agent_goals WHERE year = ?", (year,))}
    return [r[0] for r in conn.execute("SELECT genesys_name FROM agent_map WHERE scorecard = 1 AND genesys_name IS NOT NULL ORDER BY 1")
            if r[0] not in skip]


def add(conn, year: int, agent: str, amount, who: str, on: date) -> dict:
    """A first goal for someone who has none, at the amount a manager types.
    The months follow the team's season and a Monday to Friday week."""
    if agent not in _missing(conn, year):
        raise g.GoalError(f"{agent} already has a {year} goal, or isn't on the scorecard.")
    team = [_row(r)["calc"]["season"] for r in conn.execute("SELECT * FROM agent_goals WHERE year = ?", (year,))]
    if not team:
        raise g.GoalError(f"There are no {year} goals to base the months on yet.")
    # someone new during the year gets goals only from the day they are added
    first = date(year, 1, 1)
    start = on if on > first and not goalsales.sold_by_day(conn, year, agent).get(agent) else first
    if start.year > year:
        raise g.GoalError(f"{year} is over.")
    week = {k: 1.0 if k < 5 else 0.0 for k in range(7)}
    days = g.year_days(year, week, start=start)
    calc = {"season": {m: median(s[m] for s in team) for m in MONTHS}, "usual": days, "days": days, "pattern": week,
            "confidence": "Set by hand", "start": start.isoformat(), "as_of": on.isoformat()}
    row = {"year": year, "agent": agent, "recommended": 0, "active": 0, "months": {}, "manual_months": {}, "manual_days": {},
           "calc": calc, "reason": "Set by a manager. The months follow the team's usual season.", "status": "Recommended",
           "edited": 0, "note": None, "confirmed_by": None, "confirmed_at": None}
    row = edited(row, {"active": amount})
    row["recommended"] = row["active"]
    with conn:
        _write(conn, row, None, "added", who)
    return get(conn, year, agent)


def reset(conn, year: int, agent: str, who: str) -> dict:
    """Back to the recommendation, waiting for a manager to confirm it."""
    old = get(conn, year, agent)
    if not old:
        raise g.GoalError(f"{agent} has no {year} goal yet.")
    row = {**old, "active": old["recommended"], "months": g.split_year(old["recommended"], weights(old["calc"])),
           "manual_months": {}, "manual_days": {}, "status": "Recommended", "edited": 0,
           "confirmed_by": None, "confirmed_at": None}
    with conn:
        _write(conn, row, old, "reset", who)
    return get(conn, year, agent)


def history(conn, year: int, agent: str, limit: int = 15) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM agent_goal_history WHERE year = ? AND agent = ? ORDER BY id DESC LIMIT ?",
                          (year, agent, limit)):
        a, b = json.loads(r["after"]), json.loads(r["before"]) if r["before"] else {}
        out.append({"at": r["at"], "who": r["who"], "action": r["action"], "active": a["active"],
                    "was": b.get("active"), "recommended": a["recommended"], "note": a.get("note")})
    return out


# --- who may see it -------------------------------------------------------------
def _gone(conn) -> set[str]:
    """Agents whose every login is disabled, and agents switched off in Settings."""
    logins: dict = {}
    for r in conn.execute("SELECT agent, status FROM users WHERE kind = 'agent' AND agent IS NOT NULL"):
        logins.setdefault(r["agent"], set()).add(r["status"])
    out = {a for a, st in logins.items() if st == {"disabled"}}
    return out | {r[0] for r in conn.execute("SELECT genesys_name FROM agent_map WHERE active = 0 AND genesys_name IS NOT NULL")}


def _logins(conn) -> dict[str, bool]:
    """{agent: can their login open My Goals}"""
    out: dict = {}
    for r in conn.execute("SELECT agent, permissions FROM users WHERE kind = 'agent' AND status != 'disabled' "
                          "AND agent IS NOT NULL"):
        out[r["agent"]] = out.get(r["agent"], False) or "me.goals" in json.loads(r["permissions"] or "[]")
    return out


def set_visible(conn, agent: str, on: bool, who: str) -> None:
    """The per-agent switch. It is the same tick as Settings -> Users -> My Goals."""
    rows = conn.execute("SELECT id, email, permissions FROM users WHERE kind = 'agent' AND agent = ? "
                        "AND status != 'disabled'", (agent,)).fetchall()
    if not rows:
        raise g.GoalError(f"{agent} doesn't have a login yet. Invite them in Settings, Users first.")
    with conn:
        for r in rows:
            have = set(json.loads(r["permissions"] or "[]"))
            have = have | {"me.goals"} if on else have - {"me.goals"}
            conn.execute("UPDATE users SET permissions = ? WHERE id = ?", (json.dumps(auth.clean_agent_tabs(have)), r["id"]))
            auth._audit(conn, "user_updated", r["email"], None, f"by {who}; My Goals {'on' if on else 'off'}")
    auth.forget_cached_sessions()


# --- where an agent stands --------------------------------------------------------
class Calendar:
    """Published schedules and approved time off, read once for everyone."""

    def __init__(self, conn):
        self.weeks = {date.fromisoformat(m): w for m, w in shiftplan.published_weeks(conn).items() if w is not None}
        self.off = timeoff.approved_days(conn)

    def posted(self, agent: str, year: int, month: int) -> dict[date, bool]:
        """{day: scheduled} for days in published weeks. An agent missing from a
        published week is off that week if they are normally on the schedule."""
        out = {}
        for monday, week in self.weeks.items():
            cells = week.get(agent)
            if cells is None and not any(agent in w for m, w in self.weeks.items() if abs((m - monday).days) <= 35):
                continue
            for k in range(7):
                d = monday + timedelta(days=k)
                if (d.year, d.month) == (year, month):
                    out[d] = bool(cells and cells[k])
        return out

    def days(self, row: dict, month: int) -> dict[date, float]:
        """{day: chance they work it}, from what is posted, then the usual week."""
        year, agent, calc = row["year"], row["agent"], row["calc"]
        off = {date.fromisoformat(d) for d in self.off.get(agent, {})}
        posted = self.posted(agent, year, month)
        start = date.fromisoformat(calc["start"])
        out = {d: w for d, w in g.expected_days(year, month, calc["pattern"], posted, off).items() if d >= start}
        if month in row["manual_days"]:
            free = [d for d in g.month_days(year, month) if d not in posted and d not in off and d not in g.closed_days()]
            out = g.fit_days(out, free, row["manual_days"][month])
        return out


def income(settings, row: dict) -> dict:
    return g.income(row["active"], bool(row["calc"].get("outbound")) or row["agent"] in settings.outbound_agents)


def standing(row: dict, cal: Calendar, sold: dict[date, float], on: date, earnings: dict | None = None) -> dict:
    """Everything My Goals shows, from one saved goal and the agent's sales."""
    year = row["year"]
    m = 1 if on.year < year else 12 if on.year > year else on.month
    days = cal.days(row, m)
    by_month = {k: 0.0 for k in MONTHS}
    for d, v in sold.items():
        by_month[d.month] += v
    sold_today = sold.get(on, 0.0)
    mo = g.month_status(row["months"][m], days, on, by_month[m] - sold_today, sold_today)
    yr = g.year_status(row["months"], by_month, m, mo["expected"])
    working = mo["works_today"]
    day, need = (on, mo["needed_per_day"]) if working else (mo["next_day"], mo["needed_per_day"])
    if day is None and m < 12 and on.year <= year:              # done for the month: look at the next one
        nxt = cal.days(row, m + 1)
        s = g.month_status(row["months"][m + 1], nxt, date(year, m + 1, 1) - timedelta(days=1), 0.0)
        day, need = s["next_day"], s["start_per_day"]
    need = need or 0.0
    return {
        "year": year, "agent": row["agent"], "status": row["status"],
        "phase": "before" if on.year < year else "after" if on.year > year else "during",
        "today": {"date": on.isoformat(), "works": working, "day": day.isoformat() if day else None,
                  "needed": round(need), "sold": round(sold_today), "to_go": max(0, round(need) - round(sold_today))},
        "month": {"n": m, "goal": round(mo["goal"]), "sold": round(mo["sold"]), "hit": mo["hit"], "pace": mo["pace"],
                  "ahead": round(mo["ahead"]), "expected": round(mo["expected"]), "days_left": round(mo["days_left"]),
                  "needed_per_day": None if mo["needed_per_day"] is None else round(mo["needed_per_day"])},
        "ytd": {"goal": yr["goal"], "sold": round(yr["sold"]), "hit": yr["hit"], "pace": yr["pace"],
                "ahead": round(yr["ahead"]), "expected": round(yr["expected"])},
        "months": [{"n": k, "goal": row["months"][k], "sold": round(by_month[k]) if k <= m and on.year >= year else None}
                   for k in MONTHS],
        "earnings": earnings,
    }


def overview(conn, settings, year: int, on: date) -> dict:
    """The manager table."""
    gone, logins = _gone(conn) | set(g.SETTINGS["no_goal"]), _logins(conn)
    before = goalsales.sold_by_day(conn, year - 1)
    rows = [_row(r) for r in conn.execute("SELECT * FROM agent_goals WHERE year = ? ORDER BY agent", (year,))]
    rows = [r for r in rows if r["agent"] not in gone]
    cal, sold = Calendar(conn), goalsales.sold_by_day(conn, year)
    out = []
    for r in rows:
        s = standing(r, cal, sold.get(r["agent"], {}), on)
        out.append({"agent": r["agent"], "recommended": r["recommended"], "active": r["active"], "status": r["status"],
                    "edited": bool(r["edited"]), "confidence": r["calc"]["confidence"], "note": r["note"],
                    "last_year": round(sum(before.get(r["agent"], {}).values())),
                    "sold": s["ytd"]["sold"], "pace": s["ytd"]["pace"], "ahead": s["ytd"]["ahead"],
                    "needed_per_day": s["month"]["needed_per_day"], "month_hit": s["month"]["hit"],
                    "visible": logins.get(r["agent"])})
    shown = goal_year(conn, on)
    years = {r[0] for r in conn.execute("SELECT DISTINCT year FROM agent_goals WHERE year >= ?", (shown,))} | {shown, year}
    return {"year": year, "years": sorted(years), "rows": out, "missing": _missing(conn, year), "phase": "before" if on.year < year else "after" if on.year > year else "during",
            "month": 1 if on.year < year else 12 if on.year > year else on.month,
            "total": sum(r["active"] for r in out), "projection": g.SETTINGS["projection"].get(year),
            "updated": goalsales.as_of(conn)}


def detail(conn, settings, year: int, agent: str) -> dict:
    """One goal, opened for editing."""
    r = get(conn, year, agent)
    if not r:
        raise g.GoalError(f"{agent} has no {year} goal yet.")
    c = r["calc"]
    return {"year": year, "agent": agent, "active": r["active"], "recommended": r["recommended"], "status": r["status"],
            "reason": r["reason"], "note": r["note"], "version": r["updated_at"], "edited": bool(r["edited"]),
            "earnings": income(settings, r), "months": [{"n": m, "goal": r["months"][m], "by_hand": m in r["manual_months"],
                        "days": r["manual_days"].get(m, round(c["days"][m])), "days_by_hand": m in r["manual_days"],
                        "usual_days": round(c["days"][m])} for m in MONTHS],
            "confirmed_by": r["confirmed_by"], "confirmed_at": r["confirmed_at"], "history": history(conn, year, agent)}
