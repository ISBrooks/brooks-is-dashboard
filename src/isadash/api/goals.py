"""My Goals: the agent page's goals tab and Settings -> Goals.

An agent login only ever gets its own agent's goal: the name comes from the
login, never from the request. A manager needs settings.goals (or
settings.users, which already previews any agent's page).
"""
from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse

from .. import goalbook, goalpay, goalsales
from ..goals import GoalError
from ..store import connect
from .accounts import _actor
from .agent_page import _NO_AGENT
from .common import _perms, _settings, _user, app


def _whose(request: Request, as_agent: str) -> tuple[str | None, bool]:
    """(agent, is a manager looking at someone's page)"""
    u = _user(request)
    if u and u["kind"] == "agent":
        return u["agent"] or None, False
    if as_agent and {"settings.goals", "settings.users"} & _perms(request):
        return as_agent.strip() or None, True
    return None, False


def _mine(conn, agent: str, manager: bool) -> dict:
    on = goalbook.today()
    year = goalbook.goal_year(conn, on)
    row = goalbook.get(conn, year, agent)
    if not row or (row["status"] != "Confirmed" and not manager):
        return {"agent": agent, "year": year, "goal": None}
    sold = goalsales.sold_by_day(conn, year, agent).get(agent, {})
    out = {"agent": agent, "year": year, "goal": goalbook.standing(row, goalbook.Calendar(conn), sold, on,
                                                                                 goalpay.estimate(conn, _settings, row)),
           "updated": goalsales.as_of(conn)}
    if manager:
        out["hidden_why"] = ("not confirmed" if row["status"] != "Confirmed"
                             else None if goalbook._logins(conn).get(agent) else "switched off")
    return out


@app.get("/api/my/goals")
def api_my_goals(request: Request, as_agent: str = ""):
    agent, manager = _whose(request, as_agent)
    if not agent:
        return JSONResponse(_NO_AGENT, status_code=403)
    conn = connect(_settings.db_path)
    try:
        return _mine(conn, agent, manager)
    finally:
        conn.close()


@app.post("/api/my/goals/refresh")
def api_my_goals_refresh(request: Request, body: dict | None = None, as_agent: str = ""):
    """Look for sales booked since the last sync, then answer like GET. This
    is not the dashboard's sync: see goalsales.py for what it leaves alone."""
    agent, manager = _whose(request, as_agent)
    if not agent:
        return JSONResponse(_NO_AGENT, status_code=403)
    state = goalsales.refresh(_settings, auto=bool((body or {}).get("auto")))["state"]
    conn = connect(_settings.db_path)
    try:
        return {**_mine(conn, agent, manager), "refresh": state}
    finally:
        conn.close()


# --- Settings -> Goals ----------------------------------------------------------
def _run(fn):
    """Open the database, run one manager action, and turn a GoalError into
    the message the manager sees."""
    conn = connect(_settings.db_path)
    try:
        return fn(conn)
    except GoalError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except (KeyError, TypeError, ValueError):
        return JSONResponse({"error": "Something in that form wasn't readable. Check the numbers and try again."}, status_code=400)
    finally:
        conn.close()


@app.get("/api/goals")
def api_goals(year: int = 0):
    def go(conn):
        on = goalbook.today()
        return goalbook.overview(conn, _settings, year or goalbook.goal_year(conn, on), on)
    return _run(go)


@app.get("/api/goals/agent")
def api_goals_agent(agent: str, year: int):
    return _run(lambda conn: goalbook.detail(conn, _settings, year, agent))


@app.post("/api/goals/preview")
def api_goals_preview(body: dict):
    """What the months would be, for the form as it stands. Saves nothing."""
    def go(conn):
        old = goalbook.get(conn, int(body["year"]), body["agent"])
        if not old:
            raise GoalError("That agent has no goal yet.")
        new = goalbook.edited(old, body)
        return {"months": new["months"], "earnings": goalpay.estimate(conn, _settings, new)}
    return _run(go)


@app.post("/api/goals/save")
def api_goals_save(body: dict, request: Request):
    def go(conn):
        goalbook.save(conn, int(body["year"]), body["agent"], body, _actor(request), confirm=body.get("confirm") is True)
        return {"ok": True, **goalbook.detail(conn, _settings, int(body["year"]), body["agent"])}
    return _run(go)


@app.post("/api/goals/reset")
def api_goals_reset(body: dict, request: Request):
    def go(conn):
        goalbook.reset(conn, int(body["year"]), body["agent"], _actor(request))
        return {"ok": True, **goalbook.detail(conn, _settings, int(body["year"]), body["agent"])}
    return _run(go)


@app.post("/api/goals/visible")
def api_goals_visible(body: dict, request: Request):
    def go(conn):
        goalbook.set_visible(conn, body["agent"], body.get("on") is True, _actor(request))
        return {"ok": True}
    return _run(go)


@app.post("/api/goals/add")
def api_goals_add(body: dict, request: Request):
    """A goal for someone who has none yet (a new hire)."""
    def go(conn):
        goalbook.add(conn, int(body["year"]), body["agent"], body["active"], _actor(request), goalbook.today())
        return {"ok": True, **goalbook.detail(conn, _settings, int(body["year"]), body["agent"])}
    return _run(go)
