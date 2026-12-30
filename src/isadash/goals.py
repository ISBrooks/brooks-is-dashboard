"""Agent goals: the arithmetic behind "My Goals" (no database, no web).

Everything here is a plain function over plain values, so it can be tested on
its own and tuned from one place (SETTINGS). Revenue is always the IS #'s
"Sold" revenue: contract value by sale date, Completed or Pending first
service, upsells out, renewals in (Dallin, 2026-12-30).

How a recommended goal is built:
  1. season     how strong each calendar month is per day worked, for the team
  2. baseline   the agent's revenue per day worked, with the season taken out,
                times the days they are expected to work in the goal year
  3. stretch    10-25% above the baseline, landing on a $250K milestone when
                one is in range
  4. months     the year split by the agent's and the team's season and by the
                agent's working days, rising every month from February to July;
                always adds up to the dollar
Then, day by day: needed per day, expected to date and the pace label.
"""
from __future__ import annotations

import calendar
import math
from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from statistics import median

# --- every number that can be tuned -------------------------------------------
SETTINGS: dict = {
    # A. baseline
    "year_weights": [0.65, 0.35],     # last year, the year before
    "min_year_days": 60,              # days worked before a year counts as usable
    "min_history_months": 6,          # less than this = provisional
    "similar_tenure_months": 24,      # who a provisional agent is compared with
    # B. stretch
    "stretch_min": 0.10,
    "stretch_max": 0.25,
    "stretch_default": 0.15,
    "milestone": 250_000,
    "round_to": 25_000,
    "round_to_small": [5_000, 1_000],  # when round_to would leave the stretch range
    # D. months
    "own_season_weight": 0.50,        # agent's own season; the rest is the team's
    "team_lead_weight": 0.50,         # inside the team's: lead volume; the rest is revenue
    "min_month_days": 5,              # fewer days worked than this = "out" that month
    "climb_from": 2,                  # goals rise every month from February ...
    "climb_to": 7,                    # ... to July (Dallin, 2026-12-30)
    "climb_step": 0.02,               # by at least this much a month
    # E. working days
    "vacation_weeks": 3,              # time off allowed for in the year, per agent
    "closed_days": ["2027-07-04", "2027-11-25", "2027-11-26", "2027-12-24", "2027-12-25"],
    # tracked agents who have left (a disabled login is left out on its own)
    "no_goal": ["Benjamin Pope", "Nate Smith", "Will Stitcher", "Daynen Hinckley", "Jesse Rhodes"],
    # the company projection the goals are compared with, never scaled to
    "projection": {2027: 20_000_000},  # renewals included (Dallin, 2026-12-30)
    # F. pace
    "on_pace_within": 0.05,
    "slightly_behind_within": 0.15,
}


class GoalError(ValueError):
    """A goal that can't be saved; the message is shown to the manager."""


# --- season -------------------------------------------------------------------
def _norm(idx: Mapping[int, float]) -> dict[int, float]:
    """Scale so the twelve months average 1."""
    avg = sum(idx[m] for m in range(1, 13)) / 12
    return {m: idx[m] / avg for m in range(1, 13)}


def revenue_season(cells: Mapping[tuple, tuple[float, float]], rounds: int = 200) -> dict[int, float]:
    """Team revenue per day worked by calendar month, average 1.

    cells: {(agent, year, month): (revenue, days worked)}. Each agent-year gets
    its own daily rate, so a year with more (or better) sellers in the summer
    doesn't make the summer look stronger than it is."""
    cells = {k: v for k, v in cells.items() if v[1] > 0}
    if {k[2] for k in cells} != set(range(1, 13)):
        raise GoalError("The team history doesn't cover all twelve months.")
    idx = {m: 1.0 for m in range(1, 13)}
    for _ in range(rounds):
        rev: dict = {}
        exp: dict = {}
        for (a, y, m), (r, d) in cells.items():
            rev[(a, y)] = rev.get((a, y), 0.0) + r
            exp[(a, y)] = exp.get((a, y), 0.0) + d * idx[m]
        num = {m: 0.0 for m in idx}
        den = {m: 0.0 for m in idx}
        for (a, y, m), (r, d) in cells.items():
            num[m] += r
            den[m] += d * rev[(a, y)] / exp[(a, y)]
        idx = _norm({m: num[m] / den[m] for m in idx})
    return idx


def team_season(revenue_idx: Mapping[int, float], lead_idx: Mapping[int, float] | None,
                cfg: Mapping = SETTINGS) -> dict[int, float]:
    if not lead_idx:
        return _norm(revenue_idx)
    w = cfg["team_lead_weight"]
    r, l = _norm(revenue_idx), _norm(lead_idx)
    return _norm({m: w * l[m] + (1 - w) * r[m] for m in range(1, 13)})


def daily_rate(months: Mapping[int, tuple[float, float]], season: Mapping[int, float]) -> float | None:
    """Revenue per day worked in an average-season month."""
    days = sum(d * season[m] for m, (_, d) in months.items())
    return sum(r for r, _ in months.values()) / days if days > 0 else None


def agent_season(history: Mapping[int, Mapping[int, tuple[float, float]]], season: Mapping[int, float],
                 cfg: Mapping = SETTINGS) -> dict[int, float]:
    """The agent's own season blended with the team's. A month the agent was
    out (or never worked) uses the team's alone, never zero."""
    rev = {m: 0.0 for m in range(1, 13)}
    exp = {m: 0.0 for m in range(1, 13)}
    days = {m: 0.0 for m in range(1, 13)}
    for months in history.values():
        rate = daily_rate(months, season)
        if not rate:
            continue
        for m, (r, d) in months.items():
            if d >= cfg["min_month_days"]:
                rev[m] += r
                exp[m] += d * rate
                days[m] += d
    w = cfg["own_season_weight"]
    return {m: (w * rev[m] / exp[m] + (1 - w) * season[m]) if days[m] else season[m]
            for m in range(1, 13)}


# --- working days ---------------------------------------------------------------
def closed_days(cfg: Mapping = SETTINGS) -> set[date]:
    return {date.fromisoformat(d) for d in cfg["closed_days"]}


def month_days(year: int, month: int) -> list[date]:
    return [date(year, month, d) for d in range(1, calendar.monthrange(year, month)[1] + 1)]


def expected_days(year: int, month: int, pattern: Mapping[int, float], scheduled: Mapping[date, bool] | None = None,
                  time_off: Iterable[date] = (), cfg: Mapping = SETTINGS) -> dict[date, float]:
    """{day: chance they work it} for one month. A posted day is 1 or left out;
    a day not posted yet uses the usual weekly pattern ({weekday 0-6: 0..1}).
    Closed days and time off are always left out."""
    off, closed, posted = set(time_off), closed_days(cfg), scheduled or {}
    out = {}
    for d in month_days(year, month):
        if d in off or d in closed:
            continue
        w = (1.0 if posted[d] else 0.0) if d in posted else pattern.get(d.weekday(), 0.0)
        if w > 0:
            out[d] = w
    return out


def fit_days(days: Mapping[date, float], free: Iterable[date], total: float) -> dict[date, float]:
    """Make a month add up to the working days a manager set. Posted days stay
    as posted; the days not posted yet (`free`) are scaled, and once every
    usual day is full the rest is spread over the other free days."""
    free = set(free)
    fixed = {d: w for d, w in days.items() if d not in free}
    need = max(0.0, total - sum(fixed.values()))
    usual = {d: w for d, w in days.items() if d in free}
    have = sum(usual.values())
    if have >= need:
        part = {d: w * need / have for d, w in usual.items()} if have else {}
    else:
        room = sum(1 - w for w in usual.values())
        up = min(1.0, (need - have) / room) if room else 0.0
        part = {d: w + (1 - w) * up for d, w in usual.items()}
        rest, other = need - sum(part.values()), [d for d in free if d not in usual]
        if rest > 1e-9 and other:
            part.update({d: min(1.0, rest / len(other)) for d in other})
    return dict(sorted({**fixed, **{d: w for d, w in part.items() if w > 0}}.items()))


def year_days(year: int, pattern: Mapping[int, float], scheduled: Mapping[date, bool] | None = None,
              time_off: Iterable[date] = (), cfg: Mapping = SETTINGS, start: date | None = None) -> dict[int, float]:
    """Expected working days per month, after the vacation allowance. Time off
    already booked counts toward the allowance; the rest is spread over the
    days that aren't posted yet. Someone who starts during the year gets only
    the days from `start`, and that share of the allowance."""
    off = set(time_off)
    posted = scheduled or {}
    by_month = {m: {d: w for d, w in expected_days(year, m, pattern, posted, off, cfg).items() if not start or d >= start}
                for m in range(1, 13)}
    share = 1.0 if not start or start.year < year else max(0, (date(year, 12, 31) - start).days + 1) / 365
    booked = sum(pattern.get(d.weekday(), 0.0) for d in off if d.year == year and d not in closed_days(cfg))
    left = max(0.0, cfg["vacation_weeks"] * share * sum(pattern.values()) - booked)
    open_total = sum(w for days in by_month.values() for d, w in days.items() if d not in posted)
    cut = min(1.0, left / open_total) if open_total else 0.0
    return {m: sum(w if d in posted else w * (1 - cut) for d, w in days.items())
            for m, days in by_month.items()}


# --- A. baseline ----------------------------------------------------------------
def baseline(history: Mapping[int, Mapping[int, tuple[float, float]]], goal_year: int,
             days: Mapping[int, float], season: Mapping[int, float], history_months: float,
             peer_rates: Iterable[float] = (), cfg: Mapping = SETTINGS) -> dict:
    """history: {year: {month: (revenue, days worked)}}.
    -> {amount, kind: 'two years' | 'one year' | 'provisional', years: {year: amount}}"""
    size = sum(days[m] * season[m] for m in range(1, 13))
    if history_months < cfg["min_history_months"]:
        rates = list(peer_rates)
        return {"amount": median(rates) * size if rates else None, "kind": "provisional", "years": {}}
    years, num, den = {}, 0.0, 0.0
    for back, w in enumerate(cfg["year_weights"], start=1):
        months = history.get(goal_year - back) or {}
        rate = daily_rate(months, season)
        if rate and sum(d for _, d in months.values()) >= cfg["min_year_days"]:
            years[goal_year - back] = rate * size
            num += w * rate * size
            den += w
    if not den:
        rates = list(peer_rates)
        return {"amount": median(rates) * size if rates else None, "kind": "provisional", "years": {}}
    return {"amount": num / den, "kind": "two years" if len(years) > 1 else "one year", "years": years}


# --- B. stretch -----------------------------------------------------------------
def money(x: float) -> str:
    if x >= 1_000_000:
        return f"${x / 1_000_000:.3f}".rstrip("0").rstrip(".") + "M"
    return f"${x / 1_000:,.0f}K"


def stretch_goal(base: float, kind: str = "two years", cfg: Mapping = SETTINGS) -> dict:
    """-> {goal, stretch, reason}"""
    lo, hi = round(base * (1 + cfg["stretch_min"]), 2), round(base * (1 + cfg["stretch_max"]), 2)
    goal = math.floor(hi / cfg["milestone"]) * cfg["milestone"]
    if goal < lo or goal <= 0:
        target = base * (1 + cfg["stretch_default"])
        for step in [cfg["round_to"], *cfg["round_to_small"]]:
            goal = math.floor(target / step + 0.5) * step
            if lo <= goal <= hi:
                break
    pct = goal / base - 1
    start = {"two years": f"Averaged {money(base)} over two years",
             "one year": f"On track for {money(base)} over a full year, based on one year",
             "provisional": f"New, so this starts from {money(base)}, the middle of similar agents"}[kind]
    end = " Provisional: a manager should set this one." if kind == "provisional" else ""
    return {"goal": int(goal), "stretch": pct, "reason": f"{start}, so {money(goal)} is a {pct:.0%} stretch.{end}"}


# --- D. months ------------------------------------------------------------------
def split_year(annual: int, weights: Mapping[int, float], manual: Mapping[int, int] | None = None) -> dict[int, int]:
    """Whole-dollar monthly goals that add up to `annual` exactly. Months set by
    hand are kept; the rest of the year is spread over the others."""
    fixed = {int(m): int(v) for m, v in (manual or {}).items()}
    if any(v < 0 for v in fixed.values()):
        raise GoalError("A monthly goal can't be below $0.")
    rest = annual - sum(fixed.values())
    free = [m for m in range(1, 13) if m not in fixed]
    if not free:
        if rest:
            raise GoalError(f"The months add up to ${annual - rest:,}, but the annual goal is ${annual:,}. "
                            "Change a month or the annual goal so they match.")
        return dict(sorted(fixed.items()))
    if rest <= 0:
        raise GoalError(f"The months set by hand add up to ${annual - rest:,}, which leaves nothing for the other "
                        f"{len(free)} months of a ${annual:,} goal. Lower a month or raise the annual goal.")
    total = sum(weights[m] for m in free)
    if total <= 0:
        raise GoalError("There are no working days in the months left to spread the goal over.")
    raw = {m: rest * weights[m] / total for m in free}
    out = {m: math.floor(v) for m, v in raw.items()}
    for m in sorted(free, key=lambda m: (out[m] - raw[m], m))[:rest - sum(out.values())]:
        out[m] += 1
    return dict(sorted({**out, **fixed}.items()))


def climb(weights: Mapping[int, float], cfg: Mapping = SETTINGS) -> dict[int, float]:
    """Make the run up to summer rise every month. Months that break the climb
    share their total with their neighbours, so the year and every month
    outside the bump stay as they were."""
    grow = 1 + cfg["climb_step"]
    blocks: list[list] = []           # [total, size, months], size = sum of grow**k
    for k, m in enumerate(range(cfg["climb_from"], cfg["climb_to"] + 1)):
        blocks.append([weights[m], grow ** k, [(m, grow ** k)]])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            t, s, ms = blocks.pop()
            blocks[-1] = [blocks[-1][0] + t, blocks[-1][1] + s, blocks[-1][2] + ms]
    out = dict(weights)
    for t, s, ms in blocks:
        out.update({m: t / s * k for m, k in ms})
    return out


def month_weights(season: Mapping[int, float], days: Mapping[int, float],
                  usual: Mapping[int, float] | None = None, cfg: Mapping = SETTINGS) -> dict[int, float]:
    """usual: working days before the agent's own booked time off. The climb is
    set on those, so real leave can still lower the month it falls in."""
    usual = usual or days
    smooth = climb({m: season[m] * usual[m] for m in range(1, 13)}, cfg)
    return {m: smooth[m] * days[m] / usual[m] if usual[m] else 0.0 for m in range(1, 13)}


# --- E + F. where the agent stands ------------------------------------------------
def pace_label(actual: float, expected: float, cfg: Mapping = SETTINGS) -> str:
    if expected <= 0 or actual >= expected * (1 - cfg["on_pace_within"]):
        return "On pace"
    return "Slightly behind" if actual >= expected * (1 - cfg["slightly_behind_within"]) else "Behind"


def month_status(goal: float, days: Mapping[date, float], today: date, sold_before_today: float,
                 sold_today: float = 0.0, cfg: Mapping = SETTINGS) -> dict:
    """`days` comes from expected_days for today's month. "Needed per day" uses
    only sales dated before today, so it holds still while today's come in."""
    total = sum(days.values())
    done = sum(w for d, w in days.items() if d < today)
    left = sum(w for d, w in days.items() if d >= today)
    sold = sold_before_today + sold_today
    expected = goal * done / total if total else 0.0
    gap = max(0.0, goal - sold_before_today)
    hit = sold >= goal
    ahead = [d for d in sorted(days) if d > today]
    return {"goal": goal, "sold": sold, "sold_today": sold_today, "hit": hit,
            "start_per_day": goal / total if total else None,
            "days_total": total, "days_left": left, "works_today": days.get(today, 0.0) >= 0.5,
            "needed_per_day": 0.0 if hit else (gap / max(left, 1.0) if left else None),
            "short": max(0.0, goal - sold),
            "next_day": next((d for d in ahead if days[d] >= 0.5), ahead[0] if ahead else None),
            "expected": expected, "ahead": sold - expected, "pace": pace_label(sold, expected, cfg)}


def year_status(months: Mapping[int, float], sold: Mapping[int, float], month: int, month_expected: float,
                cfg: Mapping = SETTINGS) -> dict:
    """months / sold: {month: dollars}. Later goals never move; `catch_up` is
    what each month still to come would need if a shortfall were made up."""
    goal, actual = sum(months.values()), sum(sold.values())
    expected = sum(months[m] for m in range(1, month)) + month_expected
    short = max(0.0, sum(months[m] - sold.get(m, 0.0) for m in range(1, month)))
    ahead = [m for m in range(month, 13)]
    base = sum(months[m] for m in ahead)
    return {"goal": goal, "sold": actual, "hit": actual >= goal, "expected": expected, "ahead": actual - expected,
            "pace": pace_label(actual, expected, cfg), "short_so_far": short,
            "catch_up": {m: months[m] + (short * months[m] / base if base else short / len(ahead)) for m in ahead}}


# --- G. estimated income ------------------------------------------------------------
# All-in pay as a share of what is sold. Across the hourly team, hourly pay about
# makes up for deductions, so commission plus hourly comes to about 9% (checked
# against 2026 payroll). Outbound agents are paid a flat 3% commission.
INCOME_RATE, OUTBOUND_RATE = 0.09, 0.03
EARNINGS_NOTE = "Estimated only, not a guarantee. Actual pay depends on services completed, cancellations and hours worked."


def income(goal: float, outbound: bool = False) -> dict:
    """Estimated total income if the agent sells exactly the year goal."""
    rate = OUTBOUND_RATE if outbound else INCOME_RATE
    return {"amount": round(goal * rate, -2), "rate": rate, "note": EARNINGS_NOTE}


# --- recalculating ------------------------------------------------------------------
def apply_recalculation(saved: Mapping | None, fresh: Mapping) -> dict:
    """fresh: {recommended, months, reason}. A goal a manager confirmed or
    edited keeps its active goal and months; only the recommendation moves."""
    if saved and (saved.get("status") == "Confirmed" or saved.get("edited")):
        return {**saved, "recommended": fresh["recommended"], "reason": fresh["reason"]}
    return {**(saved or {}), "recommended": fresh["recommended"], "active": fresh["recommended"],
            "months": dict(fresh["months"]), "reason": fresh["reason"], "status": "Recommended", "edited": False}


def spread_weeks(first_sunday: date, weekly: Iterable[float | None], year: int) -> dict[int, float]:
    """Weekly counts -> average per calendar day in each month of `year`."""
    tot = {m: 0.0 for m in range(1, 13)}
    n = {m: 0 for m in range(1, 13)}
    for i, v in enumerate(weekly):
        if v is None:
            continue
        for k in range(7):
            d = first_sunday + timedelta(days=7 * i + k)
            if d.year == year:
                tot[d.month] += v / 7
                n[d.month] += 1
    return {m: tot[m] / n[m] for m in tot if n[m]}
