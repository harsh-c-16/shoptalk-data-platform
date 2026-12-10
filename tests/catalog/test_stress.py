"""The stress ladder's accounting, without a database: a rejected call must stay visible."""

import itertools
import json
from types import SimpleNamespace

from pipelines.catalog import experiments
from services.catalog.errors import storage_unavailable


def test_stress_level_counts_rejections_and_violations_apart_from_latency(monkeypatch):
    calls = itertools.count()
    hit = SimpleNamespace(sku="FK-1", model_dump=lambda mode: {"sku": "FK-1"})

    def fake_search(db, events, request, context):
        if next(calls) % 3 == 0:
            raise storage_unavailable()
        return SimpleNamespace(hits=[hit])

    monkeypatch.setattr(experiments.search, "search_catalog", fake_search)
    monkeypatch.setattr(
        experiments, "hit_violations", lambda intent, found, path: ["wrong category"]
    )
    spec = json.loads(experiments.QUERIES.read_text(encoding="utf-8"))["queries"][0]

    # A known path means no database lookup: paths come from the untimed warm-up pass.
    context, paths = SimpleNamespace(namespace="bench-x"), {"FK-1": ["clothing"]}
    level = experiments.stress_level(
        None, [(spec, "lexical")], context, clients=2, seconds=0.05, paths=paths
    )

    completed = level["latency_ms"]["count"]
    assert level["clients"] == 2
    assert level["rejected"] > 0
    assert completed > level["rejected"]
    assert level["hard_filter_violations"] == completed
    assert level["completed_per_second"] == completed / level["seconds"]


def test_path_prefix_is_checked_against_the_listing_path():
    intent = {"category_path_prefix": ["Clothing", "Women's Clothing"]}
    hit = {"sku": "FK-1", "stock_available": 1, "category": "clothing"}
    assert experiments.hit_violations(intent, hit, ["clothing", "women's clothing", "kurtas"]) == []
    assert experiments.hit_violations(intent, hit, ["clothing", "men's clothing"]) == [
        "category_path"
    ]
    assert experiments.hit_violations(intent, hit, ["clothing"]) == ["category_path"]
    try:
        experiments.hit_violations(intent, hit)
    except ValueError as error:
        assert "FK-1" in str(error)
    else:
        raise AssertionError("a prefix query must not pass unchecked")
    assert experiments.hit_violations({}, hit) == []
