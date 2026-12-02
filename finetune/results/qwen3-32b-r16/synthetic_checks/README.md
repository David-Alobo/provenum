# Link checks on the synthetic test papers (2 December 2026)

The sign and one-table checks were designed on DockPrepBench (`../error_analysis`) and committed
in `36ce436`. Here they are applied, unchanged, to the synthetic test papers, whose correct cells
come from the generator rather than from an author's labelling. Nothing was asked of a model: the
answers are the fine-tuned model's saved ones (`../evals/answers_tuned.jsonl`).

## How to reproduce

The 40 test papers (`papers/test0000` to `papers/test0039`) are part of the fine-tuning data,
kept outside the repository (35 of them have numbers and answers).

```bash
python finetune/check_synthetic.py --papers DIR/papers \
    --answers finetune/results/qwen3-32b-r16/evals/answers_tuned.jsonl \
    --out finetune/results/qwen3-32b-r16/synthetic_checks
```

Each paper is rebuilt with `make_dataset.py`'s own code and settings (seed 0, drop fraction 0.35):
the same dropped table and the same tables borrowed from other test papers. The script stops if any
rebuilt item's gold path or value-matching cells differ from those saved with the answers; all
1,274 matched.

## Files

| File | Contents |
|---|---|
| `items.csv` | one row per answer: paper, id, mode, number as written, gold, answer, outcome without the checks, what provenum does now, the one-table flag's reason, the sentence |
| `summary.json` | the counts below |

## Results

| | Blind | Shortlist |
|---|---|---|
| Right links | 533 | 551 |
| Equivalent cells (same stored value, another cell) | 4 | 5 |
| Wrong links the value check passes (silent errors) | 1 | 1 |
| Silent errors the checks send to a person | 0 | 0 |
| Right or equivalent links sent to a person | 5 of 537 (0.9%) | 5 of 556 (0.9%) |

- **The sign check never fired on a right link** (0 of 1,093), as on DockPrepBench.
- **The one silent error is a labelling slip of the generator**, the same number in both modes. In
  test0022 the sentence reports the public-housing estimate (0.73, gold `pct_public_housing`) and
  its interval and p-value (-0.11, 0.95, 0.12), whose gold paths are the `unemployment_rate` row:
  the writer model described one row and the code filled the placeholders from another. The model
  linked 0.95 to `pct_public_housing/ci_high`, which is what the sentence says; both cells round to
  0.95. So no wrong link of the model was confirmed here, and the checks had nothing to catch.
- **The 10 flagged right links come from coincidental matches**, not duplicated quantities: in
  three sentences that report rates from one table and their difference from another, the
  difference table also held a cell rounding to the rate (for example a count of 24 complexes
  "gained" against a rate of 24%), and so became the sentence's main table. The flagged cells and
  the main table's matches differ in their stored values, so skipping equivalent cells would not
  remove these flags.
- One equivalent cell (test0014, a p-value and its adjusted q-value, both 2.0 × 10⁻¹²) fails the
  value check in blind mode with the gold cell too; it is counted as rejected.

## What it means

On generator-labelled papers the fine-tuned model makes almost no silent errors (none confirmed),
so this set cannot measure how many errors the checks catch; DockPrepBench remains the only
evidence for that (9 of 10, exploratory). What it does measure is their cost on numbers the author
did not label: 10 of 1,093 right links (0.9%) sent to a person, against 21 of 295 (7.1%) on
DockPrepBench, whose sentences pack more numbers from more tables. The checks were fixed before
this run, so these counts are not tuned to the data.

## Limits

Synthetic results sections are shorter and simpler than real ones (three or four tables of the
paper's own, plus borrowed ones); the cost on real papers will be nearer DockPrepBench's until more
real manuscripts are tested.
