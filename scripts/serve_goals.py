"""Try My Goals on this computer. Nothing real is changed and nothing is sent.

    python scripts/serve_goals.py          ->  http://127.0.0.1:8379
        Made-up agents and sales, pretending today is Tuesday, Nov 10, 2026.
        Every Refresh finds one more made-up sale.

    python scripts/serve_goals.py --real   ->  http://127.0.0.1:8380
        Your real agents and their recommended 2027 goals, on a temporary copy
        of data/isadash.sqlite. Goals come from data/goal_inputs.txt (the report
        run on the server); the copy has no 2027 sales, so those show as $0.

There is no sign-in, the real .env is ignored, and FieldRoutes, Genesys and
Google are never contacted. Stop it with Ctrl+C; the copy is thrown away.
"""
import json
import runpy
import sqlite3
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
runpy.run_path(str(ROOT / "scripts" / "serve_sample.py"), run_name="setup")     # placeholder settings, no .env
sys.path.insert(0, str(ROOT / "scripts"))

import sample_data  # noqa: E402
from isadash import cache, goalbook, goalplan, goals, goalsales, store, timeoff, webapp  # noqa: E402

REAL = "--real" in sys.argv
PORT = 8380 if REAL else 8379
clicks: list = []


def made_up_sale(settings, since, until):
    """What FieldRoutes would send back: one more sale on every refresh."""
    if REAL:
        return []
    clicks.append(len(clicks) + 1)
    return [{"subscriptionID": f"made-up-{n}", "soldBy": "9001", "dateAdded": f"2026-11-10 09:{n % 60:02d}:00",
             "contractValue": str(400 + 35 * n), "initialStatusText": "Pending", "source": "Source 21"} for n in clicks]


def main() -> None:
    import uvicorn
    d = Path(tempfile.mkdtemp(prefix="isadash_goals_"))
    db, fl, master, groups = d / "isadash.sqlite", d / "attribution.sqlite", d / "sourcing_master.csv", d / "groups.csv"
    if REAL:
        src, dst = sqlite3.connect(f"file:{(ROOT / 'data' / 'isadash.sqlite').as_posix()}?mode=ro", uri=True), sqlite3.connect(db)
        src.backup(dst)
        dst.close()
    else:
        sample_data.build(db, fl, master, groups)
        real_now, began = goalsales._now, goalsales._now()
        goalbook.today = lambda: date(2026, 11, 10)
        goalsales._now = lambda: sample_data.NOW + (real_now() - began)
    for k, v in dict(db_path=db, formleads_db=str(fl), sourcing_master=str(master), sourcing_groups=str(groups), app_password="",
                     admin_password="", commissions_db=str(ROOT.parent / "IS Commissions" / "data" / "commissions.sqlite") if REAL else str(d / "pay.sqlite")).items():
        object.__setattr__(webapp._settings, k, v)
    goalsales.refresh.__defaults__ = (False, made_up_sale)
    goalsales.SHARE_S = 0 if not REAL else 60
    cache.configure(db)
    conn = store.connect(db)
    if not REAL:                # how each made-up sale ended: 8 in 10 kept, the rest cancelled early
        pay = sqlite3.connect(d / "pay.sqlite")
        pay.execute("CREATE TABLE sub_status (subscription_id TEXT PRIMARY KEY, state TEXT, rate REAL)")
        pay.executemany("INSERT INTO sub_status VALUES (?,?,0.09)", [
            (r[0], "clawed_back" if n % 10 in (3, 7) else "vested") for n, r in enumerate(conn.execute("SELECT subscription_id FROM subscriptions"))])
        pay.commit()
        pay.close()
    if REAL:
        import goal_table
        report = goal_table.read(ROOT / "data" / "goal_inputs.txt")
        goalplan.collect = lambda conn, settings: (report, [])          # the report, never the network
        goalbook.recalculate(conn, webapp._settings, 2027, "goal table")
    else:
        goalplan.SECTIONS["LEADS"] = lambda *a: [["calls", y, w, 100 + 60 * (18 < w < 38)] for y in (2024, 2025, 2026) for w in range(1, 53)]
        store.set_config(conn, "sync_delta_watermark", json.dumps((sample_data.NOW - timedelta(hours=7)).isoformat()))
        s, _ = goalplan.collect(conn, webapp._settings)
        goalbook.recalculate(conn, webapp._settings, 2026, "sample", s)
        for i, a in enumerate(["Avery Stone", "Blake Rivers", "Casey Flint", "Devon Marsh", "Robin Vale"]):
            conn.execute("INSERT INTO users (email, name, kind, agent, permissions, status) VALUES (?,?,'agent',?,?,'active')",
                         (f"agent{i}@example.test", a, a, json.dumps(["me.numbers", "me.schedule"] + (["me.goals"] if i == 0 else []))))
        for r in conn.execute("SELECT agent, calc FROM agent_goals").fetchall():          # an ordinary Monday to Friday week
            c = json.loads(r["calc"])
            c["pattern"] = {k: 1.0 if k < 5 else 0.0 for k in range(7)}
            c["usual"] = c["days"] = goals.year_days(2026, c["pattern"])
            conn.execute("UPDATE agent_goals SET calc = ? WHERE agent = ?", (json.dumps(c), r["agent"]))
        # one agent in each state: on pace, behind, off today, goal hit; the rest wait for a manager
        goalbook.save(conn, 2026, "Avery Stone", {"active": 132_000, "manual_months": {"11": 21_000}}, "sample", confirm=True)
        goalbook.save(conn, 2026, "Blake Rivers", {"active": 185_000, "manual_months": {"11": 60_000}, "note": "Moved to mornings in May"}, "sample", confirm=True)
        goalbook.save(conn, 2026, "Casey Flint", {"active": 75_000, "manual_months": {"11": 9_000}}, "sample", confirm=True)
        timeoff.ensure(conn)
        conn.execute("INSERT INTO time_off_requests (agent, start_day, end_day, kind, status, requested_at) VALUES "
                     "('Casey Flint', '2026-11-10', '2026-11-11', 'pto', 'approved', '2026-11-01')")
        goalbook.save(conn, 2026, "Devon Marsh", {"active": 50_000}, "sample", confirm=True)
        conn.execute("DELETE FROM agent_goals WHERE agent = 'Finley Shaw'")            # someone with no goal yet, like a new hire
    conn.commit()
    conn.close()
    print(f"\nManager screen:  http://127.0.0.1:{PORT}/settings/goals\n"
          f"Agent screen:    http://127.0.0.1:{PORT}/my/goals?as={'Aaron%20Darrington' if REAL else 'Avery%20Stone'}\n", flush=True)
    uvicorn.run(webapp.app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
