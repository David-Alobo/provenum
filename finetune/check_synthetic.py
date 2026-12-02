"""Test provenum's link checks (sign, one table per sentence) on the synthetic test papers.

The checks were designed on DockPrepBench (results/qwen3-32b-r16/error_analysis) and committed in
36ce436; this applies them, unchanged, to the 40 synthetic test papers, whose correct cells come
from the generator rather than from an author's labelling. Nothing is asked of a model: the
answers are the run's saved ones (evals/answers_<name>.jsonl).

Each paper is rebuilt as `make_dataset.py` built it for the evaluation: the same dropped table and
the same borrowed (distractor) tables, from the same seed. The script stops if any rebuilt item's
gold path or value-matching cells differ from those saved with the answers.

For every answer it records the outcome without the checks (right, equivalent cell, silent error:
wrong but passing the old value check, caught: wrong and failing it, no answer, false anchor) and
whether provenum would now accept it or send it to a person (`sign-differs`, or a one-table flag).

Usage (from the repository root):
    python finetune/check_synthetic.py --papers DIR/papers \\
        --answers finetune/results/qwen3-32b-r16/evals/answers_tuned.jsonl \\
        --out finetune/results/qwen3-32b-r16/synthetic_checks
"""

import argparse
import csv
import json
import random
import sys
import tempfile
from collections import Counter
from pathlib import Path

from provenum.anchor import judge, one_table_flags, values
from provenum.macros import load_specs

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_dataset import _with_distractors  # the evaluation's own code


def sign_of(item: dict) -> str:
    """'+' if the number is written with an explicit plus sign, as `anchor.items` records it."""
    return "+" if item.get("written", "").lstrip("$[(").startswith("+") else ""


def rebuild(paper: Path, pool: list[Path], seed: int, drop_frac: float, tmp: Path) -> tuple:
    """
    One test paper's items, value table and table names, as `make_dataset.from_papers` built them.

    Args:
        paper (Path): The paper's directory.
        pool (list[Path]): The other test papers (distractor tables come from them).
        seed (int): make_dataset's --seed.
        drop_frac (float): make_dataset's --drop-frac.
        tmp (Path): Empty directory for the tables.

    Returns:
        tuple: (items, table, prefixes).
    """
    items = json.loads((paper / "items.json").read_text(encoding="utf-8"))
    specs = load_specs(paper / "spec.toml")
    rng = random.Random(f"{seed}/{paper.name}")
    if len(specs) > 1 and rng.random() < drop_frac:
        gone = rng.choice(specs[1:])
        specs = [s for s in specs if s is not gone]
        prefix = gone.file.removesuffix(".csv") + "/"
        for it in items:
            if it["gold"] and it["gold"].startswith(prefix):
                it["gold"], it["hidden"] = None, True
    specs, _ = _with_distractors(specs, paper, pool, tmp, rng)
    for it in items:
        it["sign"] = sign_of(it)
    return items, values(specs, tmp), {s.file.removesuffix(".csv") for s in specs}


def main() -> None:
    """Rebuild every test paper, check it matches the run, apply the checks, write the results."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--papers", type=Path, required=True)
    parser.add_argument("--answers", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--drop-frac", type=float, default=0.35)
    args = parser.parse_args()

    rows = [json.loads(line) for line in args.answers.open(encoding="utf-8")]
    by_paper: dict[str, list[dict]] = {}
    for r in rows:
        if r["meta"]["paper"].startswith("test"):
            by_paper.setdefault(r["meta"]["paper"], []).append(r)
    dirs = sorted(d for d in args.papers.iterdir() if (d / "meta.json").exists())
    dirs = [d for d in dirs if d.name.startswith("test")]

    per_item, mismatched = [], []
    for d in dirs:
        if d.name not in by_paper:
            continue
        pool = [o for o in dirs if o != d]
        with tempfile.TemporaryDirectory() as tmp:
            items, table, prefixes = rebuild(d, pool, args.seed, args.drop_frac, Path(tmp))
        by_id = {it["id"]: it for it in items}
        for mode in ("blind", "shortlist"):
            answers = [r for r in by_paper[d.name] if r["meta"]["mode"] == mode]
            for r in answers:  # the rebuilt paper must be the one the run was tested on
                it, m = by_id.get(r["meta"]["id"]), r["meta"]
                old = (
                    sorted(p for p in table if judge(it["number"], p, table) != "mismatch")
                    if it
                    else None
                )
                if it is None or it["gold"] != m["gold"] or old != sorted(m["traced"]):
                    mismatched.append((d.name, m["id"], mode))
            flags = one_table_flags(items, [{"id": r["meta"]["id"], "path": r["answer"]} for r in answers],
                                    table, prefixes)  # fmt: skip
            for r in answers:
                m, a, it = r["meta"], r["answer"], by_id[r["meta"]["id"]]
                if m["gold"] is None:
                    outcome = "false anchor" if a else "right (no cell)"
                elif a is None:
                    outcome = "no answer"
                elif a == m["gold"]:
                    outcome = "right"
                elif a in table and abs(table[a][0] - table[m["gold"]][0]) <= 1e-12 * max(
                    1.0, abs(table[a][0])
                ):
                    outcome = "equivalent cell"
                elif a in m["traced"]:
                    outcome = "silent error"
                else:
                    outcome = "wrong, caught"
                status = (
                    judge(("+" if it["sign"] else "") + it["number"], a, table)
                    if a
                    else "unanchored"
                )
                if status == "traced" and m["id"] in flags:
                    now = "to a person (one table)"
                elif status == "sign-differs":
                    now = "to a person (sign)"
                elif status == "traced":
                    now = "accepted"
                else:
                    now = "rejected (value check)"
                per_item.append({"paper": d.name, "id": m["id"], "mode": mode, "number": it["number"],
                                 "written": it.get("written", ""), "gold": m["gold"], "answer": a,
                                 "outcome": outcome, "now": now, "flag": flags.get(m["id"], ""),
                                 "sentence": it["sentence"]})  # fmt: skip
    if mismatched:
        sys.exit(
            f"{len(mismatched)} answers do not match the rebuilt papers, e.g. {mismatched[:5]}"
        )

    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "items.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(per_item[0]))
        w.writeheader()
        w.writerows(per_item)
    summary: dict = {"source": str(args.answers), "papers": len(by_paper), "answers": len(per_item)}
    for mode in ("blind", "shortlist"):
        ps = [p for p in per_item if p["mode"] == mode]
        table_counts = Counter((p["outcome"], p["now"]) for p in ps)
        summary[mode] = {
            "outcomes": dict(Counter(p["outcome"] for p in ps)),
            "outcome -> now": {f"{o} -> {n}": c for (o, n), c in sorted(table_counts.items())},
            "silent errors accepted before": sum(p["outcome"] == "silent error" for p in ps),
            "silent errors accepted now": sum(p["outcome"] == "silent error" and p["now"] == "accepted" for p in ps),
            "right or equivalent": sum(p["outcome"] in ("right", "equivalent cell") for p in ps),
            "right or equivalent sent to a person": sum(
                p["outcome"] in ("right", "equivalent cell") and p["now"].startswith("to a person") for p in ps
            ),
        }  # fmt: skip
    (args.out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
