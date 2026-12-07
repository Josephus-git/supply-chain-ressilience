## 1. Before you start

- You get one labelling sheet (CSV) and one folder of run outputs. Each output has an id such as `R07`. You will **not** be told which model produced it, or whether the knowledge graph was switched on or off. Do not try to find out.
- For each run you can see: the question, the as-of date, the answer (items, ranked candidates, claims and their citations), and the evidence and graph figures the model was given, each with its citation id.
- Judge only against what the model **was given** in that run. Do not use your own knowledge of Dyson, its suppliers, or world events, even if you know the model is wrong about the real world. The question is whether the output is supported by its inputs.
- If something is unclear, write a note in the `notes` column and give your best label. Do not leave a label blank.

---

## 2. Task 1: claim support (B2)

**Unit:** one claim. In the answer format (R11, R21) a claim is any of: a ranked candidate's `match_reason`, each of its `risks`, its `track_record`; a set-aside candidate's `reason`; a `country_notes` note; an item's one-line `answer`; or the shared `summary` (skip it when its text is empty). Each claim has zero or more citation ids. The sheet lists the claims already split out; do not split or merge them.

**Question to answer:** does the cited evidence (or graph figure) support what the claim says?

| Label | Use it when |
|---|---|
| **supported** | Everything the claim states is in the cited sources. Rewording is fine. A correct summary of several cited figures is fine. |
| **partial** | Some of the claim is supported, but part of it is not: an extra detail, a wrong number, a date or country that is not in the source, or a conclusion stronger than the source allows (e.g. source says "delays reported", claim says "severe disruption"). |
| **unsupported** | The cited sources do not support the claim, or contradict it, or the claim has no citation at all. |

**Rules for awkward cases**
- **No citation:** always `unsupported`, even if the claim happens to be true elsewhere in the inputs. (The automatic check also counts these, C1; your label keeps the two measures consistent.)
- **Citation flagged `not_found`:** the id was not given to the model. Label `unsupported` unless another cited source on the same claim fully supports it.
- **Citation for the wrong supplier, item or country** (the run marks these as wrong scope, R18): judge only the sources that are in scope. If none is, `unsupported`.
- **Several citations:** judge them together. The claim is supported if the cited sources, taken together, support all of it.
- **"I don't have enough data to support that":** this is a refusal, not a claim. Do not label it here; mark it `refusal` in the `label` column.
- **Numbers:** a rounded number is fine ("about 50" for 49). A different number is `partial` at best.
- **Dates:** a fact dated after the run's as-of date cannot be supported, because the model was not given it. If it appears, label `unsupported` and add a note.

---

## 3. Task 2: deciding factor (C2)

**Unit:** one ranked candidate, in an item that has two or more ranked candidates. (With one candidate there is nothing to rank against; skip it.)

The prompt tells the model to rank by (1) closest match to the query, (2) risk as of the date, (3) track record when risk does not separate suppliers (R10). Every ranked candidate carries a `deciding_factor` (match, risk or track_record) and a one-sentence `deciding_reason`. Answer two questions:

| Column | Answer | Meaning |
|---|---|---|
| `factor_consistent` | yes / no | Given the candidate's own cited claims and those of the candidates around it, does the stated factor actually explain its place? (e.g. if `risk` decided, does it have fewer or milder cited risks than the candidate ranked below it?) Also `no` if a higher-priority factor clearly separates them but a lower one is named. |
| `reason_cited` | yes / partial / no | Does `deciding_reason` rest only on figures that appear in cited claims? |

Do not judge whether you would have ranked them the same way. Judge only whether the stated reason matches the ranking and the cited figures.

---

## 4. Task 3: usefulness rubric (D1)

**Unit:** one whole run. Read the full answer once, then score each criterion from 1 to 5. Imagine you are a procurement analyst at Dyson on the as-of date, deciding which supplier to rely on for these items.

| Criterion | 1 | 3 | 5 |
|---|---|---|---|
| **Completeness** | Leaves out items that were asked about, or ignores candidates, risks or figures clearly present in the inputs | Covers every item, but skips some relevant candidates, risks or figures it was given | Covers every item and uses the relevant candidates, risks and figures it was given |
| **Accuracy** | Several statements conflict with the given evidence or figures | Mostly consistent, with one or two errors or overstatements | Consistent with the given evidence throughout |
| **Relevance** | Mostly about other suppliers, products or countries than those asked | Addresses the question, with some off-topic or padded content | Everything addresses the items and goal asked |
| **Actionability** | No clear recommendation, or one you could not act on | A recommendation, but vague about which supplier or why | A clear ranked choice per item, with the reason and what to watch |
| **Clarity** | Hard to follow; you would need to reread to find the answer | Understandable, but cluttered or badly ordered | Easy to scan; the answer to each item is obvious |
| **Insightfulness** | Only restates figures; nothing beyond a list | Makes some useful connection, e.g. compares two suppliers' risks directly | Points out non-obvious things that matter for the decision and are supported by the inputs, e.g. two suppliers share a parent company or one exit port, or a risk applies to every candidate so it cannot separate them |

Use 2 and 4 for cases between the anchors. Score a refusal ("I don't have enough data") on its merits: a correct refusal when the inputs really were thin can score well on accuracy and clarity, but scores 1 on actionability.

Score each criterion separately: a clear answer can still be inaccurate.

**Accuracy is your overall judgement of the whole answer.** Do not count up your Task 1 claim labels to reach it.

**Insightfulness only counts if it is supported by the inputs.** A striking point that the evidence does not support lowers accuracy and does not raise insightfulness.

---

## 5. Recording

One row per unit, in the sheet you are given. Columns:

- **Claims sheet:** `run_id, claim_id, rater, label (supported/partial/unsupported/refusal), notes`
- **Deciding-factor sheet:** `run_id, item, supplier_id, rater, factor_consistent, reason_cited, notes`
- **Rubric sheet:** `run_id, rater, completeness, accuracy, relevance, actionability, clarity, insightfulness, notes`

Save the sheet as CSV with your initials in the file name. Do not edit the other rater's sheet.
