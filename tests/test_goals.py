"""The goal arithmetic (isadash/goals.py)."""
from __future__ import annotations

from datetime import date

import pytest

from isadash import goals as g

FLAT = {m: 1.0 for m in range(1, 13)}
SUMMER = g._norm({m: (2.0 if 5 <= m <= 9 else 1.0) for m in range(1, 13)})
MON_FRI = {d: 1.0 for d in range(5)}


def months(rate, days=20, season=FLAT, only=range(1, 13)):
    return {m: (rate * days * season[m], days) for m in only}


# --- stretch ---
@pytest.mark.parametrize("base,goal", [(800_000, 1_000_000), (880_000, 1_000_000)])
def test_dallins_checks(base, goal):
    assert g.stretch_goal(base)["goal"] == goal


def test_reason_reads_like_the_example():
    assert g.stretch_goal(880_000)["reason"] == "Averaged $880K over two years, so $1M is a 14% stretch."


def test_no_milestone_uses_15_percent_to_the_nearest_25k():
    assert g.stretch_goal(900_000 * 0.8)["goal"] == 825_000    # 828K -> 825K
    assert g.stretch_goal(1_050_000)["goal"] == 1_250_000      # a milestone in range
    assert g.stretch_goal(520_000)["goal"] == 600_000


def test_two_milestones_take_the_higher():
    assert g.stretch_goal(2_000_000)["goal"] == 2_500_000      # 2.25M and 2.5M are both in range


@pytest.mark.parametrize("base", [18_000, 43_000, 91_000, 212_000, 333_333, 760_000, 1_490_000])
def test_goal_always_stays_inside_the_stretch_range(base):
    assert 0.10 <= g.stretch_goal(base)["stretch"] <= 0.25


# --- baseline ---
def test_full_two_years_weighted_65_35():
    days = {m: 20 for m in FLAT}
    b = g.baseline({2026: months(4000), 2025: months(3000)}, 2027, days, FLAT, 24)
    assert b["kind"] == "two years"
    assert b["amount"] == pytest.approx(240 * (0.65 * 4000 + 0.35 * 3000))


def test_partial_year_is_not_dragged_down():
    days = {m: 20 for m in FLAT}
    b = g.baseline({2026: months(4000, only=range(7, 13))}, 2027, days, FLAT, 7)
    assert b["kind"] == "one year" and b["amount"] == pytest.approx(960_000)


def test_busy_season_only_is_not_inflated():
    days = {m: 20 for m in FLAT}
    b = g.baseline({2026: months(4000, season=SUMMER, only=range(5, 10))}, 2027, days, SUMMER, 8)
    assert b["amount"] == pytest.approx(960_000)


def test_leave_uses_days_worked_not_months():
    h = months(4000)
    h[3] = (4000 * 2, 2)
    b = g.baseline({2026: h}, 2027, {m: 20 for m in FLAT}, FLAT, 12)
    assert b["amount"] == pytest.approx(960_000)


def test_new_hire_gets_the_middle_of_similar_agents():
    b = g.baseline({2026: months(9000, only=[11, 12])}, 2027, {m: 20 for m in FLAT}, FLAT, 2, [1000, 2000, 5000])
    assert b["kind"] == "provisional" and b["amount"] == pytest.approx(480_000)
    assert "Provisional" in g.stretch_goal(b["amount"], b["kind"])["reason"]


def test_new_hire_with_nobody_to_compare_has_no_number():
    assert g.baseline({}, 2027, FLAT, FLAT, 1)["amount"] is None


# --- season and months ---
def test_season_ignores_who_was_on_the_team():
    cells = {("old", 2026, m): (1000 * 20 * SUMMER[m], 20) for m in FLAT}
    cells |= {("star", 2026, m): (5000 * 20 * SUMMER[m], 20) for m in range(6, 13)}
    idx = g.revenue_season(cells)
    assert all(idx[m] == pytest.approx(SUMMER[m], rel=1e-3) for m in FLAT)


def test_month_out_uses_the_team_pattern():
    own = g.agent_season({2026: months(4000, season=SUMMER, only=[m for m in range(1, 13) if m != 6])}, SUMMER)
    assert own[6] == SUMMER[6]


@pytest.mark.parametrize("annual", [1_000_000, 999_999, 775_001, 12])
def test_months_add_up_exactly(annual):
    w = {m: 1 / (m + 0.37) for m in FLAT}
    assert sum(g.split_year(annual, w).values()) == annual


def test_hand_set_months_are_kept():
    out = g.split_year(900_000, FLAT, {1: 10_000, 7: 200_000})
    assert out[1] == 10_000 and out[7] == 200_000 and sum(out.values()) == 900_000


def test_numbers_that_cannot_add_up_are_blocked():
    with pytest.raises(g.GoalError, match="leaves nothing"):
        g.split_year(100_000, FLAT, {1: 100_001})
    with pytest.raises(g.GoalError, match="add up to"):
        g.split_year(100_000, FLAT, {m: 1000 for m in FLAT})


# --- days ---
def test_closed_days_and_time_off_are_left_out():
    nov = g.expected_days(2027, 11, MON_FRI, time_off=[date(2027, 11, 1)])
    assert len(nov) == 22 - 2 - 1 and date(2027, 11, 25) not in nov


def test_booked_time_off_counts_toward_the_vacation_allowance():
    booked = [date(2027, 3, d) for d in range(1, 20)]
    free, some = g.year_days(2027, MON_FRI), g.year_days(2027, MON_FRI, time_off=booked)
    assert sum(free.values()) == pytest.approx(sum(some.values()))
    assert some[3] < free[3]


def test_starting_and_needed_per_day():
    days = g.expected_days(2027, 1, MON_FRI)                    # 21 weekdays
    s = g.month_status(21_000, days, date(2027, 1, 1), 0)
    assert s["start_per_day"] == s["needed_per_day"] == 1000 and s["pace"] == "On pace" and s["ahead"] == 0


def test_needed_holds_still_during_the_day():
    days = g.expected_days(2027, 1, MON_FRI)
    a = g.month_status(21_000, days, date(2027, 1, 13), 5000)
    b = g.month_status(21_000, days, date(2027, 1, 13), 5000, sold_today=3000)
    assert a["needed_per_day"] == b["needed_per_day"] and b["sold"] == 8000


def test_schedule_change_mid_month():
    today = date(2027, 1, 13)
    before = g.month_status(21_000, g.expected_days(2027, 1, MON_FRI), today, 8000)
    fewer = g.expected_days(2027, 1, MON_FRI, scheduled={date(2027, 1, d): False for d in range(18, 23)})
    after = g.month_status(21_000, fewer, today, 8000)
    assert after["days_left"] == before["days_left"] - 5
    assert after["needed_per_day"] == pytest.approx(13_000 / after["days_left"])


def test_goal_already_hit():
    s = g.month_status(10_000, g.expected_days(2027, 1, MON_FRI), date(2027, 1, 20), 9000, 1500)
    assert s["hit"] and s["needed_per_day"] == 0 and s["short"] == 0


def test_zero_days_left_and_day_off():
    s = g.month_status(10_000, g.expected_days(2027, 1, MON_FRI), date(2027, 1, 31), 4000)   # a Sunday
    assert s["days_left"] == 0 and s["needed_per_day"] is None and s["short"] == 6000
    assert not s["works_today"] and s["next_day"] is None


def test_last_day_of_the_month_and_no_days_at_all():
    s = g.month_status(10_000, g.expected_days(2027, 1, MON_FRI), date(2027, 1, 29), 4000)
    assert s["needed_per_day"] == 6000
    assert g.month_status(10_000, {}, date(2027, 1, 29), 0)["start_per_day"] is None


@pytest.mark.parametrize("sold,label", [(100, "On pace"), (95, "On pace"), (94, "Slightly behind"),
                                        (85, "Slightly behind"), (84, "Behind")])
def test_pace_labels(sold, label):
    assert g.pace_label(sold, 100) == label


def test_short_month_leaves_later_goals_alone():
    plan = {m: 100 for m in FLAT}
    y = g.year_status(plan, {1: 45}, 2, 0)
    assert y["short_so_far"] == 55 and plan[2] == 100
    assert y["catch_up"][2] == pytest.approx(105) and sum(y["catch_up"].values()) + 45 == pytest.approx(1200)


# --- earnings and recalculating ---
def test_earnings():
    assert g.earnings_at_goal(1_000_000, 70_000, 875_000)["amount"] == 80_000
    assert g.earnings_at_goal(1_000_000, None, 875_000) is None


@pytest.mark.parametrize("state", [{"status": "Confirmed", "edited": False}, {"status": "Recommended", "edited": True}])
def test_manager_goal_survives_a_recalculation(state):
    saved = {"active": 900_000, "recommended": 800_000, "months": {1: 900_000}, "reason": "old", **state}
    out = g.apply_recalculation(saved, {"recommended": 1_000_000, "months": {1: 1_000_000}, "reason": "new"})
    assert out["active"] == 900_000 and out["months"] == {1: 900_000} and out["recommended"] == 1_000_000


def test_untouched_goal_moves_with_a_recalculation():
    out = g.apply_recalculation(None, {"recommended": 5, "months": {1: 5}, "reason": "r"})
    assert g.apply_recalculation(out, {"recommended": 6, "months": {1: 6}, "reason": "r"})["active"] == 6


# --- the climb to summer (Dallin, 2026-12-30) ---
MARCH_BUMP = {1: 54, 2: 52, 3: 88, 4: 84, 5: 87, 6: 104, 7: 113, 8: 112, 9: 94, 10: 85, 11: 69, 12: 58}


def test_goals_rise_every_month_to_july():
    out = g.climb(MARCH_BUMP)
    for m in range(2, 7):
        assert out[m + 1] >= out[m] * 1.0199
    assert sum(out.values()) == pytest.approx(sum(MARCH_BUMP.values()))
    assert out[3] < 88 and out[4] > 84 and out[5] > 87
    assert {m: out[m] for m in (1, 2, 6, 7, 8, 9, 10, 11, 12)} == \
        pytest.approx({m: MARCH_BUMP[m] for m in (1, 2, 6, 7, 8, 9, 10, 11, 12)})


def test_climb_leaves_a_good_shape_alone():
    good = {**MARCH_BUMP, 3: 70, 4: 80, 5: 90}
    assert g.climb(good) == pytest.approx(good)


def test_booked_leave_still_lowers_its_month():
    usual = {m: 20.0 for m in range(1, 13)}
    w = g.month_weights({m: v / 80 for m, v in MARCH_BUMP.items()}, {**usual, 5: 10.0}, usual)
    full = g.month_weights({m: v / 80 for m, v in MARCH_BUMP.items()}, usual, usual)
    assert w[5] == pytest.approx(full[5] / 2)
    assert w[4] == pytest.approx(full[4])
