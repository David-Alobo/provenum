# provenum

Every number in your manuscript should know where it came from.

When an analysis is rerun, or a paragraph is rewritten by hand or by an AI assistant, numbers in
the prose drift away from the analysis output. provenum ties them back together. It works from
the result tables your analysis writes (CSV), not from the typeset paper, so it catches a wrong
table as well as a wrong sentence.

> **Status: early prototype.** The interfaces may change. It has been tested on one manuscript so
> far (see [Evaluation](#evaluation)).

## How it works

```mermaid
flowchart LR
    A["Analysis scripts"] --> T[("Result tables<br/>CSV")]
    T --> V["provenum values"]
    S["numbers.toml<br/>which tables, how to format"] --> V
    V --> N["numbers.tex<br/>one value per cell"]
    M["Manuscript<br/>writes \val{table/key/column}"] --> L["LaTeX"]
    N --> L
    L --> P["PDF"]
    M --> C{"provenum lint"}
    C -- "hand-typed number" --> F["flag in CI"]

    subgraph migrate ["Migrating an existing paper"]
        direction LR
        X["Hand-typed number<br/>+ its sentence"] --> AI["Language model<br/>proposes a table path"]
        AI --> CHK{"Code checks the value<br/>at that path"}
        CHK -- "rounds to the text" --> R["replace with \val{...}"]
        CHK -- "does not" --> W["flag mismatch"]
    end
    T --> CHK
    R --> M
```

The analysis writes tables; provenum turns every table cell into a value the manuscript can
reference, so rerunning the analysis updates the text. For a paper that already has numbers typed
by hand, a language model proposes which value each number reports, and the code accepts the
proposal only if the value at that address matches what is written.

## What it does

| Command | What it is for |
|---|---|
| `provenum values` | Generate LaTeX values from your tables, so the text writes `\val{comparisons/vina/top1/box_padding_2/delta_pts}` instead of a hard-coded `+6.8`. Rerun the analysis and the text follows. |
| `provenum lint` | List numbers still typed by hand. With `--strict`, fail CI if any remain. |
| `provenum migrate` | Replace hand-typed numbers with `\val{}`, but only where the value from the data reproduces exactly what is written. |
| `provenum audit` | Check numbers against the tables by their surrounding words, without changing the manuscript. |
| `provenum diff` | After a rerun, list the sentences whose numbers changed and flag the changes that can break a claim. |
| `provenum init` | Write a starting spec from a folder of tables, with each guess explained. |
| `provenum check` | Check that the words around each number still match it: guards you write, such as `\val[>0]{...}`, and common phrasings such as "rose from X to Y" or "significant". |
| `provenum serve` | A web app for the whole workflow: upload an Overleaf project and its tables, review, download the linked project. |

An undefined `\val{}` path prints a bold **??** in the PDF and a LaTeX warning, so a broken
reference cannot slip through.

### After a rerun

The numbers update themselves; the words around them do not. `provenum diff` compares the
regenerated values with the committed ones and shows each affected sentence once, with every
changed number as `[old -> new]`. It flags a difference that changes sign, a p-value that crosses
the significance level (`--alpha`, default 0.05), an interval that starts or stops including
zero, and a cited value that no longer exists.

```text
$ provenum values numbers.toml --tables paper/tables --out paper/tables/numbers.tex
$ provenum diff paper/tables/numbers.tex --manuscript paper/sections/*.tex
provenum diff: 7 cited value(s) changed in 3 sentence(s); 3 need a look

results.tex:2  NEEDS A LOOK
    Vina's top-1 success rose from 46.3% to [53.0 -> 47.9]% with the 2 Å box ([+6.8 -> +1.6]
    points [[3.5 -> -1.2], [10.0 -> 4.4]]; Holm p = [4.1e-04 -> 0.31]).
    ! cmp/vina/box2/delta_low: 3.5 -> -1.2: sign changed; interval now includes 0
    ! cmp/vina/box2/p_holm: 4.1e-04 -> 0.31: now not below 0.05
```

The old values come from git (`--rev`, default `HEAD`) or a file (`--old`). `--format markdown`
writes a report for a pull-request comment, and `--strict` exits with an error when a cited claim
needs a look.

### Claims, not just numbers

`provenum check` reads the manuscript with the current values. A claim that matters can carry a
guard, which LaTeX ignores and `check` enforces:

```latex
The 2~\AA{} box raised success by \val[>0]{comparisons/vina/top1/box_padding_2/delta_pts} points
(Holm $p = \val[<0.05]{comparisons/vina/top1/box_padding_2/p_holm}$).
```

A guard is one or more comparisons (`>`, `>=`, `<`, `<=`, `=`, `!=`) against a number or another
path, e.g. `\val[>summary/vina/baseline/top1]{...}`. A failed guard is an error.

Without guards, `check` also warns about common phrasings that contradict the values: "rose from X
to Y" with X above Y (or "fell" with X below Y), a direction word followed by a change of the
opposite sign, and "significant" or "not significant" contradicted by the p-value cited after it.
These are heuristics. On the DockPrepBench manuscript they raise no warnings on its real values;
with every sign flipped they flag 5 sentences, and with every p-value moved across 0.05 another 5.

### Getting started on your own tables

`provenum init` writes a starting spec from a folder of CSV tables, with every guess explained in a
comment: text columns name the row (labels they determine and True/False columns are left out), p
and `p_*` columns are p-values, values between 0 and 1 are proportions shown as percentages,
differences show their sign, and AUROC-like scores stay decimals.

```bash
provenum init paper/tables --out numbers.toml
```

On the 28 tables behind the DockPrepBench results, the guessed keys matched the hand-written spec
for 26 tables and the guessed formats for 223 of 237 columns (94%); 11 of the 14 differences were
only whether a difference shows its "+" sign.

### Numbers computed in code

A number computed in a script or notebook, such as a ratio, often never reaches a results table,
so nothing can trace it. Record it where it is computed:

```python
import provenum

provenum.record("vina_vs_gnina/ratio", gnina_rate / vina_rate, fmt="f1")
```

This writes `recorded.csv` (or `$PROVENUM_RECORD`) with the name, value, format and the file that
recorded it; recording a name again replaces it, so rerunning a cell adds no duplicates. The text
writes `\val{recorded/vina_vs_gnina/ratio}`, and `provenum init` adds the table to the spec.

### In the browser, from an Overleaf project

```bash
provenum serve          # then open http://127.0.0.1:8765
```

![The web app on a real manuscript: upload, spec, a local model links the numbers, review, download](docs/demo/provenum_demo.gif)

*The app on the Results section of the DockPrepBench manuscript (307 hand-typed decimals, 28
tables), with Qwen3-32B in Ollama. Every frame is a screenshot of the running app;
[`docs/demo`](docs/demo) has the frames and the script that records them.*

1. Upload the paper: in Overleaf, *Menu → Download → Source*, or any zipped LaTeX project.
2. Upload the result tables (a zip of CSVs), or pick a folder of the project that holds them.
3. Check the spec provenum guessed (which columns name a row, how each column is printed).
4. Run. Every hand-typed number is matched against the table values; a local model through
   [Ollama](https://ollama.com) then picks the cell each sentence means. With no model, you pick.
5. Review three lists: *to confirm* (several cells hold the same value, which the value check
   cannot tell apart), *linked* and *left as typed*, each with the reason.
6. Download `project.zip` (upload it to Overleaf as a new project), a report of what was linked
   and why the rest was not, and `numbers.toml` to keep with the analysis.

Nothing is changed until you apply, and a number is replaced only by a cell whose value, printed
as the spec says, gives exactly what was written, so the PDF reads the same. The manuscript stays
on the machine running `provenum serve`; the only other connection is to the Ollama server you
choose. Session files are deleted after 6 idle hours (`--ttl`) or with *Delete my files now*. See
[SECURITY.md](SECURITY.md) for what is stored, what leaves the machine, and the app's protections.
The app uses only the Python standard library; its front-end tests run with Vitest
(`npm install && npm test`).

## Quick start

```bash
pip install git+https://github.com/David-Alobo/provenum

# 1. Describe which tables to expose and how to format them (see examples/demo/ for a minimal paper)
# 2. Generate the values and load them in the preamble with \input{tables/numbers}
provenum values numbers.toml --tables paper/tables --out paper/tables/numbers.tex
# 3. Write numbers as \val{<table>/<key>/.../<column>} and keep the build honest
provenum lint paper/sections/*.tex --strict
```

A spec names each table, the columns that identify a row, and a format per column:

```toml
[[table]]
file = "comparisons.csv"
keys = ["engine", "metric", "arm"]
default = "pct1"                      # proportions shown as percentages, one decimal
formats = { delta_pts = "+f1", p_holm = "p", gained = "int" }
```

Formats: `pct0` to `pct2`, `f0` to `f4`, `sig2`, `sig3`, `int`, `p` (two significant figures,
scientific below 0.001), and a `+` prefix to always show the sign.

## In GitHub Actions

Add one step to the workflow that builds your paper. It fails when the result tables have
changed but `numbers.tex` was not regenerated, and, if you ask, when the text still has
hand-typed numbers. Overleaf projects synced to GitHub get the same check on every sync.

```yaml
- uses: actions/checkout@v4
- uses: David-Alobo/provenum@v0
  with:
    spec: paper/numbers.toml
    tables: paper/tables
    values: paper/tables/numbers.tex
    manuscript: paper/sections/*.tex     # optional: lint hand-typed numbers
    fail-on-hardcoded: "false"           # set to "true" once the paper is fully migrated
```

## How the AI step is kept honest

Migrating an existing paper needs to know which table value each number reports. A language
model is good at that reading, but it should not be trusted to say a number is right. In
provenum the model only **proposes** an address (`summary/vina/box_padding_2/top1`); the code
looks up the value and **verifies** that it rounds to the written number. A wrong guess costs
coverage, never correctness.

The value check cannot tell apart two cells with the same value (another engine, arm or table
holding the same 1.2), so two more checks guard against a wrong cell passing:

- **Sign.** A number written with an explicit sign (`+1.2`, `-7.3`) must have the sign of the
  value; otherwise the status is `sign-differs`. An unsigned number ("fell by 4.6") is still
  matched on its size.
- **One table per sentence.** Numbers reported in one sentence nearly always come from one table.
  A link that leaves the sentence's main table, when that table also has a matching cell, is
  written with a `flag`, and `migrate` reports it as `to-confirm` instead of replacing it.

On the saved answers of the fine-tuned model, these sent 9 of 10 wrong-but-value-matching links to
a person, together with 21 of 295 right ones
([error analysis](finetune/results/qwen3-32b-r16/error_analysis/README.md); one manuscript, rules
designed after seeing its errors, so a first indication). Applied unchanged to the 35 synthetic
test papers, whose correct cells come from the generator, they sent 10 of 1,093 right links (0.9%)
to a person; the model made no confirmed wrong link there for them to catch
([synthetic checks](finetune/results/qwen3-32b-r16/synthetic_checks/README.md)).

## Evaluation

All on the Results section of the DockPrepBench manuscript. Every number below comes from a file
in [`examples/results/`](examples/results) or [`finetune/results/`](finetune/results), with the
script that scores it; the [paper](paper/) and its supplementary information give the details.

**Catching errors.** Each of the 307 decimal numbers in the section's prose was changed by three
units in its last digit (46.3 became 46.6):

| Approach | Corruptions caught | Where it anchored a cell | Correct numbers flagged |
|---|---|---|---|
| Match by value alone | 10 (3.3%) | – | 4 |
| Match by surrounding words | 57 (18.6%) | 8 of 11 | 26 |
| Model proposes, code verifies (Claude Sonnet) | 134 (43.6%) | 134 of 134 | 0 |

The tables hold so many values that a corrupted number almost always matches some unrelated cell,
so matching by value alone catches almost nothing. With a model, every number it anchored was
checked correctly and no correct number was flagged; for the other 173 it gave no address.
([`2026-10-30-corruption`](examples/results/2026-10-30-corruption) also scores all 562 decimals,
including those inside LaTeX tables.)

**Local models.** On a gold standard of 311 numbers whose correct cell is known, eight models in
Ollama (Qwen2.5, Qwen3 and Llama, 7 to 70 billion parameters) found the right cell for 6% to 49%
when choosing from the whole table catalogue, and for 69% to 88% when choosing only among cells
whose value already matches (`anchor --shortlist`). Qwen3-32B was best in both
([`2026-10-30-benchmark`](examples/results/2026-10-30-benchmark)).

**Fine-tuned model.** Qwen3-32B fine-tuned with QLoRA on synthetic papers from 48 fields, then
compared with the base model on the same 311 numbers (DockPrepBench was never used in training):

| Mode | Base | Fine-tuned | Gained / lost |
|---|---|---|---|
| Whole catalogue | 152 right (48.9%) | 210 right (67.5%) | +74 / −16 |
| Matching cells only | 271 right (87.1%) | 288 right (92.6%) | +25 / −8 |

On 40 papers from eight held-out fields it went from 64.6% to 95.3% and from 91.6% to 98.6%
([`finetune/results/qwen3-32b-r16`](finetune/results/qwen3-32b-r16), with every answer and the
loss curve).

**Wrong cells with the right value.** When the model chooses among matching cells, a wrong choice
holds the same value, so the check cannot catch it: it renders correctly and would follow the
wrong cell after a rerun. That is why the web app asks the author to confirm every number with
more than one matching cell. In a trial on the original section with Qwen3-32B
([`2026-10-31-webapp`](examples/results/2026-10-31-webapp)), it linked 249 of 307 numbers with the
compiled text unchanged; 9 links (3.6%) pointed to a wrong cell, and all 9 were among those the
author was asked to confirm (each disagreement, checked by the author, is listed in the trial folder).
Accepting single matches without a model was worse: 9 of 78 were
coincidences.

**Migrating the manuscript.** Two passes replaced 124 and then 188 numbers with `\val{}`; 312 of
the 369 decimal numbers in the section now come from data, and the compiled PDF text was identical
before and after. The audit also found 28 numbers that no generated table produces.

## Related tools

- [statcheck](https://statcheck.io/) recomputes p-values from reported test statistics (APA format).
- [sciwrite-lint](https://arxiv.org/abs/2604.08501) checks citations and, with a language model,
  whether numbers in the text agree with the paper's own tables.
- Prose linters such as [Vale](https://github.com/jdkato/vale) check wording, not numbers.

provenum differs in checking against the analysis output rather than the typeset paper, in
preventing drift by generating the numbers, and in never letting a model certify a value.

## Roadmap

**Done**

- [x] Values from result tables (`values`), hand-typed number check (`lint`), safe replacement
  (`migrate`) and context audit (`audit`)
- [x] Model proposes, code verifies: anchoring with a language model whose answers are checked
  against the table value
- [x] Local models through Ollama, so a manuscript never has to leave your machine
- [x] Benchmark of eight local models (Qwen2.5, Qwen3, Llama) against a gold standard of 311
  numbers
- [x] First real migration: 312 of 369 decimal numbers in the DockPrepBench results now come from
  data, with identical PDF text
- [x] `diff` and `check`: what a rerun changed in the text, and guards on the claims a number
  supports
- [x] `init`: a starting spec guessed from your tables
- [x] Web app (`provenum serve`) for Overleaf projects, with a review step before anything changes
- [x] GitHub Action that fails a build when the values file is out of date with the tables
- [x] Fine-tuned anchoring model: Qwen3-32B trained on synthetic papers from 48 fields; right
  cell for 67.5% of the gold numbers against 48.9% for the base model
- [x] Demo GIF of the web app

**In progress**

- [ ] Release on PyPI (`pip install provenum`)
- [ ] Methods paper (arXiv preprint)
- [ ] Fine-tuned adapter in Ollama, so `provenum anchor` and the web app can use it

**Next**

- [ ] Publish the fine-tuned adapter and its training data on Hugging Face, and make it the
  default model
- [ ] Two-model agreement for migrations: accept a cell only when two models choose it
- [ ] Validation on manuscripts by other authors, in other fields
- [ ] A smaller fine-tuned model that runs on a laptop GPU
- [ ] OpenAI-compatible backend, for hosted models and local servers other than Ollama

**Later**

- [ ] VS Code extension
- [ ] Connect directly to an Overleaf project through its Git integration

Suggestions and issues are welcome on the
[issue tracker](https://github.com/David-Alobo/provenum/issues).

## Development

```bash
uv run pytest
uv run ruff check src tests
```

## Licence

MIT. See [LICENSE](LICENSE).
