# LLM-judged relevance labels, checked against ESCI human labels

Owner: Harsh Chaudhari (B24CM1027). Measured 10–11 December 2026; final reports at `ca89ad4`.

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

## The three judges

| | Primary judge | Second judge | Third judge |
|---|---|---|---|
| Model | Claude Opus 5.5 (`claude-opus-5-5`) | Gemini 3.6 Flash (`gemini-3.6-flash`) | Gemma 4 31B (`gemma-4-31b-it`), an open-weights model |
| How it ran | The coding assistant I used for this work graded each prompt in its session; answers are recorded in a file | Gemini REST API on free keys, temperature 0, JSON response schema | Same API and settings as Gemini |
| Prompt | Rubric text plus one query and its listings per call, written by `judge views` | Same prompts | Same prompts |
| Saved answers | `contracts/data/catalog/llm_answers_claude-opus-5-5.jsonl` | `llm_answers_gemini-3.6-flash.jsonl`, raw API responses | `llm_answers_gemma-4-31b-it.jsonl`, raw API responses |

Every response was served as the model asked for, with no alias routing.

**Why Claude is the primary judge.** I asked for the strongest Gemini model my free key allows,
pinned, at temperature 0. On that key the Pro models have no free quota, and Gemini 3.6 Flash allows
20 requests per day per project (`limit: 20` in the API's own error). The work needs about 120 calls
per judge, so I had the assistant judge every prompt itself and kept Gemini as the second judge, run
on free keys from several projects. Gemma runs on the same API with its own quota, so I added it as a
third judge from a different model family. Gemma is slow, so its calls were spread over several keys
in parallel, each with its own cache. The label files and reports below all come from one replay of
the merged answers, with no calls, and no prompt has two different answers.

Recording the primary judge's answers against the exact prompt text means the labels can be rebuilt
with no model: `judge pool --cache` reads the answer for each prompt's hash and fails if one is
missing. Temperature does not apply to it.

**Order of work.** The primary judge's pool labels were committed (`bb8497a`) before the ESCI sample
existed. The ESCI sample was committed (`a6c6d1d`) before any judge saw it. The primary judge's ESCI
answers were committed (`b597b5b`) before they were scored. The prompt was never changed after the
rubric was approved. One parsing change came later (`8af8809`): Gemma sometimes ends its JSON with a
stray code fence, which the parser first rejected. Claude's and Gemini's answers parse the same
either way, and Claude's label files are byte-identical before and after.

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

**All three judges on the same 332 test pairs** (reports at `ca89ad4`):

| Judge | Weighted κ (95% interval) | Exact agreement | Judge minus human | Unsure |
|---|---|---|---|---|
| Claude Opus 5.5 | **0.601** (0.411 to 0.749) | 53.9% | −0.06 | 40 |
| Gemini 3.6 Flash | 0.631 (0.461 to 0.751) | 54.5% | −0.02 | 1 |
| Gemma 4 31B | 0.574 (0.384 to 0.718) | 58.7% | −0.01 | 6 |

The intervals overlap almost entirely, so none of the three judges is measurably better than the
others. All three share the same pattern: generous to pairs humans called irrelevant (Claude and
Gemini grade 40 of 83 as 1; Gemma grades 49 of 83 above 0, 7 of them as 3) and strict with exact
pairs (31, 32 and 28 of 100 graded below 3).

## Pool labels

| Pool | Rows | Judged | 0 / 1 / 2 / 3 | Unsure |
|---|---|---|---|---|
| Main, `llm_labels_claude-opus-5-5.csv` | 945 | 871 (74 rows of four no-text queries stay blank, as under the rules) | 319 / 130 / 63 / 359 | 5 |
| Main, `llm_labels_gemini-3.6-flash.csv` | 945 | 871 | 258 / 141 / 94 / 378 | 3 |
| Main, `llm_labels_gemma-4-31b-it.csv` | 945 | 871 | 310 / 96 / 154 / 311 | 0 |
| Extra queries, `llm_labels_extra_claude-opus-5-5.csv` | 509 | 509 | 299 / 42 / 66 / 102 | 0 |
| Extra queries, `llm_labels_extra_gemini-3.6-flash.csv` | 509 | 509 | 283 / 53 / 49 / 124 | 0 |
| Extra queries, `llm_labels_extra_gemma-4-31b-it.csv` | 509 | 509 | 267 / 58 / 61 / 123 | 0 |

## Agreement between label sets

Main pool, 871 rows over 41 queries:

| Pair | Weighted κ (95% interval) | Exact agreement | Second minus first |
|---|---|---|---|
| Claude vs rules | 0.981 (0.969 to 0.991) | 93.9% | −0.03 |
| Claude vs Gemini | 0.946 (0.922 to 0.966) | 82.0% | +0.15: Gemini higher on 143 rows, lower on 14 |
| Claude vs Gemma | 0.947 (0.920 to 0.967) | 82.7% | +0.01: higher on 79, lower on 72 |
| Gemini vs Gemma | 0.951 (0.923 to 0.973) | 84.8% | −0.15 |
| Gemini vs rules | 0.932 (0.905 to 0.957) | 78.1% | −0.18 |
| Gemma vs rules | 0.929 (0.896 to 0.955) | 78.0% | −0.04 |

Extra queries, 509 rows over 20 queries: Claude vs Gemini 0.964, Claude vs Gemma 0.953, Gemini vs
Gemma 0.973.

**Gemini is the most lenient judge.** It gives 1 to 71 rows Claude graded 0 and 2 to 50 rows Claude
graded 1. Gemma uses grade 2 most (154 rows against 63 and 94).

**Agreement on the pool is far higher than on ESCI (0.60).** The pool is mostly clear-cut: 78% of
Claude's pool grades are 0 or 3. The ESCI test pairs were stratified to between 20% and 30% per
class, so they hold many more of the middle cases where judges differ. Gemini and Gemma against the
rules are the independent checks here: neither saw the rules.

## What this limits

- **κ = 0.60 is moderate agreement**, measured on Amazon products, not on this Flipkart catalogue.
  The interval is wide (0.41 to 0.75) because the 332 pairs come from only 61 queries. The other two
  judges land in the same range, so a different model would not have done clearly better.
- **The primary judge is not blind to the study.** It is the coding assistant used on this branch:
  it wrote the judge, the significance tests and the `vector_exact` fix, ran the rule labels and
  their scores before judging, and knew which modes were being compared. It never saw a row's mode,
  rank or label while judging, but its agreement with the rule labels (κ = 0.98) is not independent
  evidence that the rules are right. The rules were also drafted by an LLM assistant
  ([relevance_labels.md](relevance_labels.md)).
- **It also wrote the 20 extra queries**, so it knew what each one meant when it judged them.
- **The ESCI prompts are smaller** than the pool's: at most 10 listings per call, against 1 to 40.
- **All three models may have seen ESCI in training.** It is a public dataset.
- **The free-tier judges ran on several keys.** The answers record the model, not the key, and every
  response reports the requested model version.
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
# Second and third judges from their recorded answers (no key needed once every answer is recorded)
python -m pipelines.catalog.judge esci --model gemini-3.6-flash --part test \
    --cache contracts/data/catalog/llm_answers_gemini-3.6-flash.jsonl --out esci_gemini.json
python -m pipelines.catalog.judge pool --model gemma-4-31b-it --pool pool_v2.csv \
    --cache contracts/data/catalog/llm_answers_gemma-4-31b-it.jsonl --out gemma.csv
python -m pipelines.catalog.judge agree --labels A.csv B.csv C.csv D.csv --out agreement.json
```

`judge views` writes the exact prompts a judge must answer, for a model that is not called through
the API.
