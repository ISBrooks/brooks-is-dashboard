"""The 2027 goal recommendations as a table, for review (reads files only).

    python scripts/goal_table.py [data/goal_inputs.txt] [--csv reports/goals_2027.csv]

Input is the output of scripts/report_goal_inputs.py. The calculation is
isadash/goalplan.py, the same one the dashboard uses.
"""
from __future__ import annotations

import argparse
import calendar
import csv
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from isadash import goalplan as gp  # noqa: E402
from isadash import goals as g  # noqa: E402

YEAR = 2027
PROJECTION = g.SETTINGS["projection"][YEAR]


def read(path: Path) -> dict[str, list[list[str]]]:
    raw = path.read_bytes()
    text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    out: dict = {}
    name, skip = "", False
    for row in csv.reader(io.StringIO(text)):
        if not row:
            continue
        if row[0].startswith("## "):
            name, skip = row[0][3:], True
            out[name] = []
        elif skip:
            skip = False
        else:
            if row[0] == "ERROR":
                raise SystemExit(f"section {name} failed on the server: {row}")
            out[name].append(row)
    return out


def build(path: Path) -> dict:
    return gp.recommend(read(path), YEAR, set(g.SETTINGS["no_goal"]))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("input", nargs="?", default=str(ROOT / "data" / "goal_inputs.txt"))
    ap.add_argument("--csv", default=str(ROOT / "reports" / "goals_2027.csv"))
    a = ap.parse_args()
    t = build(Path(a.input))
    for k in ("rev_idx", "lead_idx", "season"):
        print(f"{k:9}", " ".join(f"{t[k][m]:.2f}" for m in range(1, 13)))
    rows = sorted(t["rows"], key=lambda r: -r["goal"])
    for r in rows:
        J, L = (r["months"][1], r["days"][1]), (r["months"][7], r["days"][7])
        own = f"{r['own_pace']:,.0f}" if r["own_pace"] else "-"
        rate = f"{r['earn_rate']:.1%}" if r["earn_rate"] else "-"
        print(f"{r['agent']:18}{r['start']} {r['rev_2025']:>10,.0f}{r['rev_2026']:>11,.0f} base{r['baseline']:>10,.0f} "
              f"goal{r['goal']:>10,} {r['stretch']:.1%} {r['confidence']:11} own{own:>10} d{r['days_2027']:.0f} "
              f"Jan {J[0]:,}/{J[1]:.1f}d={J[0] / J[1]:,.0f} Jul {L[0]:,}/{L[1]:.1f}d={L[0] / L[1]:,.0f} earn {rate} "
              + " ".join(f"{y}:{v:,.0f}" for y, v in r["years"].items()))
    tot = sum(r["goal"] for r in rows)
    print(f"\ngoals {tot:,}  baselines {sum(r['baseline'] for r in rows):,.0f}  2025 {sum(r['rev_2025'] for r in rows):,.0f} "
          f" 2026 {sum(r['rev_2026'] for r in rows):,.0f}  2026 of agents who left (in the file) {t['gone_2026']:,.0f}")
    print(f"projection {PROJECTION:,}  gap {tot - PROJECTION:,}  share needed {PROJECTION / tot:.1%}")
    out = Path(a.csv)
    out.parent.mkdir(exist_ok=True)
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        mon = [calendar.month_abbr[m] for m in range(1, 13)]
        w.writerow(["Agent", "Team", "Inside sales start", "2025 revenue", "2026 revenue", "Baseline", "Recommended goal",
                    "Stretch %", "Confidence", "Reason", "Working days 2027", "January per day", "July per day",
                    *[f"{x} goal" for x in mon], "Est. earnings at goal"])
        for r in rows:
            w.writerow([r["agent"], r["team"], r["start"], round(r["rev_2025"]), round(r["rev_2026"]), round(r["baseline"]),
                        r["goal"], round(100 * r["stretch"], 1), r["confidence"], r["reason"], round(r["days_2027"]),
                        round(r["months"][1] / r["days"][1]), round(r["months"][7] / r["days"][7]),
                        *r["months"].values(), round(r["earnings"]) if r["earnings"] else ""])
    print("wrote", out)


if __name__ == "__main__":
    main()
