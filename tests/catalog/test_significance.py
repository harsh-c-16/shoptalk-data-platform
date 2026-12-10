"""Paired tests, Holm, power planning and offline re-scoring, on hand-checkable numbers."""

import json
import math
import random

import pytest

from pipelines.catalog import significance


def test_exact_sign_flip_matches_hand_counts():
    rng = random.Random(0)
    # All four positive: only all-plus and all-minus are as extreme, so 2 of 16.
    assert significance.sign_flip_p([0.1, 0.2, 0.3, 0.4], rng) == pytest.approx(2 / 16)
    assert significance.sign_flip_p([0.5, -0.5], rng) == 1.0
    assert significance.sign_flip_p([0, 0, 0], rng) == 1.0
    # Zeros do not change the statistic under any flip.
    assert significance.sign_flip_p([0.1, 0.2, 0, 0], rng) == significance.sign_flip_p(
        [0.1, 0.2], rng
    )


def test_monte_carlo_branch_is_used_past_the_exact_limit(monkeypatch):
    monkeypatch.setattr(significance, "PERMUTATIONS", 2000)
    diffs = [0.1] * (significance.EXACT_LIMIT + 4)
    p = significance.sign_flip_p(diffs, random.Random(1))
    assert 0 < p <= 3 / 2001


def test_holm_steps_down_and_stays_monotone():
    assert significance.holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])
    assert significance.holm([0.5, 0.9]) == pytest.approx([1.0, 1.0])


def test_minimum_detectable_effect_uses_the_80_percent_power_constant():
    rng = random.Random(0)
    scores = {"a": {}, "b": {}}
    for index in range(36):
        scores["a"][f"Q{index}"] = 0.5 + (0.1 if index % 2 else -0.1)
        scores["b"][f"Q{index}"] = 0.5
    test = significance.paired(scores, "a", "b", rng)
    assert significance.Z == pytest.approx(2.8016, abs=1e-4)
    assert test["minimum_detectable_effect"] == pytest.approx(
        significance.Z * test["sd_difference"] / 6
    )
    expected_n = math.ceil((significance.Z * test["sd_difference"] / 0.05) ** 2)
    assert test["queries_for_target_delta"] == expected_n
    low, high = test["bootstrap_95_ci"]
    assert low <= test["mean_difference"] <= high
    assert test["first_better"] == test["second_better"] == 18


def run_file(tmp_path):
    ranked = {"Q1": ["A", "B"], "Q2": ["C", "D"], "Q3": ["E"]}
    swapped = {"Q1": ["B", "A"], "Q2": ["D", "C"], "Q3": ["E"]}
    run = {
        "git": {"commit": "x", "dirty": False},
        "modes": {
            mode: {"per_query": [{"query_id": q, "ranked": order[q]} for q in ("Q1", "Q2", "Q3")]}
            for mode, order in (
                ("lexical", ranked),
                ("hybrid_exact", swapped),
                ("hybrid_ann", swapped),
                ("filter_only", swapped),
            )
        },
    }
    path = tmp_path / "run.json"
    path.write_text(json.dumps(run), encoding="utf-8")
    return path


def test_offline_rescoring_skips_queries_without_a_positive_label(tmp_path):
    labels = {"Q1": {"A": 3, "B": 0}, "Q2": {"C": 0, "D": 2}, "Q3": {"E": 0}}
    run = json.loads(run_file(tmp_path).read_text(encoding="utf-8"))
    scores = significance.per_query_ndcg(run, labels)
    assert set(scores["lexical"]) == {"Q1", "Q2"}
    assert scores["lexical"]["Q1"] == 1.0 and scores["hybrid_exact"]["Q2"] == 1.0


def test_sensitivity_flags_a_label_file_that_reverses_a_conclusion(tmp_path):
    run = run_file(tmp_path)
    queries = tmp_path / "queries.json"
    queries.write_text(
        json.dumps({"queries": [{"query_id": q, "stratum": "broad"} for q in ("Q1", "Q2")]}),
        encoding="utf-8",
    )
    primary, reversed_ = tmp_path / "a.csv", tmp_path / "b.csv"
    primary.write_text("query_id,sku,label\nQ1,A,3\nQ1,B,0\nQ2,C,3\nQ2,D,0\n", encoding="utf-8")
    reversed_.write_text("query_id,sku,label\nQ1,A,0\nQ1,B,3\nQ2,C,0\nQ2,D,3\n", encoding="utf-8")
    report = significance.run_compare(run, [primary, reversed_], queries)
    test = report["reports"][str(primary)]["tests"]["hybrid_exact - lexical"]
    assert test["mean_difference"] < 0 and test["queries"] == 2
    assert report["sensitivity_agrees"][str(reversed_)]["hybrid_exact - lexical"] is False
    assert report["sensitivity_agrees"][str(reversed_)]["hybrid_ann - hybrid_exact"] is True
    strata = report["reports"][str(primary)]["by_stratum"]["broad"]
    assert strata["lexical"]["queries"] == 2
