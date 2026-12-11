# LLM-judged relevance labels, checked against ESCI human labels

Owner: Harsh Chaudhari (B24CM1027). Measured 10–11 December 2026.

**How to quote them:** *LLM-judged labels, checked against ESCI human labels (κ = 0.60)*. No person
judged any row, so they are not human labels. The rule labels in
[relevance_labels.md](relevance_labels.md) are unchanged and keep their caveats. Jaineel's
`configs/evaluation.yaml` is unchanged too: `label_sha256` stays unset, so none of this is an official
evaluation result.

## Why an LLM judge

The specification asks for manual 0–3 labels (evaluation §3, runbook §6). On 11 December 2026 I
decided not to label the pool by hand. Instead an LLM judge labels it with the approved
[rubric](relevance_rubric.md) as its prompt, and the judge is first checked against human labels
that someone else made: Amazon's public Shopping Queries dataset (ESCI).

## The two judges

| | Primary judge | Second judge |
|---|---|---|
| Model | Claude Opus 5.5 (`claude-opus-5-5`) | Gemini 3.6 Flash (`gemini-3.6-flash`; served version recorded per response) |
| How it ran | The coding assistant I used for this work graded each prompt in its session; answers are recorded in a file | Gemini REST API on my free key, temperature 0, JSON response schema |
| Prompt | Rubric text plus one query and its listings per call, written by `judge views` | Same prompts |
| Saved answers | `contracts/data/catalog/llm_answers_claude-opus-5-5.jsonl` | `contracts/data/catalog/llm_answers_gemini-3.6-flash.jsonl`, the raw API responses |

**Why Claude is the primary judge.** I asked for the strongest Gemini model my free key allows,
pinned, at temperature 0. On that key the Pro models have no free quota, and Gemini 3.6 Flash allows
20 requests per day per project (`limit: 20` in the API's own error). A second key turned out to share
that project's quota. The work needs about 120 calls, so I had the assistant judge every prompt itself
and kept Gemini as the second judge. All 37 Gemini answers were served as `gemini-3.6-flash`, with no
alias routing.

Recording the primary judge's answers against the exact prompt text means the labels can be rebuilt
with no model: `judge pool --cache` reads the answer for each prompt's hash and fails if one is
missing. Temperature does not apply to it.

**Order of work.** The primary judge's pool labels were committed (`bb8497a`) before the ESCI sample existed. The
ESCI sample was committed (`a6c6d1d`) before any judge saw it. The judge's ESCI answers were committed
(`b597b5b`) before they were scored. The prompt was never changed after the rubric was approved.

## ESCI check

| Item | Value |
|---|---|
| Source | `github.com/amazon-science/esci-data` at `7916cdf6ab75a462e77f20ab40428a10923998d5`, Apache-2.0 |
| Files | `shopping_queries_dataset_examples.parquet` (SHA-256 `4a735b69…263a`), `shopping_queries_dataset_products.parquet` (`25124442…a265`) |
| Rows used | US locale, ESCI test split; E/S/C/I mapped to 3/2/1/0 |
| Sample | `contracts/data/catalog/esci_sample.csv`, SHA-256 `0e6afb87fc733ed6c35c1c791c1395b8dc5e92e79b5d0f19030bf07eddb7c8b3` |
| Sampling | Seed 42. Queries in hash order; 100 pairs per class, at most 10 per query, only listings with a non-empty title |
| Split | A query whose hash is 0 mod 4 goes to `tune`: 68 pairs, 12 queries. `test`: 332 pairs over 61 queries (100 E, 84 S, 65 C, 83 I) |

The prompt was not tuned, so `tune` was never used. Only `test` is reported. Each call holds one
query's sampled listings, at most 10.

**Primary judge on the 332 test pairs:**

| | Value |
|---|---|
| Quadratic-weighted κ | **0.601**, 95% interval 0.411 to 0.749 (2,000 resamples of whole queries, 61 queries) |
| Exact agreement | 53.9% |
| Mean grade, judge minus human | −0.06 (higher on 76 pairs, lower on 77) |
| Marked unsure | 40 pairs; exact agreement 20 of 40, against 159 of 292 for the rest |

Confusion matrix, human ESCI grade in rows, judge in columns:

| Human \ judge | 0 | 1 | 2 | 3 | Judge mean |
|---|---|---|---|---|---|
| 0 Irrelevant (83) | 29 | 40 | 12 | 2 | 0.84 |
| 1 Complement (65) | 2 | 45 | 18 | 0 | 1.25 |
| 2 Substitute (84) | 18 | 26 | 36 | 4 | 1.31 |
| 3 Exact (100) | 0 | 17 | 14 | 69 | 2.52 |

**Lenient or strict? Both, in different places, so the mean is close to zero.**

- **Lenient at the bottom.** 40 of 83 pairs humans called irrelevant get 1, across 17 queries. 18 of
  them are rule 2: the right kind of product for the wrong device, instrument or audience counts as
  related (cases for a different phone model, ear studs for a nose-ring query, a women's set for a
  men's query). The rest are accessories, items from the same theme, or listings that contradict a
  named attribute. ESCI's annotators called all of these irrelevant.
- **Strict at the top.** 31 of 100 exact pairs get 2 or 1. Most of the 14 graded 2 lack an attribute
  the query names (rule 1). 13 of the 17 graded 1 come from two queries where the judge read the
  listing as a different product: a daybed quilt set for "cotton daybed sheet sets" (9 pairs), food
  colouring for "slime food big pack" (4).
- **Books.** 14 of the 18 substitutes graded 0 are a different novel for a query naming a book and
  author. ESCI counts another book as a substitute; the rubric counts it as irrelevant.

As relevant or not (grade 2 or 3), the judge finds 123 of the 184 pairs humans marked relevant and
adds 32 they did not.

**Second judge on ESCI: NOT_RUN.** Its 61 calls did not fit in the daily quota, and the pool came
first. So Gemini's agreement with human labels is unknown, and its labels serve only as a
sensitivity check.

## Pool labels

| Pool | Rows | Judged | 0 / 1 / 2 / 3 | Unsure |
|---|---|---|---|---|
| Main, `llm_labels_claude-opus-5-5.csv` | 945 | 871 (74 rows of four no-text queries stay blank, as under the rules) | 319 / 130 / 63 / 359 | 5 |
| Main, second judge, `llm_labels_gemini-3.6-flash.csv` | 945 | 862: 37 of 41 queries. The daily quota stopped it before U01, U02, U03 and U05 (9 rows), which stay blank | 257 / 141 / 94 / 370 | 3 |
| Extra queries, `llm_labels_extra_claude-opus-5-5.csv` | 509 | 509 | 299 / 42 / 66 / 102 | 0 |

## Agreement between label sets on the main pool

| Pair | Rows | Queries | Weighted κ (95% interval) | Exact agreement | Second minus first |
|---|---|---|---|---|---|
| Claude vs rules | 871 | 41 | 0.981 (0.969 to 0.991) | 93.9% | −0.03: rules lower on 39 rows, higher on 14 |
| Claude vs Gemini | 862 | 37 | 0.945 (0.920 to 0.965) | 81.8% | +0.15: Gemini higher on 143 rows, lower on 14 |
| Gemini vs rules | 862 | 37 | 0.932 (0.903 to 0.956) | 77.8% | −0.18: rules lower on 172 rows, higher on 19 |

**Gemini is the more lenient judge.** It gives 1 to 71 rows Claude graded 0 and 2 to 50 rows Claude
graded 1. Every disagreement involves grade 1 or 2; no row is 0 for one judge and 3 for the other.

**Agreement on the pool is far higher than on ESCI (0.60).** The pool is mostly clear-cut: 78% of
Claude's pool grades are 0 or 3. The ESCI test pairs were stratified to between 20% and 30% per
class, so they hold many more of the middle cases where judges differ. Gemini vs rules is the
independent check here: Gemini never saw the rules.

## What this limits

- **κ = 0.60 is moderate agreement**, measured on Amazon products, not on this Flipkart catalogue.
  The interval is wide (0.41 to 0.75) because the 332 pairs come from only 61 queries.
- **The primary judge is not blind to the study.** It is the coding assistant used on this branch:
  it wrote the judge, the significance tests and the `vector_exact` fix, ran the rule labels and
  their scores before judging, and knew which modes were being compared. It never saw a row's mode,
  rank or label while judging, but its agreement with the rule labels (κ = 0.98) is not independent
  evidence that the rules are right. The rules were also drafted by an LLM assistant
  ([relevance_labels.md](relevance_labels.md)).
- **It also wrote the 20 extra queries**, so it knew what each one meant when it judged them.
- **The ESCI prompts are smaller** than the pool's: at most 10 listings per call, against 1 to 40.
- **Both models may have seen ESCI in training.** It is a public dataset.
- **The ESCI sample is clustered.** Exact pairs filled their quota from the first queries in hash
  order, so some queries give many pairs; the interval resamples whole queries for this reason.
- **No `tune` pairs are Exact**, which did not matter because nothing was tuned.

## Reproducing

```bash
# ESCI sample (needs the two parquet files; the products file is 1.1 GB)
python -m pipelines.catalog.judge esci-sample --examples examples.parquet --products products.parquet
# ESCI check from the recorded answers
python -m pipelines.catalog.judge esci --model claude-opus-5-5 --part test \
    --cache contracts/data/catalog/llm_answers_claude-opus-5-5.jsonl --out esci_claude.json
# Pool labels from the recorded answers
python -m pipelines.catalog.judge pool --model claude-opus-5-5 --pool pool_v2.csv \
    --cache contracts/data/catalog/llm_answers_claude-opus-5-5.jsonl --out labels.csv
# Second judge (calls Gemini; GEMINI_API_KEY must be set)
python -m pipelines.catalog.judge pool --model gemini-3.6-flash --pool pool_v2.csv --out gemini.csv
python -m pipelines.catalog.judge agree --labels A.csv B.csv C.csv --out agreement.json
```

`judge views` writes the exact prompts a judge must answer, for a model that is not called through
the API.
