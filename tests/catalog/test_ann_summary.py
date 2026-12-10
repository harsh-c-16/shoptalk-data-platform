"""Full-search ANN latency keeps each repetition's percentiles, not only one pooled figure."""

from pipelines.catalog import ann_experiment


def test_api_latency_reports_pooled_and_per_repetition_percentiles():
    api = []
    for repetition, base in ((1, 10.0), (2, 20.0), (3, 30.0)):
        for variant in ("R-EXACT", "R-ANN"):
            for offset in range(10):
                api.append(
                    {
                        "variant": variant,
                        "repetition": repetition,
                        "client_ms": base + offset,
                        "embedding_ms": 1.0,
                        "rank_ms": base,
                    }
                )
    client = ann_experiment.api_latency(api)["R-ANN"]["client_ms"]
    assert client["count"] == 30
    assert [run["p50"] for run in client["per_repetition"]] == [14.0, 24.0, 34.0]
    assert client["p50_median_of_repetitions"] == 24.0
    # Pooled nearest-rank p95 of all 30 values (10..39): rank ceil(0.95 * 30) = 29, so 38.
    assert client["p95"] == 38.0
    assert client["p95_median_of_repetitions"] == 29.0
