"""Power Score rules (Settings > Agents > Power Score Weights).

Since 2026-12-09 each metric is one rule holding a points scale and penalty
lines. Older saved shapes must convert with the same numbers, and a penalty
line may never overlap the scale (a rep can't earn points and take a penalty
for the same number).
"""
from __future__ import annotations

import pytest

from isadash.api.common import _DEFAULT_POWER_SCORE, _validate_power


def rule(metric, scale=(), penalties=()):
    return {"metric": metric, "scale": [list(x) for x in scale], "penalties": [list(x) for x in penalties]}


def v3(*metrics, bonuses=()):
    return {"version": 3, "metrics": list(metrics), "bonuses": list(bonuses)}


def test_defaults_keep_the_old_numbers():
    by = {m["metric"]: m for m in _DEFAULT_POWER_SCORE["metrics"]}
    assert by["conversion_pct"]["scale"][0] == [75, 8]
    assert by["quality_score"] == rule("quality_score", penalties=[[67, -2]])
    assert _DEFAULT_POWER_SCORE["bonuses"] == [{"metric": "rev", "points": [3, 2, 1]}]


def test_scale_and_penalties_on_one_metric():
    out = _validate_power(v3(rule("conversion_pct", [[60, 1], [80, 5], [70, 3]], [[50, -2], [40, -4]])))
    m = out["metrics"][0]
    assert m["scale"] == [[80, 5], [70, 3], [60, 1]]        # best first
    assert m["penalties"] == [[40, -4], [50, -2]]           # deepest first


def test_penalty_may_sit_on_the_bottom_line():
    _validate_power(v3(rule("conversion_pct", [[60, 1]], [[60, -2]])))


@pytest.mark.parametrize("bad, words", [
    (rule("conversion_pct", [[60, 1]], [[70, -2]]), "above the bottom"),
    (rule("avg_acw_s", [[60, 1]], [[50, -2]]), "below the bottom"),     # lower is better
    (rule("acv", [], [[600, 2]]), "must be negative"),
])
def test_refused(bad, words):
    with pytest.raises(ValueError, match=words):
        _validate_power(v3(bad))


def test_one_rule_per_metric_across_cards_and_bonuses():
    with pytest.raises(ValueError, match="only one"):
        _validate_power(v3(rule("rev", [[1, 1]]), bonuses=[{"metric": "rev", "points": [3]}]))


def test_v2_converts_and_joins_a_penalty_to_its_ladder():
    out = _validate_power({"version": 2,
                           "points": [{"metric": "acv", "scale": [[700, 2]]}],
                           "penalties": [{"metric": "acv", "threshold": 650, "penalty": -2},
                                         {"metric": "quality_score", "threshold": 67, "penalty": -2}],
                           "bonuses": [{"metric": "rev", "points": [3, 2, 1]}]})
    assert out["metrics"] == [rule("acv", [[700, 2]], [[650, -2]]),
                              rule("quality_score", penalties=[[67, -2]])]
    assert out["bonuses"] == [{"metric": "rev", "points": [3, 2, 1]}]
