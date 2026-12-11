# Relevance rubric (0–3)

Harsh approved this rubric on 11 December 2026. It is the prompt of the LLM judge that labels the
relevance pool; no row is labelled by hand. The grades follow the four classes of Amazon's public
Shopping Queries dataset (ESCI): exact, substitute, complement, irrelevant. That dataset's human labels
are what the judge is checked against before its pool labels are used.

## What the judge sees and judges

Each row shows the query text, its constraints (category, price cap, colour and so on), and one
listing: title, top-level category, brand, price and the first 300 characters of the description.
The search filters already applied the constraints to every listing, so judge **how well the listing
matches what the query text asks for**. Judge only from the text shown; don't look products up.

The judge never sees which search mode found a row, its rank or its rule label.

## The grades

Ask: *"If I had typed this query, what would I think of this result?"*

| Grade | Meaning | Typical case |
|---|---|---|
| **3 Exact** | The product the query asks for, with every attribute the query names (material, colour, gender, type, use), as stated in the listing | "steel water bottle" → a steel water bottle |
| **2 Substitute** | Not exactly what was asked, but I might buy it instead | the right product with one named attribute different or not stated; a close variant of the same product |
| **1 Related** | I wouldn't buy it instead, but it is connected to what I asked for | an accessory, part or refill for the product; the right product for the wrong audience or device |
| **0 Irrelevant** | No useful connection, even if it shares a word with the query | "water bottle" → a bottle opener |

## Decision rules

1. **An attribute the query names that the listing doesn't state** counts as not confirmed:
   **2**, not 3. Something that contradicts it (polyester for "cotton") is also **2** if I'd still
   consider it, otherwise **1**.
2. **Wrong audience or fit** (women's for "men", kids' for an adult product, a cover for a different
   phone model): **1**.
3. **Combos and sets:** if the wanted product is the main item, judge it as that product. If it is
   only an add-on to something else, **1**.
4. **Brand** named in the query text is an attribute, like rule 1. Price is never judged; the filters
   handle it.
5. **Near-duplicate listings** get judged one by one; identical listings should get the same grade.
6. **Unsure between two grades:** choose the lower and mark the row unsure. Unsure rows are counted
   in the results, never dropped.

## Scope

- 871 rows across 41 queries: the refreshed pool minus the 74 rows of the four queries with no text
  (B18, S07, S16, S17). With no text, every listing that passes the filters is an equal match, so
  those rows stay unjudged, as they are under the rules.
- Development and held-out queries are labelled the same way, in one pass.
- **Validation:** before its pool labels are used, the judge labels a stratified ESCI sample. Weighted
  κ against those human labels is reported only on pairs never used to adjust the prompt.
