"""LLM relevance judge: the approved rubric as its prompt, checked against ESCI human labels.

Its labels are LLM-judged, never human. One call grades every pooled listing of one query, and every
response is cached, so a rerun makes no new calls. The ESCI check uses the same one-query-per-call
format, so its kappa describes the judge as it is used on the pool.

    python -m pipelines.catalog.judge esci-sample --examples E.parquet --products P.parquet
    python -m pipelines.catalog.judge esci --model M --part test --out report.json
    python -m pipelines.catalog.judge pool --model M --pool pool.csv --out labels.csv
    python -m pipelines.catalog.judge agree --labels A.csv B.csv --out report.json
    python -m pipelines.catalog.judge views --model M (--part test | --pool pool.csv) --out v.jsonl

GEMINI_API_KEY must be set for any command that may call a model served by the Gemini API
(`gemini-*` or `gemma-*`). Any other judge never calls anything: its answers were recorded against
the exact prompts `views` writes, in a cache file passed with --cache.
"""

import argparse
import csv
import hashlib
import html
import json
import os
import random
import re
import time
from pathlib import Path

import httpx

from pipelines.catalog.experiments import git_state
from pipelines.catalog.relevance import LABEL_COLUMNS, read_labels

ROOT = Path(__file__).resolve().parents[2]
RUBRIC = ROOT / "docs/harsh/relevance_rubric.md"
ESCI_SAMPLE = ROOT / "contracts/data/catalog/esci_sample.csv"
ESCI_TEXT = ROOT / "artifacts/esci/products.csv"
CACHE = ROOT / "artifacts/relevance/judge_cache.jsonl"
ESCI_SOURCE = "github.com/amazon-science/esci-data@7916cdf6ab75a462e77f20ab40428a10923998d5"
ESCI_GRADES = {"E": 3, "S": 2, "C": 1, "I": 0}
SEED, PER_CLASS, MAX_PER_QUERY = 42, 100, 10
API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GENERATION = {"temperature": 0, "responseMimeType": "application/json"}
SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "grades": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "item": {"type": "INTEGER"},
                    "reason": {"type": "STRING"},
                    "grade": {"type": "INTEGER"},
                    "unsure": {"type": "BOOLEAN"},
                },
                "required": ["item", "reason", "grade", "unsure"],
                "propertyOrdering": ["item", "reason", "grade", "unsure"],
            },
        }
    },
    "required": ["grades"],
}


def order(*parts):
    return hashlib.sha256(":".join(map(str, (SEED, *parts))).encode()).hexdigest()


def plain(text):
    """Product text without HTML tags or runs of whitespace."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text or "")).split())


# --- prompt -----------------------------------------------------------------------------------


def system_prompt():
    text = RUBRIC.read_text(encoding="utf-8")
    rubric = text[text.index("## What the judge sees") : text.index("## Scope")].strip()
    return (
        "You grade search results for an online shop. Follow this rubric exactly.\n\n"
        f"{rubric}\n\n"
        "Grade each listing on its own against the query. The listings are in no particular order "
        "and are not ranked against each other. Give one entry per listing number, with a reason "
        "of at most 12 words."
    )


def batch_prompt(query, constraints, listings):
    """listings: dicts with title and optional category, brand, price_minor, description."""
    lines = [f"Query: {query}", f"Constraints: {constraints or 'none'}", "", "Listings:"]
    for number, listing in enumerate(listings, 1):
        lines.append(f"[{number}] Title: {listing['title']}")
        if listing.get("category"):
            lines.append(f"    Category: {listing['category']}")
        if listing.get("brand"):
            lines.append(f"    Brand: {listing['brand']}")
        if listing.get("price_minor") not in (None, ""):
            lines.append(f"    Price: Rs {int(listing['price_minor']) / 100:.2f}")
        description = listing.get("description") or "none"
        lines.append(f"    Description (first 300 characters): {description}")
    return "\n".join(lines)


def parse_grades(text, count):
    """{item number: (grade, unsure, reason)}; anything malformed stays out and so unjudged."""
    try:
        # raw_decode ignores trailing text: Gemma sometimes closes its JSON with a stray ``` fence.
        entries = json.JSONDecoder().raw_decode(str(text).strip())[0]["grades"]
    except (TypeError, ValueError, KeyError):
        return {}
    grades = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        item, grade = entry.get("item"), entry.get("grade")
        if (
            isinstance(item, int)
            and 1 <= item <= count
            and item not in grades
            and grade in (0, 1, 2, 3)
            and not isinstance(grade, bool)
        ):
            grades[item] = (grade, bool(entry.get("unsure")), str(entry.get("reason", "")))
    return grades


# --- cached model calls -----------------------------------------------------------------------


class QuotaExhausted(RuntimeError):
    pass


class Judge:
    """Gemini generateContent at temperature 0, with an append-only response cache."""

    def __init__(self, model, *, key=None, cache=CACHE, post=None, sleep=time.sleep):
        self.model, self.api_key, self.cache_path = model, key, Path(cache)
        self.post, self.sleep = post or self._post, sleep
        self.cache = {}
        if self.cache_path.exists():
            for line in self.cache_path.read_text(encoding="utf-8").splitlines():
                entry = json.loads(line)
                self.cache[entry["key"]] = entry

    def body(self, system, user):
        return {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {**GENERATION, "responseSchema": SCHEMA},
        }

    def key(self, body):
        return hashlib.sha256(json.dumps([self.model, body], sort_keys=True).encode()).hexdigest()

    def call(self, system, user):
        body = self.body(system, user)
        key = self.key(body)
        if key in self.cache:
            return self.cache[key]
        response = self.post(body)
        parts = response.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        entry = {
            "key": key,
            "model": self.model,
            "model_version": response.get("modelVersion"),
            "text": "".join(part.get("text", "") for part in parts if not part.get("thought")),
            "finish_reason": response.get("candidates", [{}])[0].get("finishReason"),
            "usage": response.get("usageMetadata"),
        }
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        with self.cache_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, sort_keys=True) + "\n")
        self.cache[key] = entry
        return entry

    def _post(self, body, attempts=8):
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY is required for an uncached judge call")
        for attempt in range(attempts):
            try:
                response = httpx.post(
                    API.format(model=self.model),
                    headers={"x-goog-api-key": self.api_key},
                    json=body,
                    timeout=300,
                )
            except httpx.TransportError:
                self.sleep(min(15 * 2**attempt, 300))
                continue
            if response.status_code == 200:
                return response.json()
            error = response.json().get("error", {}) if response.content else {}
            if response.status_code == 429:
                if "PerDay" in json.dumps(error):
                    raise QuotaExhausted(f"{self.model}: free-tier daily quota used up")
                delay = next(
                    (
                        float(detail["retryDelay"].rstrip("s"))
                        for detail in error.get("details", [])
                        if "retryDelay" in detail
                    ),
                    60.0,
                )
                self.sleep(delay + 1)
            elif response.status_code in (500, 502, 503, 504):
                self.sleep(min(15 * 2**attempt, 300))
            else:
                raise RuntimeError(f"{self.model}: HTTP {response.status_code} {error}")
        raise RuntimeError(f"{self.model}: no answer after {attempts} attempts")

    def grade(self, query, constraints, listings):
        entry = self.call(system_prompt(), batch_prompt(query, constraints, listings))
        return entry, parse_grades(entry["text"], len(listings))


def source_name(versions):
    rubric = hashlib.sha256(RUBRIC.read_bytes()).hexdigest()[:12]
    return f"llm:{'+'.join(sorted(v or 'unknown' for v in versions))}:rubric-{rubric}"


# --- agreement --------------------------------------------------------------------------------


def weighted_kappa(pairs, k=4):
    """Quadratic-weighted Cohen's kappa for (a, b) grades in 0..k-1; None when undefined."""
    if not pairs:
        return None
    n = len(pairs)
    rows = [sum(a == i for a, _ in pairs) for i in range(k)]
    cols = [sum(b == j for _, b in pairs) for j in range(k)]
    observed = sum((a - b) ** 2 for a, b in pairs) / n
    expected = sum(rows[i] * cols[j] * (i - j) ** 2 for i in range(k) for j in range(k)) / n**2
    return None if expected == 0 else 1 - observed / expected


def agreement(pairs, clusters, *, seed=SEED, resamples=2000):
    """Pairs are (reference, other); clusters names each pair's query.

    Pairs from one query are not independent, so the interval resamples whole queries.
    Positive mean_difference means the other labeller grades higher.
    """
    rng = random.Random(seed)
    groups = {}
    for pair, cluster in zip(pairs, clusters, strict=True):
        groups.setdefault(cluster, []).append(pair)
    names = sorted(groups)
    kappas = sorted(
        value
        for value in (
            weighted_kappa([p for _ in names for p in groups[rng.choice(names)]])
            for _ in range(resamples)
        )
        if value is not None
    )
    confusion = [[sum(a == i and b == j for a, b in pairs) for j in range(4)] for i in range(4)]
    return {
        "pairs": len(pairs),
        "clusters": len(names),
        "weighted_kappa": weighted_kappa(pairs),
        "kappa_95_ci": [kappas[int(0.025 * len(kappas))], kappas[int(0.975 * len(kappas)) - 1]]
        if kappas
        else None,
        "exact_agreement": sum(a == b for a, b in pairs) / len(pairs) if pairs else None,
        "mean_difference": sum(b - a for a, b in pairs) / len(pairs) if pairs else None,
        "other_higher": sum(b > a for a, b in pairs),
        "other_lower": sum(b < a for a, b in pairs),
        "confusion_reference_rows_other_columns": confusion,
    }


# --- ESCI sample and check --------------------------------------------------------------------


def esci_sample(examples, products):
    """Pick the stratified ESCI sample before any judging. Returns (sample rows, product text).

    examples: dicts with example_id, query_id, query, product_id, esci_label (US test split).
    products: callable taking product ids and returning {product_id: dict of text fields}.
    Queries go in seeded hash order, products within a query likewise. A product is taken while its
    class has fewer than PER_CLASS picks, its query fewer than MAX_PER_QUERY, and it has a title.
    Whole queries go to tune or test, about one in four to tune.
    """
    by_query = {}
    for row in examples:
        by_query.setdefault(row["query_id"], []).append(row)
    queries = sorted(by_query, key=lambda q: order("query", q))
    # Prefix of queries that could be needed, so only those products are fetched.
    reach, seen = [], dict.fromkeys(ESCI_GRADES, 0)
    for query in queries:
        reach.append(query)
        for row in by_query[query]:
            seen[row["esci_label"]] += 1
        if min(seen.values()) >= 3 * PER_CLASS:
            break
    text = products({row["product_id"] for q in reach for row in by_query[q]})
    picked, counts = [], dict.fromkeys(ESCI_GRADES, 0)
    for query in reach:
        taken = 0
        part = "tune" if int(order("part", query), 16) % 4 == 0 else "test"
        for row in sorted(by_query[query], key=lambda r: order("example", r["example_id"])):
            label = row["esci_label"]
            if counts[label] >= PER_CLASS or taken >= MAX_PER_QUERY:
                continue
            if not plain(text.get(row["product_id"], {}).get("title")):
                continue
            counts[label] += 1
            taken += 1
            picked.append({**row, "grade": ESCI_GRADES[label], "part": part})
        if min(counts.values()) >= PER_CLASS:
            break
    if min(counts.values()) < PER_CLASS:
        raise ValueError(f"ESCI sample short of {PER_CLASS} per class: {counts}")
    used = {row["product_id"] for row in picked}
    return picked, {key: value for key, value in text.items() if key in used}


def read_esci(examples_path):
    import pyarrow.compute as pc
    import pyarrow.parquet as pq

    columns = ["example_id", "query_id", "query", "product_id", "product_locale"]
    table = pq.read_table(examples_path, columns=[*columns, "esci_label", "split"])
    table = table.filter(
        pc.and_(pc.equal(table["product_locale"], "us"), pc.equal(table["split"], "test"))
    )
    return table.select([c for c in columns if c != "product_locale"] + ["esci_label"]).to_pylist()


def esci_products(products_path):
    def fetch(ids):
        import duckdb

        connection = duckdb.connect()
        # One remote row group holds every product: stream it instead of prefetching it whole.
        connection.execute(
            "SET enable_progress_bar=false; SET memory_limit='1GB'; SET threads=1; "
            "SET preserve_insertion_order=false; SET disable_parquet_prefetching=true"
        )
        if str(products_path).startswith("http"):
            connection.execute("INSTALL httpfs; LOAD httpfs")
        connection.execute("CREATE TABLE wanted (product_id VARCHAR)")
        connection.executemany("INSERT INTO wanted VALUES (?)", [(i,) for i in sorted(ids)])
        rows = connection.execute(
            "SELECT product_id, product_title, product_brand, product_description, "
            "product_bullet_point FROM read_parquet(?) JOIN wanted USING (product_id) "
            "WHERE product_locale = 'us'",
            [str(products_path)],
        ).fetchall()
        return {
            pid: {
                "title": plain(title),
                "brand": plain(brand),
                "description": (plain(description) or plain(bullets))[:300],
            }
            for pid, title, brand, description, bullets in rows
        }

    return fetch


def write_esci(picked, text, sample=ESCI_SAMPLE, text_path=ESCI_TEXT):
    columns = ("example_id", "query_id", "query", "product_id", "esci_label", "grade", "part")
    with Path(sample).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(picked)
    Path(text_path).parent.mkdir(parents=True, exist_ok=True)
    with Path(text_path).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("product_id", "title", "brand", "description"))
        for pid in sorted(text):
            writer.writerow((pid, text[pid]["title"], text[pid]["brand"], text[pid]["description"]))


def by_query(rows, field="query_id"):
    groups = {}
    for row in rows:
        groups.setdefault(row[field], []).append(row)
    return groups


def esci_batches(part, sample=ESCI_SAMPLE, text_path=ESCI_TEXT):
    """(query, constraints, listings, sample rows) for each ESCI query in one part."""
    with Path(sample).open(encoding="utf-8", newline="") as stream:
        rows = [row for row in csv.DictReader(stream) if row["part"] == part]
    with Path(text_path).open(encoding="utf-8", newline="") as stream:
        text = {row["product_id"]: row for row in csv.DictReader(stream)}
    for query_rows in by_query(rows).values():
        listings = [text[row["product_id"]] for row in query_rows]
        yield query_rows[0]["query"], None, listings, query_rows


def pool_batches(pool):
    """(query, constraints, listings, pool rows) for each pooled query that has text."""
    with Path(pool).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for query_rows in by_query(rows).values():
        first = query_rows[0]
        if first["query_text"].strip():
            constraints = json.loads(first["constraints"]).items()
            text = ", ".join(f"{key}={value}" for key, value in constraints)
            yield first["query_text"], text, query_rows, query_rows


def write_views(judge, batches, out):
    """The exact prompt of every batch with its cache key, for a judge answering outside the API."""
    with Path(out).open("w", encoding="utf-8") as stream:
        for query, constraints, listings, _ in batches:
            user = batch_prompt(query, constraints, listings)
            key = judge.key(judge.body(system_prompt(), user))
            stream.write(json.dumps({"key": key, "listings": len(listings), "prompt": user}) + "\n")


def check_esci(judge, part, sample=ESCI_SAMPLE, text_path=ESCI_TEXT):
    judged, versions, unjudged, calls, stopped = [], set(), 0, 0, []
    for query, _, listings, query_rows in esci_batches(part, sample, text_path):
        try:
            entry, grades = judge.grade(query, None, listings)
        except QuotaExhausted:
            stopped.append(query_rows[0]["query_id"])
            continue
        calls += 1
        versions.add(entry["model_version"])
        for number, row in enumerate(query_rows, 1):
            if number not in grades:
                unjudged += 1
                continue
            grade, unsure, reason = grades[number]
            judged.append(
                {
                    "example_id": row["example_id"],
                    "query_id": row["query_id"],
                    "esci_label": row["esci_label"],
                    "human": int(row["grade"]),
                    "judge": grade,
                    "unsure": unsure,
                    "reason": reason,
                }
            )
    return {
        "status": "MEASURED",
        "git": git_state(),
        "source": ESCI_SOURCE,
        "sample_sha256": hashlib.sha256(Path(sample).read_bytes()).hexdigest(),
        "part": part,
        "model": judge.model,
        "served_versions": sorted(v or "unknown" for v in versions),
        "rubric_sha256": hashlib.sha256(RUBRIC.read_bytes()).hexdigest(),
        "calls": calls,
        "unjudged": unjudged,
        "quota_unjudged_queries": stopped,
        "unsure": sum(row["unsure"] for row in judged),
        "agreement": agreement(
            [(row["human"], row["judge"]) for row in judged], [row["query_id"] for row in judged]
        ),
        "rows": judged,
    }


# --- pool labels ------------------------------------------------------------------------------


def label_pool(judge, pool, out):
    """Same file shape as the rule labels. Queries with no text stay unjudged, as there."""
    with Path(pool).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    results, versions, stopped = {}, set(), []
    for query, constraints, query_rows, _ in pool_batches(pool):
        try:
            entry, grades = judge.grade(query, constraints, query_rows)
        except QuotaExhausted:
            # Cached queries still count; the rest stay blank until a rerun after the reset.
            stopped.append(query_rows[0]["query_id"])
            continue
        versions.add(entry["model_version"])
        for number, row in enumerate(query_rows, 1):
            if number in grades:
                results[(row["query_id"], row["sku"])] = grades[number]
    source = source_name(versions)
    with Path(out).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=LABEL_COLUMNS)
        writer.writeheader()
        for row in rows:
            found = results.get((row["query_id"], row["sku"]))
            writer.writerow(
                {
                    "query_id": row["query_id"],
                    "sku": row["sku"],
                    "label": "" if found is None else found[0],
                    "label_source": source,
                    "label_reason": ""
                    if found is None
                    else ("unsure: " if found[1] else "") + found[2],
                }
            )
    return {
        "rows": len(rows),
        "judged": len(results),
        "label_source": source,
        "quota_unjudged_queries": stopped,
    }


def compare_labels(paths):
    """Agreement for every pair of label files, on the rows both judged."""
    labels = {str(path): read_labels(path) for path in paths}
    report = {}
    names = list(labels)
    for i, first in enumerate(names):
        for second in names[i + 1 :]:
            both = [
                (query, grade, labels[second][query][sku])
                for query, judged in labels[first].items()
                for sku, grade in judged.items()
                if sku in labels[second].get(query, {})
            ]
            report[f"{Path(first).name} vs {Path(second).name}"] = agreement(
                [(a, b) for _, a, b in both], [query for query, _, _ in both]
            )
    return report


def recorded_only(body):
    raise RuntimeError("no recorded answer for this prompt; pass the judge's answers with --cache")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    sample = commands.add_parser("esci-sample")
    sample.add_argument("--examples", required=True)
    sample.add_argument("--products", required=True, help="local path or URL of the parquet file")
    esci = commands.add_parser("esci")
    esci.add_argument("--model", required=True)
    esci.add_argument("--part", choices=("tune", "test"), required=True)
    esci.add_argument("--out", required=True)
    pool = commands.add_parser("pool")
    pool.add_argument("--model", required=True)
    pool.add_argument("--pool", required=True)
    pool.add_argument("--out", required=True)
    views = commands.add_parser("views")
    views.add_argument("--model", required=True)
    views.add_argument("--part", choices=("tune", "test"))
    views.add_argument("--pool")
    views.add_argument("--out", required=True)
    for command in (esci, pool, views):
        command.add_argument("--cache", default=str(CACHE))
    agree = commands.add_parser("agree")
    agree.add_argument("--labels", nargs="+", required=True)
    agree.add_argument("--out", required=True)
    arguments = parser.parse_args()
    if arguments.command == "esci-sample":
        picked, text = esci_sample(read_esci(arguments.examples), esci_products(arguments.products))
        write_esci(picked, text)
        print(
            json.dumps({part: sum(r["part"] == part for r in picked) for part in ("tune", "test")})
        )
        return
    if arguments.command == "agree":
        report = compare_labels(arguments.labels)
    else:
        judge = Judge(
            arguments.model,
            key=os.environ.get("GEMINI_API_KEY"),
            cache=arguments.cache,
            post=None if arguments.model.startswith(("gemini-", "gemma-")) else recorded_only,
        )
        if arguments.command == "views":
            batches = (
                pool_batches(arguments.pool) if arguments.pool else esci_batches(arguments.part)
            )
            write_views(judge, batches, arguments.out)
            print(arguments.out)
            return
        if arguments.command == "esci":
            report = check_esci(judge, arguments.part)
        else:
            report = label_pool(judge, arguments.pool, arguments.out)
            print(json.dumps(report))
            return
    Path(arguments.out).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(arguments.out)


if __name__ == "__main__":
    main()
