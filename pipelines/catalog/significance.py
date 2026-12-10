"""Paired comparison of search modes on per-query NDCG@5: tests, power and error analysis.

Rankings come from a `relevance score` report, so any label file is scored without the database.
The first label file is primary; every other one reruns the same tests as a sensitivity check.
The three contrasts were fixed before any of these labels existed.

    python -m pipelines.catalog.significance compare --run ndcg.json --labels A.csv [B.csv ...] \
        --out report.json
    python -m pipelines.catalog.significance branches --namespace NS --query B11 --out b11.json
"""

import argparse
import hashlib
import itertools
import json
import math
import os
import random
from pathlib import Path
from statistics import NormalDist, mean, stdev

from pipelines.catalog.experiments import git_state
from pipelines.catalog.relevance import QUERIES, label_sources, ndcg_at_5, read_labels

CONTRASTS = (
    ("hybrid_exact", "lexical"),
    ("hybrid_ann", "hybrid_exact"),
    ("lexical", "filter_only"),
)
ALPHA, POWER, TARGET_DELTA, SEED = 0.05, 0.80, 0.05, 42
BOOTSTRAP, PERMUTATIONS, EXACT_LIMIT = 10_000, 100_000, 16
Z = NormalDist().inv_cdf(1 - ALPHA / 2) + NormalDist().inv_cdf(POWER)


def per_query_ndcg(run, labels):
    """{mode: {query_id: NDCG@5}} over queries with at least one positive label."""
    scores = {}
    for mode, report in run["modes"].items():
        scores[mode] = {}
        for row in report["per_query"]:
            judged = labels.get(row["query_id"])
            value = ndcg_at_5(row["ranked"], judged) if judged else None
            if value is not None:
                scores[mode][row["query_id"]] = value
    return scores


def sign_flip_p(differences, rng):
    """Two-sided paired permutation p-value: exact when few differences are non-zero."""
    nonzero = [d for d in differences if d != 0]
    if not nonzero:
        return 1.0
    observed = abs(sum(nonzero)) - 1e-12
    if len(nonzero) <= EXACT_LIMIT:
        flips = list(itertools.product((1, -1), repeat=len(nonzero)))
        hits = sum(
            abs(sum(s * d for s, d in zip(signs, nonzero, strict=True))) >= observed
            for signs in flips
        )
        return hits / len(flips)
    hits = sum(
        abs(sum(d if rng.random() < 0.5 else -d for d in nonzero)) >= observed
        for _ in range(PERMUTATIONS)
    )
    return (hits + 1) / (PERMUTATIONS + 1)


def holm(p_values):
    """Holm step-down adjusted p-values, in the input order."""
    order = sorted(range(len(p_values)), key=lambda i: p_values[i])
    adjusted, running = [0.0] * len(p_values), 0.0
    for rank, index in enumerate(order):
        running = max(running, min(1.0, (len(p_values) - rank) * p_values[index]))
        adjusted[index] = running
    return adjusted


def paired(scores, first, second, rng):
    queries = sorted(set(scores.get(first, {})) & set(scores.get(second, {})))
    diffs = [scores[first][q] - scores[second][q] for q in queries]
    if len(diffs) < 2:
        return {"queries": len(diffs), "status": "NOT_RUN", "reason": "fewer than 2 queries"}
    means = sorted(mean(rng.choice(diffs) for _ in diffs) for _ in range(BOOTSTRAP))
    sd = stdev(diffs)
    return {
        "queries": len(diffs),
        "mean_first": mean(scores[first][q] for q in queries),
        "mean_second": mean(scores[second][q] for q in queries),
        "mean_difference": mean(diffs),
        "bootstrap_95_ci": [means[int(0.025 * BOOTSTRAP)], means[int(0.975 * BOOTSTRAP) - 1]],
        "sd_difference": sd,
        "first_better": sum(d > 0 for d in diffs),
        "second_better": sum(d < 0 for d in diffs),
        "ties": sum(d == 0 for d in diffs),
        "p_sign_flip": sign_flip_p(diffs, rng),
        # Planning figures from the observed spread, not post-hoc power of this test.
        "minimum_detectable_effect": Z * sd / math.sqrt(len(diffs)),
        "queries_for_target_delta": math.ceil((Z * sd / TARGET_DELTA) ** 2),
    }


def compare(run, labels, specs):
    rng = random.Random(SEED)
    scores = per_query_ndcg(run, labels)
    tests = {f"{a} - {b}": paired(scores, a, b, rng) for a, b in CONTRASTS}
    measured = [t for t in tests.values() if "p_sign_flip" in t]
    for test, adjusted in zip(measured, holm([t["p_sign_flip"] for t in measured]), strict=True):
        test["p_holm"] = adjusted
        test["significant"] = adjusted < ALPHA
    strata = {spec["query_id"]: spec.get("stratum") for spec in specs}
    by_stratum = {}
    for mode, values in scores.items():
        for query, value in values.items():
            by_stratum.setdefault(strata.get(query), {}).setdefault(mode, []).append(value)
    return {
        "tests": tests,
        "by_stratum": {
            stratum: {m: {"mean": mean(v), "queries": len(v)} for m, v in modes.items()}
            for stratum, modes in sorted(by_stratum.items(), key=lambda item: str(item[0]))
        },
        "per_query": {
            query: {mode: scores[mode].get(query) for mode in scores}
            for query in sorted({q for values in scores.values() for q in values})
        },
    }


def conclusions(report):
    return {
        name: (
            math.copysign(1, t["mean_difference"]) if t["mean_difference"] else 0,
            t["significant"],
        )
        for name, t in report["tests"].items()
        if "significant" in t
    }


def run_compare(run_path, label_paths, queries=QUERIES):
    run = json.loads(Path(run_path).read_text(encoding="utf-8"))
    specs = json.loads(Path(queries).read_text(encoding="utf-8"))["queries"]
    reports = {}
    for path in label_paths:
        reports[str(path)] = {
            "label_sources": label_sources(path),
            "label_sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest(),
            **compare(run, read_labels(path), specs),
        }
    primary = conclusions(reports[str(label_paths[0])])
    return {
        "status": "MEASURED",
        "git": git_state(),
        "run": str(run_path),
        "run_commit": run.get("git"),
        "contrasts": [f"{a} - {b}" for a, b in CONTRASTS],
        "primary_labels": str(label_paths[0]),
        "reports": reports,
        # Same direction and same significance call as the primary label file, per contrast.
        "sensitivity_agrees": {
            path: {name: conclusions(report).get(name) == primary.get(name) for name in primary}
            for path, report in reports.items()
            if path != str(label_paths[0])
        },
    }


def branches(db, namespace, spec, encoder, depth=100):
    """Exact and HNSW candidate lists of one query, as the hybrid modes fuse them."""
    from services.catalog import search
    from services.catalog.embedding import vector_text
    from services.catalog.product_types import restrict_product_type
    from shared.contracts.catalog import ShoppingIntent

    intent = ShoppingIntent(**spec["request"]["intent"])
    vectors, _ = encoder.encode([intent.query_text])
    vector = vector_text(vectors[0])
    with db.transaction() as tx:
        where, parameters, eligible = search.filter_catalog(tx, intent, namespace)
        where, parameters = restrict_product_type(where, parameters, intent.query_text)
        lexical = [
            r["sku"]
            for r in search.rank_lexical(tx, where, parameters, depth, intent.query_text, None)
        ]
        exact = [r["sku"] for r in search.exact_search(tx, where, parameters, vector, depth)]
    with db.transaction() as tx:
        ann = [r["sku"] for r in search.ann_search(tx, where, parameters, vector, depth)]
    top = min(5, len(exact))
    return {
        "query_id": spec["query_id"],
        "eligible": eligible,
        "depth": depth,
        "ann_recall_at_5": len(set(ann[:5]) & set(exact[:5])) / top if top else None,
        "ann_recall_at_depth": len(set(ann) & set(exact)) / len(exact) if exact else None,
        "lexical_in_exact": len(set(lexical) & set(exact)),
        "lexical_in_ann": len(set(lexical) & set(ann)),
        "top5": {"lexical": lexical[:5], "exact": exact[:5], "ann": ann[:5]},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    comparing = commands.add_parser("compare")
    comparing.add_argument("--run", required=True, help="report written by relevance score")
    comparing.add_argument("--labels", nargs="+", required=True, help="primary file first")
    comparing.add_argument("--queries", default=str(QUERIES))
    comparing.add_argument("--out", required=True)
    branching = commands.add_parser("branches")
    branching.add_argument("--namespace", required=True)
    branching.add_argument("--query", required=True)
    branching.add_argument("--queries", default=str(QUERIES))
    branching.add_argument("--out", required=True)
    arguments = parser.parse_args()
    if arguments.command == "compare":
        report = run_compare(arguments.run, arguments.labels, arguments.queries)
    else:
        from services.catalog.database import Database
        from services.catalog.embedding import encoder_from_environment

        specs = json.loads(Path(arguments.queries).read_text(encoding="utf-8"))["queries"]
        spec = next(s for s in specs if s["query_id"] == arguments.query)
        db = Database(os.environ["CATALOG_DATABASE_URL"])
        report = {
            "git": git_state(),
            **branches(db, arguments.namespace, spec, encoder_from_environment()),
        }
    Path(arguments.out).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(arguments.out)


if __name__ == "__main__":
    main()
