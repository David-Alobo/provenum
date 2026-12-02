"""Why the fine-tuned model gets DockPrepBench items wrong, and what simple rules would catch.

Reads a run's saved answers (evals/answers_<name>.jsonl) and rebuilds the DockPrepBench gold
items, with their sentences and paragraphs, from the manuscript version the run was tested on.
Nothing is retrained or re-asked: every figure comes from the saved answers.

For each wrong answer it records how the answer differs from the gold path (another engine, arm,
column, interval bound, another table, or a path that does not exist). It then replays three
rules that need no model, on the shortlist answers, and counts for each how many silent errors
(wrong but value-matching, so the value check passes them) it would send to a person and how
many right answers it would send there too:

- ambiguity: more than one cell has the number's value;
- names: the words that tell the candidate cells apart appear in the paragraph for another
  candidate but not for the chosen one;
- same row: the other numbers in the sentence were linked to one table row, the chosen cell is
  in another, and a candidate in that row exists;
- sign: the text writes the number with an explicit sign (+1.2, -7.3) and the chosen cell has the
  opposite sign (the value check compares magnitudes, so it passes such cells);
- one table: a single table holds candidates for most numbers of the sentence, and the chosen cell
  is in another table although that table has a candidate for this number too.

A wrong answer whose stored value equals the gold cell's exactly (to full precision) is counted as
an equivalent cell, not an error: the same quantity reported in two tables of the same run, which a
rerun updates together.

Usage (from the repository root):
    python finetune/analyse_errors.py --answers finetune/results/qwen3-32b-r16/evals/answers_tuned.jsonl \\
        --manuscript DIR/paper/sections/results.tex --spec DIR/paper/numbers.toml \\
        --tables DIR/paper/tables --none "pH 7.4" "2.857 times" \\
        --out finetune/results/qwen3-32b-r16/error_analysis
"""

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from provenum.anchor import judge, one_table_flags, signed, values
from provenum.macros import load_specs

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from bench_models import gold_items

ENGINES = {"vina", "smina", "gnina", "rdock", "qvina"}
BOUND = re.compile(r"(^|_)(low|high|lo|hi|ci_low|ci_high|lower|upper)$")
# words in paths that do not tell one cell from another in prose
GENERIC = {
    "top1",
    "pts",
    "delta",
    "rate",
    "arm",
    "mean",
    "n",
    "p",
    "value",
    "low",
    "high",
    "lo",
    "hi",
    "ci",
    "summary",
    "comparisons",
    "of",
    "the",
    "and",
    "vs",
    "pb",
    "valid",
    "all",
}


def words(segment: str) -> set[str]:
    """
    The distinguishing words of a path segment.

    Args:
        segment (str): One part of a table path, e.g. "ligand_rdkit_conformer".

    Returns:
        set[str]: Lower-case words longer than two letters, without generic ones.
    """
    return {w for w in re.split(r"[_\-\s]+", segment.lower()) if len(w) > 2 and w not in GENERIC}


def plain(text: str) -> str:
    """
    Text with LaTeX commands removed and lower-cased, for word lookups.

    Args:
        text (str): Sentence or paragraph from the manuscript.

    Returns:
        str: Plain lower-case text.
    """
    text = re.sub(r"\\[a-zA-Z]+\*?", " ", text)
    return re.sub(r"[{}~$]", " ", text).lower()


def mentioned(ws: set[str], text: str) -> bool:
    """
    Whether any of the words appears in the text.

    Args:
        ws (set[str]): Words to look for.
        text (str): Plain text.

    Returns:
        bool: True if at least one word appears as a word or word start.
    """
    return any(re.search(rf"\b{re.escape(w)}", text) for w in ws)


def kind(answer: str, gold: str, table: dict) -> str:
    """
    How a wrong answer differs from the gold path.

    Args:
        answer (str): The model's path.
        gold (str): The gold path.
        table (dict): `anchor.values` output (path -> (value, text)).

    Returns:
        str: One of: invalid path, interval bound, engine, row (arm or subject), column
            (metric), several parts, other table (same value), other table.
    """
    if answer not in table:
        return "invalid path"
    a, g = answer.split("/"), gold.split("/")
    if a[0] != g[0] or len(a) != len(g):
        same = abs(table[answer][0] - table[gold][0]) < 1e-12
        return "other table (same value)" if same else "other table"
    diff = [i for i in range(len(a)) if a[i] != g[i]]
    if len(diff) > 1:
        return "several parts"
    i = diff[0]
    if BOUND.search(a[i]) or BOUND.search(g[i]):
        return "interval bound"
    if i == 1 and a[i] in ENGINES and g[i] in ENGINES:
        return "engine"
    if i == 1:
        return "comparison or subject"
    if i == len(a) - 1:
        return "column (metric)"
    return "row (arm or subject)"


def distinguishing(path: str, others: list[str]) -> set[str]:
    """
    Words of the segments in which a path differs from at least one other candidate.

    Args:
        path (str): The candidate.
        others (list[str]): The other candidates.

    Returns:
        set[str]: Distinguishing words of this candidate.
    """
    p = path.split("/")
    out: set[str] = set()
    for o in others:
        q = o.split("/")
        for i, seg in enumerate(p):
            if i >= len(q) or q[i] != seg:
                out |= words(seg)
    return out


def names_flag(answer: str, traced: list[str], text: str) -> bool:
    """
    The names rule: another candidate's distinguishing words are in the text, the answer's are not.

    Args:
        answer (str): Chosen path.
        traced (list[str]): All paths whose value matches the number.
        text (str): Plain paragraph text.

    Returns:
        bool: True if the answer should go to a person.
    """
    others = [t for t in traced if t != answer]
    if not others:
        return False
    if mentioned(distinguishing(answer, others), text):
        return False
    return any(mentioned(distinguishing(o, [x for x in traced if x != o]), text) for o in others)


def written(sentence: str) -> str:
    """The number as written in the sentence (marked [[...]] by `gold_items`), or ""."""
    m = re.search(r"\[\[(.*?)\]\]", sentence)
    return m.group(1).strip() if m else ""


def sign_conflict(text: str, value: float) -> bool:
    """
    Whether a cell's sign contradicts an explicit sign in the written number.

    Args:
        text (str): The number as written, e.g. "+1.2" or "-7.3" (or "1.2": no explicit sign).
        value (float): The cell's stored value.

    Returns:
        bool: True if the text has an explicit sign and the value has the other one.
    """
    t = text.replace("−", "-").lstrip("$[(")  # an interval opens with [ or (
    if not t or t[0] not in "+-" or value == 0:
        return False
    return (t[0] == "-") != (value < 0)


def table_of(path: str) -> str:
    """The table of a path, including a subset prefix such as subset_308/."""
    parts = path.split("/")
    return "/".join(parts[:2]) if parts[0] in ("subset_308",) else parts[0]


def row(path: str) -> str:
    """The table row of a path: everything but its last segment."""
    return path.rsplit("/", 1)[0]


def main() -> None:
    """Rebuild the items, join the answers, classify errors and replay the rules."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--answers", type=Path, required=True)
    parser.add_argument("--manuscript", type=Path, required=True)
    parser.add_argument("--spec", type=Path, required=True)
    parser.add_argument("--tables", type=Path, required=True)
    parser.add_argument("--none", dest="none_markers", nargs="*", default=[])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    table = values(load_specs(args.spec), args.tables)
    items = {it["id"]: it for it in gold_items(args.manuscript, table, args.none_markers)}
    rows = [json.loads(line) for line in args.answers.open(encoding="utf-8")]
    rows = [r for r in rows if r["meta"]["paper"] == "dockprepbench"]

    # the rebuilt items must be the ones the run was tested on
    mismatched = [
        r["meta"]["id"]
        for r in rows
        if r["meta"]["id"] not in items or items[r["meta"]["id"]]["gold"] != r["meta"]["gold"]
    ]
    if mismatched:
        sys.exit(
            f"{len(mismatched)} items do not match the run's gold paths (e.g. {mismatched[:5]}): "
            "wrong manuscript version?"
        )

    per_item = []
    for r in rows:
        m, a = r["meta"], r["answer"]
        it = items[m["id"]]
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
        else:
            outcome = "silent error" if a in m["traced"] else "wrong, caught"
        per_item.append(
            {
                "id": m["id"],
                "mode": m["mode"],
                "number": m["number"],
                "gold": m["gold"],
                "answer": a,
                "outcome": outcome,
                "n_traced": len(m["traced"]),
                "kind": kind(a, m["gold"], table)
                if outcome in ("silent error", "wrong, caught")
                else "",
                "sentence": it["sentence"],
                "paragraph": it["paragraph"],
                "traced": m["traced"],
                "written": written(it["sentence"]),
            }
        )

    # same-row rule: the rows other numbers in the sentence were linked to (shortlist answers)
    # each item's sentence marks its own number as [[...]]; drop the marks so the numbers of one
    # sentence share a key
    def key(sentence: str) -> str:
        return re.sub(r"\[\[(.*?)\]\]", r"\1", sentence)

    by_sentence = defaultdict(list)
    for p in per_item:
        if p["mode"] == "shortlist" and p["answer"]:
            by_sentence[key(p["sentence"])].append(p)
    for p in per_item:
        p["flag_ambiguous"] = p["mode"] == "shortlist" and p["n_traced"] > 1
        p["flag_names"] = bool(
            p["mode"] == "shortlist"
            and p["answer"]
            and names_flag(p["answer"], p["traced"], plain(p["paragraph"]))
        )
        others = Counter(
            row(q["answer"]) for q in by_sentence.get(key(p["sentence"]), []) if q["id"] != p["id"]
        )
        flag = False
        if p["mode"] == "shortlist" and p["answer"] and others:
            main_row, count = others.most_common(1)[0]
            flag = (
                count >= 1
                and row(p["answer"]) != main_row
                and any(row(t) == main_row for t in p["traced"])
            )
        p["flag_same_row"] = flag
        p["flag_sign"] = bool(
            p["mode"] == "shortlist"
            and p["answer"] in table
            and sign_conflict(p["written"], table[p["answer"]][0])
        )
        # candidates once the sign is respected: how many cells really match
        p["n_traced_signed"] = sum(
            not sign_conflict(p["written"], table[t][0]) for t in p["traced"]
        )
        p["flag_ambiguous_signed"] = p["mode"] == "shortlist" and p["n_traced_signed"] > 1
    # one-table rule: the table holding (sign-respecting) candidates for most numbers of the sentence
    for group in by_sentence.values():
        if len(group) < 2:
            continue
        cover = Counter()
        for q in group:
            cover.update(
                {table_of(t) for t in q["traced"] if not sign_conflict(q["written"], table[t][0])}
            )
        if not cover:
            continue
        n = max(cover.values())
        leaders = sorted(t for t, c in cover.items() if c == n)
        if len(leaders) > 1:
            continue  # no single main table: the rule does not apply to this sentence
        best = leaders[0]
        for q in group:
            q["flag_one_table"] = bool(
                n >= 2
                and table_of(q["answer"]) != best
                and any(table_of(t) == best for t in q["traced"])
            )
            # re-pick: switch to the main table's cell when it has exactly one matching cell
            inside = [
                t
                for t in q["traced"]
                if table_of(t) == best and not sign_conflict(q["written"], table[t][0])
            ]
            q["repick"] = inside[0] if q["flag_one_table"] and len(inside) == 1 else ""
    for p in per_item:
        p.setdefault("flag_one_table", False)
        p.setdefault("repick", "")

    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "items.csv").open("w", newline="", encoding="utf-8") as f:
        cols = [
            "id",
            "mode",
            "number",
            "written",
            "gold",
            "answer",
            "outcome",
            "kind",
            "n_traced",
            "n_traced_signed",
            "flag_ambiguous",
            "flag_ambiguous_signed",
            "flag_names",
            "flag_same_row",
            "flag_sign",
            "flag_one_table",
            "repick",
            "sentence",
        ]
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(per_item)

    summary: dict = {"source": str(args.answers), "items": len(per_item)}
    for mode in ("blind", "shortlist"):
        ps = [p for p in per_item if p["mode"] == mode]
        summary[mode] = {
            "outcomes": dict(Counter(p["outcome"] for p in ps)),
            "errors by kind": {
                o: dict(Counter(p["kind"] for p in ps if p["outcome"] == o))
                for o in ("silent error", "wrong, caught")
            },
        }
    sl = [p for p in per_item if p["mode"] == "shortlist" and p["gold"] is not None and p["answer"]]
    silent = [p for p in sl if p["outcome"] == "silent error"]
    right = [p for p in sl if p["outcome"] in ("right", "equivalent cell")]
    rules = {
        "ambiguity": ["flag_ambiguous"],
        "ambiguity after the sign": ["flag_ambiguous_signed"],
        "names": ["flag_names"],
        "same row": ["flag_same_row"],
        "sign": ["flag_sign"],
        "one table": ["flag_one_table"],
        "sign or one table": ["flag_sign", "flag_one_table"],
    }
    summary["rules (shortlist answers)"] = {
        "silent errors": len(silent),
        "right or equivalent answers": len(right),
        **{
            name: {
                "silent errors caught": sum(any(p[k] for k in ks) for p in silent),
                "right or equivalent sent to a person": sum(any(p[k] for k in ks) for p in right),
            }
            for name, ks in rules.items()
        },
    }

    # what re-picking would do: switches that land on the gold (or an equivalent) cell, and the rest
    def good(p: dict, path: str) -> bool:
        return path == p["gold"] or abs(table[path][0] - table[p["gold"]][0]) <= 1e-12 * max(
            1.0, abs(table[path][0])
        )

    switched = [p for p in sl if p["repick"]]
    summary["one table, re-pick (shortlist answers)"] = {
        "switched": len(switched),
        "silent error made right": sum(
            p["outcome"] == "silent error" and good(p, p["repick"]) for p in switched
        ),
        "right or equivalent made wrong": sum(
            p["outcome"] != "silent error" and not good(p, p["repick"]) for p in switched
        ),
        "flagged, left for a person": sum(p["flag_one_table"] and not p["repick"] for p in sl),
    }

    # the same answers through provenum's own checks (anchor.judge with the sign, one_table_flags),
    # to confirm the implementation does what the replay above measured
    specs = load_specs(args.spec)
    prefixes = {s.file.removesuffix(".csv") for s in specs}
    # every number of the manuscript (as `anchor` sees them), not only the answered ones
    unique = {p["id"]: p for p in per_item}
    found = [
        {"id": p["id"], "number": p["number"], "sentence": p["sentence"],
         "sign": "+" if p["written"].lstrip("$[(").startswith("+") else ""}
        for p in unique.values()
    ]  # fmt: skip
    answers = [{"id": p["id"], "path": p["answer"]} for p in sl]
    flags = one_table_flags(found, answers, table, prefixes)
    by_id = {f["id"]: f for f in found}
    to_person = {
        p["id"]
        for p in sl
        if judge(signed(by_id[p["id"]]), p["answer"], table) != "traced" or p["id"] in flags
    }
    summary["provenum's checks (shortlist answers)"] = {
        "sign-differs": sum(
            judge(signed(by_id[p["id"]]), p["answer"], table) == "sign-differs" for p in sl
        ),
        "one-table flags": len(flags),
        "silent errors sent to a person": sum(
            p["outcome"] == "silent error" and p["id"] in to_person for p in sl
        ),
        "silent errors accepted": sum(
            p["outcome"] == "silent error" and p["id"] not in to_person for p in sl
        ),
        "right or equivalent sent to a person": sum(
            p["outcome"] != "silent error" and p["id"] in to_person for p in sl
        ),
        "right or equivalent accepted": sum(
            p["outcome"] != "silent error" and p["id"] not in to_person for p in sl
        ),
    }
    (args.out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
