"""My Goals: estimated income at a goal = commission kept + hourly pay.

Commission follows the pay rules (IS Commissions, docs/PAYROLL_RULES.md): 9%,
5% or 3% of a sale, kept only after three paid services, half kept when the
cancellation fee is paid. How much of what is sold gets that far is measured,
not assumed: the commissions database says how each sale from 7 to 12 months
ago ended (newer ones are mostly still open). An agent's own record counts
more the more settled sales they have; the rest is the team's.

Outbound agents get a flat 3% with no deductions. Hours come from the time
clock. Upsells, bonuses, PTO and holiday pay are not in the estimate.
Everything here only reads.
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import goalplan, store
from .goals import EARNINGS_NOTE

SETTLED_DAYS = 210        # a sale this old has nearly always vested or been deducted
LOOK_BACK_DAYS = 365
TEAM_SALES = 150          # the team's record counts like this many of an agent's own sales
HOURS_DAYS = 90
WAGE = 10.0               # $/hour; exceptions are in app_config 'goal_wages', {agent: rate}
OUTBOUND_RATE = 0.03
STANDARD, REDUCED = 0.09, 0.05
KEPT = {"vested", "excluded_moved", "excluded_renewal", "excluded_resigned"}

_cache: dict = {}


def _yield(x: dict) -> dict | None:
    """Shares of settled revenue. Sales still open are left out, so they are
    assumed to end like the settled ones."""
    done = x["full"] + x["half"] + x["lost"]
    return {"net": x["net"] / done, "full": x["full"] / done, "half": x["half"] / done, "lost": x["lost"] / done} if done else None


def _mixed(own: dict | None, n: float, team: dict) -> dict:
    w = n / (n + TEAM_SALES) if own else 0.0
    return {k: w * (own or team)[k] + (1 - w) * team[k] for k in team}


def _measure(conn, settings, on: date) -> dict:
    path = Path(settings.commissions_db)
    if not path.is_file():
        return {}
    c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        states = {r[0]: (r[1], r[2] or 0.0) for r in c.execute("SELECT subscription_id, state, rate FROM sub_status")}
    finally:
        c.close()
    who = goalplan.seller_ids(conn)
    settled = (on - timedelta(days=SETTLED_DAYS)).isoformat()
    book: dict = defaultdict(lambda: defaultdict(float))
    for r in conn.execute("SELECT subscription_id, sold_by, date_added_utc, contract_value, source FROM subscriptions "
                          "WHERE date_added_utc >= ? AND initial_status IN ('Completed','Pending') AND contract_value > 0",
                          ((on - timedelta(days=LOOK_BACK_DAYS)).isoformat(),)):
        agent, src = who.get(str(r["sold_by"])), (r["source"] or "").upper()
        state, rate = states.get(r["subscription_id"], (None, 0.0))
        if not agent or src in goalplan.UPSELL or state in (None, "excluded_prestart"):
            continue
        # renewals, one-time jobs and commercial pay 5%; a cancelled account can
        # read 3% now because its card is gone, so it goes by its source
        low, v = "RENEWAL" in src or rate == REDUCED, r["contract_value"]
        book[agent]["mix_n"] += 1
        book[agent]["low" if low else "std"] += v
        if r["date_added_utc"][:10] >= settled:
            continue
        full = REDUCED if low else STANDARD
        for key in ((agent, low), ("", low)):
            x = book[key]
            x["n"] += 1
            if state in KEPT:
                x["full"] += v
                x["net"] += v * rate
            elif state == "half_kept_fee_paid":
                x["half"] += v
                x["net"] += v * full / 2
            elif state in ("clawed_back", "cancelled_unpaid"):
                x["lost"] += v
    team = {low: _yield(book[("", low)]) for low in (False, True)}
    if not team[False]:
        return {}
    team[True] = team[True] or {**team[False], "net": team[False]["net"] * REDUCED / STANDARD}
    names = set(who.values())
    all_low, all_v = sum(book[a]["low"] for a in names), sum(book[a]["low"] + book[a]["std"] for a in names)
    out = {}
    for a in names:
        b = book[a]
        n, v = b["mix_n"], b["low"] + b["std"]
        w = n / (n + TEAM_SALES)
        low = w * (b["low"] / v if v else 0.0) + (1 - w) * all_low / all_v
        std = _mixed(_yield(book[(a, False)]), book[(a, False)]["n"], team[False])
        red = _mixed(_yield(book[(a, True)]), book[(a, True)]["n"], team[True])
        out[a] = {k: (1 - low) * std[k] + low * red[k] for k in std}
        out[a]["sales"] = int(book[(a, False)]["n"] + book[(a, True)]["n"])
    return out


def _hours(conn, on: date) -> dict[str, float]:
    """{agent: hours on a day they work}, and '' for the team."""
    rows = conn.execute("SELECT agent, COUNT(*) n, SUM(hours) h FROM agent_hours WHERE hours > 0 AND day >= ? AND day < ? GROUP BY agent",
                        ((on - timedelta(days=HOURS_DAYS)).isoformat(), on.isoformat())).fetchall()
    out = {r["agent"]: r["h"] / r["n"] for r in rows if r["n"] >= 10}
    if rows:
        out[""] = sum(r["h"] for r in rows) / sum(r["n"] for r in rows)
    return out


def measured(conn, settings, on: date | None = None) -> dict:
    """{'kept': {agent: shares}, 'hours': {agent: a day}, 'wages': {...}},
    worked out once a day. Empty parts when a source isn't there."""
    on = on or datetime.now(timezone.utc).astimezone(goalplan.PACIFIC).date()
    key = (str(settings.db_path), str(settings.commissions_db), on)
    if key not in _cache:
        try:
            kept = _measure(conn, settings, on)
        except sqlite3.Error:
            kept = {}
        try:
            hours = _hours(conn, on)
        except sqlite3.Error:
            hours = {}
        if not kept:                                  # not there just now: look again next time
            return {"kept": {}, "hours": hours}
        _cache.clear()
        _cache[key] = {"kept": kept, "hours": hours}
    return _cache[key]


def estimate(conn, settings, row: dict, on: date | None = None) -> dict | None:
    """Income if the agent sells exactly the year goal. None (the section is
    hidden) when the payroll records can't be read."""
    m, agent = measured(conn, settings, on), row["agent"]
    goal = row["active"]
    if row["calc"].get("outbound") or agent in settings.outbound_agents:
        amount = round(goal * OUTBOUND_RATE, -2)
        return {"amount": amount, "commission": amount, "hourly": None, "rate": OUTBOUND_RATE, "flat": True, "note": EARNINGS_NOTE}
    k = m["kept"].get(agent)
    if not k:
        return None
    commission = round(goal * k["net"], -2)
    out = {"commission": commission, "hourly": None, "rate": round(k["net"], 4), "flat": False, "sales": k["sales"],
           "full": round(k["full"], 3), "half": round(k["half"], 3), "lost": round(k["lost"], 3), "note": EARNINGS_NOTE}
    a_day = m["hours"].get(agent) or m["hours"].get("")
    if a_day:
        hours = a_day * sum({**row["calc"]["days"], **row["manual_days"]}.values())
        wage = float(json.loads(store.get_config(conn, "goal_wages") or "{}").get(agent, WAGE))
        out.update(hourly=round(hours * wage, -2), hours=round(hours, -1), wage=wage)
    out["amount"] = commission + (out["hourly"] or 0)
    return out
