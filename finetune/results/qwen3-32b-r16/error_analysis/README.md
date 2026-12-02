# Error analysis: fine-tuned Qwen3-32B on DockPrepBench (2 December 2026)

Why the fine-tuned model (run `qwen3-32b-r16`) links DockPrepBench numbers to the wrong cells, and
how many of its errors simple rules would catch. Nothing was retrained or re-asked: every figure
comes from the run's saved answers (`../evals/answers_tuned.jsonl`), joined to the gold items
rebuilt from the manuscript the run was tested on.

## How to reproduce

The gold items come from DockPrepBench commit `0d714f6` (30 October 2026), the manuscript version
the evaluation used; the script stops if any rebuilt item's gold path differs from the run's (all
311 items matched).

```bash
# DockPrepBench at 0d714f6, extracted to DIR
git -C DockPrepBench archive 0d714f6 paper/sections/results.tex paper/numbers.toml paper/tables | tar -x -C DIR
# from the provenum repository root
python finetune/analyse_errors.py --answers finetune/results/qwen3-32b-r16/evals/answers_tuned.jsonl \
    --manuscript DIR/paper/sections/results.tex --spec DIR/paper/numbers.toml --tables DIR/paper/tables \
    --none "pH 7.4" "2.857 times" --out finetune/results/qwen3-32b-r16/error_analysis
```

The output is deterministic (checked with three hash seeds).

## Files

| File | Contents |
|---|---|
| `items.csv` | one row per item and mode: number, number as written, gold path, answer, outcome, kind of error, candidates (all and sign-respecting), each rule's flag, the re-pick, the sentence |
| `summary.json` | the counts below |

## Definitions

- **Silent error**: a wrong cell whose value rounds to the written number, so provenum's value check
  passes it.
- **Equivalent cell**: a "wrong" cell whose stored value equals the gold cell's to full precision,
  i.e. the same quantity reported in two tables of the same run (e.g. the baseline success in both
  `summary` and `comparisons`). A rerun updates both, so the link is safe; it is not counted as an
  error.

## Findings

1. **Half of the apparent silent errors are equivalent cells.** Of 17 wrong-but-passed shortlist
   answers, 7 are equivalent cells; with the one blind case, 8 in all. Counting them as right, the
   shortlist mode links 295 of 311 numbers correctly (94.9%, was reported as 92.6%) and the blind
   mode 211 (67.8%). **10 real silent errors remain (3.2%).**
2. **The real silent errors cluster in one sentence.** Seven of the ten are the seven numbers of one
   sentence on the Astex validation ("+1.2 [-2.9, 5.2], -1.2 [-7.3, 5.0] and +1.2 [-5.3, 7.7]"),
   which the model linked to five different tables although one table (`astex_h1`) holds all of
   them. Small numbers such as 1.2 match many cells (up to 11 candidates). The others: a wrong
   engine and column (Brier score, Smina vs Gnina), a wrong table (0.054) and a near-duplicate
   (53.0, the 2 Å box rate, from `summary` instead of the follow-up table).
3. **The value check ignores the sign.** It compares magnitudes, so "+1.2" passes a cell holding
   -1.22. Five of the ten silent errors have the wrong sign.
4. **Blind-mode misses are caught, not silent** (93 wrong answers, 1 passed): mostly another table
   (33), several parts wrong (14), another engine (12) or row (12), and paths that do not exist (10).
   These cost coverage, not trust.

## Rules replayed on the shortlist answers (10 silent errors, 295 right or equivalent)

| Rule | Silent errors caught | Right links sent to a person |
|---|---|---|
| Ambiguity (more than one matching cell) | 10 | 245 |
| Ambiguity, after the sign rule | 9 | 236 |
| Names (the words telling candidates apart) | 0 | 0 |
| Same row as the sentence's other numbers | 1 | 18 |
| **Sign** (explicit + or - must agree) | **5** | **0** |
| **One table** (the sentence's main table has a candidate) | **9** | **21** |
| Sign or one table | 9 | 21 |

Switching automatically to the main table's cell, where it has exactly one candidate, fixed 7 silent
errors but broke 7 right links (21 switches): **flag, do not switch.**

## Implemented in provenum (same day)

The two rules are now part of provenum: `anchor.judge` returns `sign-differs` when a number written
with an explicit sign has a value of the other sign (`anchor.items` records a written "+"), and
`anchor.one_table_flags` flags links that leave their sentence's main table; `provenum anchor`
writes the reason as `flag`, and `provenum migrate` reports such numbers as `to-confirm` and does
not replace them. The sentence's main table is worked out from all its numbers, not from the
model's answers (a first version used only the accepted answers and caught 7, not 9).

The saved answers run through provenum's own functions (`summary.json`, "provenum's checks"):

| | Count |
|---|---|
| Silent errors sent to a person | 9 of 10 |
| Silent errors accepted | 1 (Brier score: Smina vs Gnina, both named in the sentence) |
| Right or equivalent links sent to a person | 21 of 295 |
| Right or equivalent links accepted | 274 |

So on this paper 1 silent error in 311 numbers remains (0.3%), against 10 (3.2%) before, with 21
right links (6.7%) sent to a person, against 245 for flagging every ambiguous match.

## Limits

One manuscript, written and labelled by the same author; the rules were designed after seeing
these errors, so the counts above are exploratory and need confirming on other papers (and on the
synthetic test set) before they are quoted as the tool's performance.
