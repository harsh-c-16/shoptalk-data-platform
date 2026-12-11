"""LLM judge plumbing without the network: prompt, parsing, cache, retries, sampling, agreement."""

import csv
import json

import httpx
import pytest

from pipelines.catalog import judge


def test_weighted_kappa_known_values():
    assert judge.weighted_kappa([(0, 0), (1, 1), (2, 2), (3, 3)]) == 1
    assert judge.weighted_kappa([(0, 0), (0, 1), (1, 1), (1, 0)]) == 0
    assert judge.weighted_kappa([(0, 0), (3, 3), (0, 3)]) == pytest.approx(0.4)
    assert judge.weighted_kappa([(2, 2), (2, 2)]) is None
    assert judge.weighted_kappa([]) is None


def test_agreement_reports_direction_and_confusion_orientation():
    report = judge.agreement(
        [(3, 2), (3, 2), (0, 0), (1, 1)], ["Q1", "Q1", "Q2", "Q2"], resamples=50
    )
    assert report["clusters"] == 2
    assert report["mean_difference"] == pytest.approx(-0.5)
    assert report["other_lower"] == 2 and report["other_higher"] == 0
    assert report["confusion_reference_rows_other_columns"][3][2] == 2
    assert report["exact_agreement"] == pytest.approx(0.5)


def test_prompt_shows_only_listing_fields_and_the_rubric_without_scope():
    row = {
        "title": "Steel bottle",
        "category": "kitchen",
        "brand": "Acme",
        "price_minor": "49900",
        "description": "",
        "label": "SECRETLABEL",
        "mode": "lexical",
        "rank": "1",
    }
    prompt = judge.batch_prompt("steel bottle", "category=kitchen", [row])
    assert "SECRETLABEL" not in prompt and "lexical" not in prompt and "rank" not in prompt.lower()
    assert "[1] Title: Steel bottle" in prompt and "Rs 499.00" in prompt
    assert "Description (first 300 characters): none" in prompt
    system = judge.system_prompt()
    assert "3 Exact" in system and "Decision rules" in system and "871" not in system


@pytest.mark.parametrize(
    "text,expected",
    [
        ('{"grades":[{"item":1,"grade":3,"unsure":false,"reason":"r"}]}', {1: (3, False, "r")}),
        ('{"grades":[{"item":1,"grade":5,"unsure":false,"reason":""}]}', {}),
        ('{"grades":[{"item":1,"grade":true,"unsure":false,"reason":""}]}', {}),
        ('{"grades":[{"item":3,"grade":1,"unsure":false,"reason":""}]}', {}),
        (
            '{"grades":[{"item":1,"grade":2,"unsure":true,"reason":"a"},'
            '{"item":1,"grade":0,"unsure":false,"reason":"b"}]}',
            {1: (2, True, "a")},
        ),
        ("not json", {}),
        ('{"other": 1}', {}),
        (
            ' {"grades":[{"item":2,"grade":0,"unsure":false,"reason":"r"}]}\n```',
            {2: (0, False, "r")},
        ),
    ],
)
def test_malformed_answers_stay_unjudged(text, expected):
    assert judge.parse_grades(text, 2) == expected


def answer(grades, version="m-v1"):
    text = json.dumps({"grades": grades})
    return {"modelVersion": version, "candidates": [{"content": {"parts": [{"text": text}]}}]}


def test_cache_means_a_rerun_makes_no_call(tmp_path):
    calls = []

    def post(body):
        calls.append(body)
        return answer([{"item": 1, "grade": 2, "unsure": False, "reason": "x"}])

    cache = tmp_path / "cache.jsonl"
    first = judge.Judge("m", cache=cache, post=post)
    entry, grades = first.grade("q", None, [{"title": "t"}])
    assert grades == {1: (2, False, "x")} and entry["model_version"] == "m-v1"
    assert calls[0]["generationConfig"]["temperature"] == 0
    first.grade("q", None, [{"title": "t"}])
    judge.Judge("m", cache=cache, post=post).grade("q", None, [{"title": "t"}])
    assert len(calls) == 1
    judge.Judge("other", cache=cache, post=post).grade("q", None, [{"title": "t"}])
    assert len(calls) == 2


def response(status, payload):
    return httpx.Response(status, json=payload, request=httpx.Request("POST", "https://x"))


def test_rate_limits_wait_for_the_stated_delay_and_daily_quota_stops(monkeypatch, tmp_path):
    waits = []
    replies = iter(
        [
            response(429, {"error": {"details": [{"retryDelay": "7s"}]}}),
            response(503, {"error": {"message": "busy"}}),
            response(200, answer([])),
        ]
    )
    monkeypatch.setattr(judge.httpx, "post", lambda *a, **k: next(replies))
    client = judge.Judge("m", key="k", cache=tmp_path / "c.jsonl", sleep=waits.append)
    assert client._post({})["modelVersion"] == "m-v1"
    assert waits == [8.0, 30]
    daily = {"error": {"details": [{"violations": [{"quotaId": "RequestsPerDayPerModel"}]}]}}
    monkeypatch.setattr(judge.httpx, "post", lambda *a, **k: response(429, daily))
    with pytest.raises(judge.QuotaExhausted):
        client._post({})
    monkeypatch.setattr(judge.httpx, "post", lambda *a, **k: response(400, {"error": {}}))
    with pytest.raises(RuntimeError, match="HTTP 400"):
        client._post({})
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        judge.Judge("m", cache=tmp_path / "c.jsonl")._post({})


def examples():
    rows = []
    for query in range(40):
        for product in range(8):
            label = "ESCI"[(query + product) % 4]
            rows.append(
                {
                    "example_id": query * 100 + product,
                    "query_id": query,
                    "query": f"query {query}",
                    "product_id": f"P{query}-{product}",
                    "esci_label": label,
                }
            )
    return rows


def products(ids):
    # Every product ending in 7 has no title and must never be picked.
    return {
        i: {"title": "" if i.endswith("7") else f"title {i}", "brand": "", "description": ""}
        for i in ids
    }


def test_esci_sample_is_stratified_capped_and_deterministic(monkeypatch):
    monkeypatch.setattr(judge, "PER_CLASS", 6)
    monkeypatch.setattr(judge, "MAX_PER_QUERY", 3)
    picked, text = judge.esci_sample(examples(), products)
    assert {
        label: sum(r["esci_label"] == label for r in picked) for label in "ESCI"
    } == dict.fromkeys("ESCI", 6)
    per_query = {}
    for row in picked:
        per_query.setdefault(row["query_id"], set()).add(row["part"])
        assert not row["product_id"].endswith("7")
        assert row["grade"] == judge.ESCI_GRADES[row["esci_label"]]
    assert all(len(parts) == 1 for parts in per_query.values())
    assert max(sum(r["query_id"] == q for r in picked) for q in per_query) <= 3
    assert set(text) == {row["product_id"] for row in picked}
    assert judge.esci_sample(examples(), products)[0] == picked
    monkeypatch.setattr(judge, "PER_CLASS", 1000)
    with pytest.raises(ValueError, match="short"):
        judge.esci_sample(examples(), products)


class FakeJudge:
    model = "fake"

    def grade(self, query, constraints, listings):
        assert query and "label" in listings[0]  # the pool row, but the prompt never shows label
        grades = {1: (3, False, "fits")} | (
            {2: (1, True, "accessory")} if len(listings) > 1 else {}
        )
        return {"model_version": "fake-v1"}, grades


def write_pool(path):
    columns = ("query_id", "query_text", "constraints", "sku", "title", "label")
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for query, text, sku in [
            ("Q1", "bottle", "A"),
            ("Q1", "bottle", "B"),
            ("Q1", "bottle", "C"),
            ("Q2", "", "D"),
        ]:
            values = (query, text, '{"category": "kitchen"}', sku, "t", "SECRETLABEL")
            writer.writerow(dict(zip(columns, values, strict=True)))
    return path


def test_pool_labels_keep_the_rule_file_shape(tmp_path):
    pool = write_pool(tmp_path / "pool.csv")
    out = tmp_path / "labels.csv"
    summary = judge.label_pool(FakeJudge(), pool, out)
    assert summary["rows"] == 4 and summary["judged"] == 2
    assert summary["label_source"].startswith("llm:fake-v1:rubric-")
    with out.open(encoding="utf-8", newline="") as stream:
        rows = {row["sku"]: row for row in csv.DictReader(stream)}
    assert [rows[s]["label"] for s in "ABCD"] == ["3", "1", "", ""]
    assert rows["B"]["label_reason"] == "unsure: accessory"
    other = tmp_path / "other.csv"
    other.write_text("query_id,sku,label\nQ1,A,2\nQ1,B,1\nQ1,C,0\n", encoding="utf-8")
    report = judge.compare_labels([out, other])
    assert report["labels.csv vs other.csv"]["pairs"] == 2
    assert report["labels.csv vs other.csv"]["mean_difference"] == pytest.approx(-0.5)


def test_daily_quota_leaves_the_remaining_queries_blank(tmp_path):
    class OutOfQuota(FakeJudge):
        def grade(self, query, constraints, listings):
            raise judge.QuotaExhausted("fake: free-tier daily quota used up")

    pool = write_pool(tmp_path / "pool.csv")
    out = tmp_path / "labels.csv"
    summary = judge.label_pool(OutOfQuota(), pool, out)
    assert summary["judged"] == 0 and summary["quota_unjudged_queries"] == ["Q1"]
    with out.open(encoding="utf-8", newline="") as stream:
        assert [row["label"] for row in csv.DictReader(stream)] == ["", "", "", ""]


def test_esci_check_reports_queries_the_daily_quota_stopped(tmp_path):
    class QuotaAfterFirst(FakeJudge):
        calls = 0

        def grade(self, query, constraints, listings):
            self.calls += 1
            if self.calls > 1:
                raise judge.QuotaExhausted("fake: free-tier daily quota used up")
            return {"model_version": "fake-v1"}, {1: (3, False, "fits")}

    sample, text = tmp_path / "sample.csv", tmp_path / "text.csv"
    sample.write_text(
        "example_id,query_id,query,product_id,esci_label,grade,part\n"
        "1,q1,bottle,P1,E,3,test\n2,q2,mug,P2,I,0,test\n",
        encoding="utf-8",
    )
    text.write_text("product_id,title\nP1,Bottle\nP2,Lamp\n", encoding="utf-8")
    report = judge.check_esci(QuotaAfterFirst(), "test", sample, text)
    assert report["calls"] == 1 and report["quota_unjudged_queries"] == ["q2"]
    assert report["agreement"]["pairs"] == 1


def test_recorded_answers_replay_through_the_prompts_views_writes(tmp_path):
    pool = write_pool(tmp_path / "pool.csv")
    cache, views, out = tmp_path / "answers.jsonl", tmp_path / "views.jsonl", tmp_path / "l.csv"
    offline = judge.Judge("claude-x", cache=cache, post=judge.recorded_only)
    judge.write_views(offline, judge.pool_batches(pool), views)
    lines = views.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1  # Q2 has no text, so it is never shown
    view = json.loads(lines[0])
    assert view["listings"] == 3 and "SECRETLABEL" not in view["prompt"]
    assert "Constraints: category=kitchen" in view["prompt"]
    with pytest.raises(RuntimeError, match="no recorded answer"):
        judge.label_pool(offline, pool, out)
    grades = [{"item": i, "reason": "r", "grade": 3 - i, "unsure": False} for i in (1, 2, 3)]
    entry = {"key": view["key"], "model": "claude-x", "model_version": "claude-x"}
    cache.write_text(json.dumps(entry | {"text": json.dumps({"grades": grades})}) + "\n")
    replay = judge.Judge("claude-x", cache=cache, post=judge.recorded_only)
    assert judge.label_pool(replay, pool, out)["judged"] == 3
    with out.open(encoding="utf-8", newline="") as stream:
        assert [row["label"] for row in csv.DictReader(stream)] == ["2", "1", "0", ""]


def test_kappa_interval_resamples_whole_queries():
    # Each query agrees perfectly. A resample may draw the same query twice, which leaves one
    # grade only and no kappa; those draws are dropped, never scored as zero.
    pairs = [(3, 3)] * 5 + [(0, 0)] * 5
    report = judge.agreement(pairs, ["A"] * 5 + ["B"] * 5, resamples=200)
    assert report["weighted_kappa"] == 1 and report["clusters"] == 2
    assert report["kappa_95_ci"] == [1, 1]
    with pytest.raises(ValueError):
        judge.agreement(pairs, ["A"], resamples=10)
