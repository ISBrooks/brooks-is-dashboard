"""Outbound agents' own payroll history, for their agent page.

Two sources, both read with the same parser because they share one layout
(the FieldRoutes "Sold Subscriptions" sheet with Commission Paid, Bonuses and
Incentives and TOTAL underneath):

  * manual  - the hand-run workbooks Dallin kept before the payroll app paid
              the outbound team (Jan through 2026-10-27). Uploaded once on
              Payroll -> Downloads -> Outbound team payroll; parsed here and
              stored in this dashboard's DB (outbound_hist_*), card columns
              dropped. Re-uploading an agent's workbook replaces their rows.
  * app     - each outbound payroll run's workbook, written by the commission
              engine (scripts/outbound_payroll.py). Read live, one sheet per
              agent; its totals are formulas, so they are recomputed here.

Pay rule (RULES §15): 3% flat of the Contract Value column (a shared sale
lists the agent's share), plus bonuses, never any deductions.

Customer and commission detail never goes into git (see .gitignore): that is
why history is uploaded rather than shipped as a file.
"""
from __future__ import annotations

import io
import json
import re
from datetime import date, datetime, timedelta

RATE = 0.03

# the manual sheets ran on these cut-offs (the last day each one paid); a
# sheet named "63026-72726", "728-830" or "Start - 62926" is matched to one by
# the month and day of the LAST date in its name
MANUAL_ENDS = ("2026-05-28", "2026-06-29", "2026-07-27", "2026-08-30",
               "2026-09-29", "2026-10-27")
MANUAL_FIRST_START = "2026-01-01"

DDL = """
CREATE TABLE IF NOT EXISTS outbound_hist_period (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  agent       TEXT NOT NULL,
  start_date  TEXT NOT NULL,
  end_date    TEXT NOT NULL,
  sheet       TEXT,
  commission  REAL NOT NULL,
  bonus       REAL NOT NULL,
  total       REAL NOT NULL,
  imported_at TEXT,
  imported_by TEXT
);
CREATE TABLE IF NOT EXISTS outbound_hist_line (
  period_id   INTEGER NOT NULL,
  customer_id TEXT,
  customer    TEXT,
  service     TEXT,
  sold        TEXT,
  initial     TEXT,
  cv          REAL,
  amount      REAL,
  note        TEXT
);
CREATE INDEX IF NOT EXISTS idx_outbound_hist_line ON outbound_hist_line(period_id);
"""


def ensure(conn) -> None:
    conn.executescript(DDL)


# ------------------------------------------------------------------ parse --

def _day(v) -> str:
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return ""


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _cid(v) -> str | None:
    """A customer ID cell: a number, or digits as text."""
    if isinstance(v, bool):
        return None
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str) and v.strip().isdigit():
        return v.strip()
    return None


def parse_sheet(ws) -> dict | None:
    """One Sold Subscriptions sheet -> {'rep', 'lines', 'commission', 'bonus',
    'total', 'bonus_notes'}; None when the sheet has no 'Customer ID' header.
    Only the columns an agent may see are kept (never card numbers or card
    holders' names)."""
    rows = list(ws.iter_rows(values_only=True))
    hdr_i = next((i for i, r in enumerate(rows) if r and "Customer ID" in r), None)
    if hdr_i is None:
        return None
    col = {str(h).strip(): j for j, h in enumerate(rows[hdr_i]) if h is not None}
    cv_j = col.get("Contract Value")
    if cv_j is None:
        return None

    def get(r, name):
        j = col.get(name)
        return r[j] if j is not None and j < len(r) else None

    lines, reps = [], []
    bonus, bonus_notes = 0.0, []
    comm_cell = total_cell = None
    in_bonus = False
    for r in rows[hdr_i + 1:]:
        if not r or all(v is None for v in r):
            continue
        cid = _cid(r[0])
        if cid is None:
            labels = {j: str(v).strip().lower() for j, v in enumerate(r) if isinstance(v, str)}
            # the footer: a label, its amount in the next column
            foot = next(((j, t) for j, t in labels.items()
                         if t.startswith(("commission paid", "bonses", "bonuses", "total"))), None)
            if foot:
                j, t = foot
                val = _num(r[j + 1]) if j + 1 < len(r) else None
                if t.startswith("commission paid"):
                    comm_cell, in_bonus = val, False
                elif t.startswith("total"):
                    total_cell, in_bonus = val, False
                else:
                    in_bonus = True
                    if val:
                        bonus += val
                        note = r[j + 2] if j + 2 < len(r) else None
                        if isinstance(note, str) and note.strip():
                            bonus_notes.append(note.strip())
                continue
            # an amount under Bonuses and Incentives, on its own row
            val = _num(r[cv_j]) if cv_j < len(r) else None
            if in_bonus and val:
                bonus += val
                note = r[cv_j + 1] if cv_j + 1 < len(r) else None
                if isinstance(note, str) and note.strip():
                    bonus_notes.append(note.strip())
            continue
        cv = _num(get(r, "Contract Value")) or 0.0
        rep = get(r, "Sales Rep")
        if isinstance(rep, str) and rep.strip():
            reps.append(rep.strip())
        note = get(r, "Note")
        lines.append({
            "customer_id": cid,
            "customer": (get(r, "Customer") or "").strip() if isinstance(get(r, "Customer"), str) else "",
            "service": (get(r, "Subscription") or "").strip() if isinstance(get(r, "Subscription"), str) else "",
            "sold": _day(get(r, "Date Sold")),
            "initial": _day(get(r, "Initial Service Date")),
            "cv": round(cv, 2),
            "amount": round(RATE * cv, 2),
            "note": note.strip() if isinstance(note, str) else "",
        })
    computed = round(RATE * sum(x["cv"] for x in lines), 2)
    # the manual sheets hold numbers; the app's workbook holds formulas (no
    # cached value), so the commission is 3% of the Contract Value column
    commission = round(comm_cell, 2) if comm_cell is not None else computed
    bonus = round(bonus, 2)
    total = round(total_cell, 2) if total_cell is not None else round(commission + bonus, 2)
    return {"rep": max(set(reps), key=reps.count) if reps else "",
            "lines": lines, "commission": commission, "computed": computed,
            "bonus": bonus, "total": total, "bonus_notes": bonus_notes}


def manual_end(title: str) -> str | None:
    """The manual cut-off a sheet name ends on: '93026-102726' -> 2026-10-27,
    '831-929' -> 2026-09-29, '09302026 - 10272026' -> 2026-10-27."""
    tokens = re.findall(r"\d+", title or "")
    if not tokens:
        return None
    last = tokens[-1]
    for e in MANUAL_ENDS:
        y, m, d = e.split("-")
        forms = {f"{int(m)}{int(d)}{y[2:]}", f"{int(m)}{int(d)}", f"{m}{d}{y}",
                 f"{m}{d}{y[2:]}", f"{int(m)}{d}{y[2:]}"}
        if last in forms:
            return e
    return None


def plan_import(data: bytes, agents: list[str], starts: dict[str, str] | None = None) -> dict:
    """Read one hand-run workbook. Returns {'agent', 'periods': [...]} or
    {'error'}. `agents` are the outbound agents on the commission roster;
    `starts` their roster start dates, for a sheet named 'Start - …'."""
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(data), data_only=True, read_only=False)
    except Exception as e:                       # noqa: BLE001 — not a workbook
        return {"error": f"Couldn't open that file as an Excel workbook ({type(e).__name__})."}
    periods, problems, reps = [], [], []
    for ws in wb.worksheets:
        p = parse_sheet(ws)
        if p is None:
            continue
        end = manual_end(ws.title)
        if not end:
            problems.append(f'"{ws.title}": the name doesn\'t end on a known manual pay date')
            continue
        if p["rep"]:
            reps.append(p["rep"])
        p.update(sheet=ws.title, end=end)
        periods.append(p)
    if not periods:
        return {"error": "No Sold Subscriptions sheets found in that workbook."
                + (" " + "; ".join(problems) if problems else "")}
    rep = max(set(reps), key=reps.count) if reps else ""
    agent = match_agent(rep, agents)
    if not agent:
        return {"error": f'The sheets are for "{rep or "?"}", who isn\'t an outbound agent '
                         "on the commission roster."}
    ends = sorted(p["end"] for p in periods)
    if len(set(ends)) != len(ends):
        return {"error": "Two sheets in that workbook end on the same pay date."}
    for p in periods:
        i = MANUAL_ENDS.index(p["end"])
        prev = [e for e in ends if e < p["end"]]
        if prev:
            p["start"] = (date.fromisoformat(prev[-1]) + timedelta(days=1)).isoformat()
        elif "start" in p["sheet"].lower():
            # their first sheet: from their roster start date, else their first sale
            sold = sorted(x["sold"] for x in p["lines"] if x["sold"])
            p["start"] = ((starts or {}).get(agent) or (sold[0] if sold else None)
                          or (MANUAL_FIRST_START if i == 0 else
                              (date.fromisoformat(MANUAL_ENDS[i - 1]) + timedelta(days=1)).isoformat()))
        else:
            p["start"] = (MANUAL_FIRST_START if i == 0 else
                          (date.fromisoformat(MANUAL_ENDS[i - 1]) + timedelta(days=1)).isoformat())
        if abs(p["computed"] - p["commission"]) > 0.05:
            problems.append(f'"{p["sheet"]}": Commission Paid ${p["commission"]:,.2f} isn\'t 3% '
                            f'of its contract values (${p["computed"]:,.2f}) — imported as written')
    periods.sort(key=lambda p: p["end"])
    return {"agent": agent, "rep": rep, "periods": periods, "problems": problems}


def save_import(conn, plan: dict, by: str) -> None:
    """Replace this agent's manual history with the planned periods."""
    ensure(conn)
    agent = plan["agent"]
    old = [r[0] for r in conn.execute(
        "SELECT id FROM outbound_hist_period WHERE agent = ?", (agent,))]
    for pid in old:
        conn.execute("DELETE FROM outbound_hist_line WHERE period_id = ?", (pid,))
    conn.execute("DELETE FROM outbound_hist_period WHERE agent = ?", (agent,))
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for p in plan["periods"]:
        pid = conn.execute(
            "INSERT INTO outbound_hist_period(agent, start_date, end_date, sheet, commission, "
            "bonus, total, imported_at, imported_by) VALUES(?,?,?,?,?,?,?,?,?)",
            (agent, p["start"], p["end"], p["sheet"], p["commission"], p["bonus"],
             p["total"], now, by)).lastrowid
        conn.executemany(
            "INSERT INTO outbound_hist_line(period_id, customer_id, customer, service, sold, "
            "initial, cv, amount, note) VALUES(?,?,?,?,?,?,?,?,?)",
            [(pid, x["customer_id"], x["customer"], x["service"], x["sold"], x["initial"],
              x["cv"], x["amount"], "") for x in p["lines"]])
    conn.commit()


def summary(conn) -> list[dict]:
    """What's been imported, per agent (the payroll card shows it)."""
    ensure(conn)
    out = []
    for r in conn.execute(
            "SELECT agent, COUNT(*) n, MIN(start_date) a, MAX(end_date) b, SUM(total) t, "
            "MAX(imported_at) at FROM outbound_hist_period GROUP BY agent ORDER BY agent"):
        out.append({"agent": r["agent"], "periods": r["n"], "start": r["a"], "end": r["b"],
                    "total": round(r["t"] or 0, 2), "imported_at": r["at"]})
    return out


# ------------------------------------------------------------------- read --

def norm(name: str | None) -> str:
    return " ".join((name or "").split()).casefold()


def match_agent(name: str, agents: list[str]) -> str | None:
    """Exact (case/space-insensitive), else same first name and same last
    surname word if that is unique ('Micah Guzman' -> 'Micah De Guzman')."""
    n = norm(name)
    for a in agents:
        if norm(a) == n:
            return a
    parts = n.split()
    if len(parts) < 2:
        return None
    close = [a for a in agents
             if norm(a).split()[:1] == parts[:1] and norm(a).split()[-1:] == parts[-1:]]
    return close[0] if len(close) == 1 else None


def manual_periods(conn, agent: str) -> list[dict]:
    """An agent's uploaded history. It was saved under the payroll roster's
    spelling of their name ('Micah Guzman'), which can differ from their
    login's ('Micah De Guzman')."""
    ensure(conn)
    stored = [r[0] for r in conn.execute("SELECT DISTINCT agent FROM outbound_hist_period")]
    agent = match_agent(agent, stored) or agent
    out = []
    for p in conn.execute(
            "SELECT * FROM outbound_hist_period WHERE agent = ? ORDER BY end_date DESC",
            (agent,)).fetchall():
        lines = [dict(x) for x in conn.execute(
            "SELECT customer_id, customer, service, sold, initial, cv, amount, note "
            "FROM outbound_hist_line WHERE period_id = ? ORDER BY sold DESC, customer_id",
            (p["id"],))]
        out.append({"source": "manual", "start": p["start_date"], "end": p["end_date"],
                    "commission": p["commission"], "bonus": p["bonus"], "total": p["total"],
                    "accounts": len(lines), "lines": lines, "bonus_notes": []})
    return out


_WB_CACHE: dict[str, tuple[float, dict]] = {}


def app_period(path, agent: str) -> dict | None:
    """One agent's sheet in an app run's workbook, or None if they have none."""
    from openpyxl import load_workbook
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    key = str(path)
    hit = _WB_CACHE.get(key)
    if not hit or hit[0] != mtime:
        wb = load_workbook(str(path), data_only=True)
        sheets = {}
        for ws in wb.worksheets:
            if ws.title == "Summary":
                continue
            p = parse_sheet(ws)
            if p is None:
                continue
            # the engine names each sheet after the agent (A1 says so too)
            who = str(ws["A1"].value or "")
            who = who.split("—", 1)[1].strip() if "—" in who else ws.title
            sheets[who] = p
        _WB_CACHE[key] = (mtime, sheets)
        hit = _WB_CACHE[key]
    # the engine names sheets with the payroll roster's spelling ('Micah
    # Guzman'); the page asks with the login's ('Micah De Guzman')
    who = match_agent(agent, list(hit[1]))
    p = hit[1].get(who) if who else None
    if p is None:
        return None
    # a formula total has no cached value: commission + bonuses
    return {**p, "commission": p["computed"], "total": round(p["computed"] + p["bonus"], 2)}

