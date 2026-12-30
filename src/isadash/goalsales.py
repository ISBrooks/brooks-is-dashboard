"""Sales for My Goals: what an agent has sold, including the last few minutes.

The dashboard's own sales (the `subscriptions` table) move once a night, with
the full sync. The Refresh button on My Goals adds what FieldRoutes has booked
since then, without touching that sync or any other tab:

  - it only READS FieldRoutes: subscriptions added since the last full sync
  - it only WRITES `goal_live_sales`, a table nothing else reads. Never
    `subscriptions`, `customers` or the sync's bookmark
  - one pull is shared by everyone; a second click inside a minute gets the
    same answer, so 24 agents refreshing costs what one does
  - if a full sync is running, or FieldRoutes doesn't answer, the last numbers
    stay up with their time

Which sales count is the IS #'s "Sold" rule (api_scorecard): Completed or
Pending first service, upsells out, renewals in, by Pacific sale date.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import date, datetime, timedelta, timezone

from . import sync
from .fieldroutes import FieldRoutesClient, parse_fr_datetime_to_utc
from .goalplan import PACIFIC, UPSELL, seller_ids
from .store import connect, get_config

log = logging.getLogger(__name__)

SHARE_S = 60            # a click inside this gets the last answer
AUTO_S = 240            # the page's own refreshes (every 5 minutes) share for longer
MAX_DAYS_BACK = 14      # if the full sync has been down for longer than this, stop here

_lock = threading.Lock()
_state: dict = {"at": None, "ok_utc": None, "error": None}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def synced_at(conn) -> datetime | None:
    """When the last complete full sync started: `subscriptions` holds
    everything FieldRoutes had up to then."""
    raw = get_config(conn, "sync_delta_watermark")
    try:
        return datetime.fromisoformat(json.loads(raw)) if raw else None
    except (ValueError, TypeError):
        return None


def _pull(settings, since: str, until: str) -> list[dict]:
    with FieldRoutesClient(settings.pestroutes_base_url, settings.pestroutes_auth_key,
                           settings.pestroutes_auth_token) as fr:
        return fr.pull_subscriptions(since, until, settings.pestroutes_office_ids)


def refresh(settings, auto: bool = False, pull=_pull) -> dict:
    """Fetch the newest sales. Always returns {"state": ...}: 'updated',
    'recent' (someone just did), 'working' (someone is doing it now),
    'syncing' (the full sync is running) or 'failed'."""
    def recent() -> bool:
        return _state["at"] is not None and time.monotonic() - _state["at"] < (AUTO_S if auto else SHARE_S)

    if sync.STATE["running"]:
        return {"state": "syncing"}
    if recent():
        return {"state": "failed" if _state["error"] else "recent"}
    if not _lock.acquire(blocking=False):
        return {"state": "working"}
    try:
        if recent():
            return {"state": "failed" if _state["error"] else "recent"}
        started = _now()
        conn = connect(settings.db_path)
        try:
            synced = synced_at(conn)
        finally:
            conn.close()
        today = started.astimezone(PACIFIC).date()
        since = max((synced or started).astimezone(PACIFIC).date(), today - timedelta(days=MAX_DAYS_BACK))
        try:
            rows = pull(settings, since.isoformat(), today.isoformat())
        except Exception as e:                      # noqa: BLE001 - keep the last numbers up
            log.warning("goal refresh failed: %s", type(e).__name__)
            _state.update(at=time.monotonic(), error=type(e).__name__)
            return {"state": "failed"}
        _save(settings, rows, started)
        _state.update(at=time.monotonic(), ok_utc=started.isoformat(), error=None)
        return {"state": "updated"}
    finally:
        _lock.release()


def _save(settings, rows: list[dict], fetched: datetime) -> None:
    out = []
    for r in rows:
        added = parse_fr_datetime_to_utc(r.get("dateAdded"))
        if not added or not r.get("subscriptionID"):
            continue
        try:
            value = float(r.get("contractValue") or 0)
        except (TypeError, ValueError):
            value = 0.0
        out.append((str(r["subscriptionID"]), str(r.get("soldBy") or "0"), added.isoformat(), value,
                    r.get("initialStatusText"), r.get("source"), fetched.isoformat()))
    conn = connect(settings.db_path)
    try:
        with conn:      # one short write: the new set replaces the old one whole
            conn.execute("DELETE FROM goal_live_sales")
            conn.executemany("INSERT OR REPLACE INTO goal_live_sales VALUES (?,?,?,?,?,?,?)", out)
    finally:
        conn.close()


def sold_by_day(conn, year: int, agent: str | None = None) -> dict[str, dict[date, float]]:
    """{agent: {Pacific day: revenue}} for one year. The nightly sync's sales,
    plus the refresh's where it is the newer of the two, matched by
    subscription so nothing counts twice."""
    who = seller_ids(conn, agent)
    lo = datetime(year, 1, 1, tzinfo=PACIFIC).astimezone(timezone.utc).isoformat()
    hi = datetime(year + 1, 1, 1, tzinfo=PACIFIC).astimezone(timezone.utc).isoformat()
    cols = "subscription_id, sold_by, date_added_utc, contract_value, initial_status, source"
    synced = synced_at(conn)
    live = {r["subscription_id"]: r for r in conn.execute(f"SELECT {cols} FROM goal_live_sales WHERE fetched_at > ?",
                                                          (synced.isoformat() if synced else "",))}
    q, args = f"SELECT {cols} FROM subscriptions WHERE date_added_utc >= ? AND date_added_utc < ?", [lo, hi]
    if agent is not None:
        q, args = q + f" AND sold_by IN ({','.join('?' * len(who))})", args + list(who)
    rows = [r for r in conn.execute(q, args) if r["subscription_id"] not in live]
    out: dict = {}
    for r in rows + [r for r in live.values() if lo <= r["date_added_utc"] < hi]:
        name = who.get(str(r["sold_by"]))
        if not name or r["initial_status"] not in ("Completed", "Pending") or (r["source"] or "").upper() in UPSELL:
            continue
        day = datetime.fromisoformat(r["date_added_utc"]).astimezone(PACIFIC).date()
        d = out.setdefault(name, {})
        d[day] = d.get(day, 0.0) + (r["contract_value"] or 0.0)
    return out


def as_of(conn) -> str | None:
    """The moment the numbers on My Goals are good to (UTC)."""
    synced = synced_at(conn)
    live = conn.execute("SELECT MAX(fetched_at) FROM goal_live_sales").fetchone()[0]
    times = [t for t in (synced.isoformat() if synced else None, live, _state["ok_utc"]) if t]
    return max(times, key=datetime.fromisoformat) if times else None
