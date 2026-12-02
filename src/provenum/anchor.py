"""AI-assisted anchoring: a language model says which table value each stated number reports.

The model only chooses a `\\val{}` path (or none); provenum then checks the value itself, so the
model can propose but never certify. The same paths drive prevention mode, so a confirmed
anchor doubles as an automatic conversion of a hard-coded number into `\\val{...}`.
"""

import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from provenum.latex import SCI, _clean
from provenum.macros import TableSpec, cells, fmt


def catalogue(specs: list[TableSpec], root: str | Path) -> str:
    """
    Describe the addressable values for the model: path pattern, key values and columns.

    Args:
        specs (list[TableSpec]): Tables in prevention mode.
        root (str | Path): Directory the spec paths are relative to.

    Returns:
        str: A compact plain-text catalogue.
    """
    parts = []
    for spec in specs:
        with open(Path(root) / spec.file, newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        prefix = spec.file.removesuffix(".csv")
        values = {k: sorted({r[k] for r in rows}) for k in spec.keys}
        if spec.value_column:  # one value per row: the path ends at the keys
            parts.append(
                f"{prefix}/" + "/".join(f"<{k}>" for k in spec.keys) + "\n"
                + "".join(f"  {k}: {', '.join(v)}\n" for k, v in values.items())
            )  # fmt: skip
            continue
        columns = [c for c in rows[0] if c not in spec.keys] if rows else []
        parts.append(
            f"{prefix}/"
            + "/".join(f"<{k}>" for k in spec.keys)
            + "/<column>\n"
            + "".join(f"  {k}: {', '.join(v)}\n" for k, v in values.items())
            + f"  columns: {', '.join(columns)}\n"
        )
    return "\n".join(parts)


def values(specs: list[TableSpec], root: str | Path) -> dict[str, tuple[float, str]]:
    """
    Every addressable value: path -> (raw value, formatted text).

    Args:
        specs (list[TableSpec]): Tables in prevention mode.
        root (str | Path): Directory the spec paths are relative to.

    Returns:
        dict[str, tuple[float, str]]: Values by `\\val{}` path.
    """
    out = {}
    for spec in specs:
        for path, v, how in cells(spec, root):
            out[path] = (v, fmt(v, how, spec.value_column or path.rpartition("/")[2]))
    return out


def items(path: str | Path) -> list[dict]:
    """
    Decimal numbers in prose, each with its sentence and paragraph, for the model to anchor.

    Args:
        path (str | Path): Manuscript file.

    Returns:
        list[dict]: {id, line, number, sentence, paragraph} per hard-coded decimal.
    """
    raws = Path(path).read_text(encoding="utf-8").splitlines()
    out, para, in_tab = [], [], False
    paragraphs = []
    for i, raw in enumerate(raws + [""]):
        if "\\begin{tabular" in raw:
            in_tab = True
        if raw.strip() and not in_tab:
            para.append(i)
        elif para:
            paragraphs.append(para)
            para = []
        if "\\end{tabular" in raw:
            in_tab = False
    for para in paragraphs:
        text = " ".join(_clean(raws[i]) for i in para)
        starts, pos = [], 0
        for i in para:
            starts.append((pos, i))
            pos += len(_clean(raws[i])) + 1
        # Scientific notation first (4.1 \times 10^{-4} is one number), then plain decimals.
        found = [(m.start(), m.end(), f"{m.group(1)}e{m.group(2).replace('−', '-')}", m.group(0))
                 for m in SCI.finditer(text)]  # fmt: skip
        found += [(m.start(), m.end(), m.group(), m.group())
                  for m in re.finditer(r"(?<![\w.\\])[-−]?\d+\.\d+(?![\w])", text)
                  if not any(a <= m.start() < b for a, b, _, _ in found)]  # fmt: skip
        for start, end, number, written in sorted(found):
            s0 = text.rfind(". ", 0, start)
            s0 = s0 + 2 if s0 >= 0 else 0  # the paragraph's first sentence starts at 0
            s1 = text.find(". ", end)
            sentence = text[s0 : s1 + 1 if s1 > 0 else len(text)]
            line = max(i for p, i in starts if p <= start) + 1
            marked = sentence.replace(written, f"[[{written}]]", 1)
            out.append({"id": len(out), "line": line, "number": number, "written": written,
                        "sign": _plus_before(text, start),
                        "sentence": " ".join(marked.split()),
                        "paragraph": " ".join(text.split())[:1200]})  # fmt: skip
    return out


def _plus_before(text: str, start: int) -> str:
    """
    "+" if the number at `start` is written with an explicit plus sign (e.g. $+1.2$), else "".

    A minus sign is part of the number itself; a plus sign is not, so it is recorded here.

    Args:
        text (str): Cleaned paragraph text.
        start (int): Where the number starts.

    Returns:
        str: "+" or "".
    """
    j = start - 1
    while j >= 0 and text[j] in " $":
        j -= 1
    return "+" if j >= 0 and text[j] == "+" else ""


def signed(item: dict) -> str:
    """
    The number of an item as written, with its explicit sign if it has one ("+1.2", "-7.3", "53.0").

    Args:
        item (dict): From `items`.

    Returns:
        str: The number to pass to `judge`.
    """
    return ("+" if item.get("sign") == "+" else "") + item["number"]


def judge(stated: str, path: str | None, table: dict[str, tuple[float, str]]) -> str:
    """
    Check a stated number against the value at the model's chosen path.

    The value may be stored as a fraction of the percentage written (0.53 for 53.0). Sizes are
    compared without the sign, so an unsigned "fell by 4.6" matches a stored -4.6; but a number
    written with an explicit sign (+1.2, -7.3, see `signed`) must have the same sign as the value.

    Args:
        stated (str): The number as written, with its explicit sign if it has one.
        path (str | None): The model's `\\val{}` path, or None.
        table (dict): Output of `values`.

    Returns:
        str: "unanchored", "bad-path", "traced", "sign-differs" or "mismatch".
    """
    if not path:
        return "unanchored"
    if path not in table:
        return "bad-path"
    value, _ = table[path]
    text = stated.replace("−", "-")
    s = float(text)
    mantissa, _, exponent = text.partition("e")
    decimals = len(mantissa.split(".")[1]) if "." in mantissa else 0
    half = 0.5 * 10.0 ** (int(exponent or 0) - decimals) * (1 + 1e-9) + 1e-15
    if not any(abs(abs(candidate) - abs(s)) <= half for candidate in (value, 100 * value)):
        return "mismatch"
    if text[:1] in "+-" and s != 0 and value != 0 and (s < 0) != (value < 0):
        return "sign-differs"
    return "traced"


def table_of(path: str, prefixes: set[str]) -> str:
    """
    The table a `\\val{}` path belongs to: the longest table prefix it starts with.

    Args:
        path (str): A value path, e.g. "subset_308/summary/vina/baseline/top1".
        prefixes (set[str]): Table names (spec files without .csv), e.g. {"subset_308/summary"}.

    Returns:
        str: The table, or the path's first part if no prefix matches.
    """
    matches = [p for p in prefixes if path.startswith(p + "/")]
    return max(matches, key=len) if matches else path.split("/")[0]


def one_table_flags(
    found: list[dict],
    answers: list[dict],
    table: dict[str, tuple[float, str]],
    prefixes: set[str],
    candidates: dict[int, list[str]] | None = None,
) -> dict[int, str]:
    """
    Flag links that leave the table the rest of their sentence comes from.

    Numbers reported together in one sentence nearly always come from one table. A sentence's
    main table is the one holding cells that match the most of its numbers (at least two, and
    only when one table leads; ties flag nothing). It is worked out from all the sentence's
    numbers, not from the model's answers, so a wrong answer cannot move it. A value-checked link
    to another table is flagged for a person to confirm when the main table also has a cell
    matching that number. Flags only: switching to the main table's cell automatically broke as
    many right links as it fixed (finetune/results/qwen3-32b-r16/error_analysis).

    Args:
        found (list[dict]): From `items`.
        answers (list[dict]): [{id, path}] from anchoring.
        table (dict): Output of `values`.
        prefixes (set[str]): Table names (spec files without .csv).
        candidates (dict[int, list[str]] | None): Per item id, the paths whose value matches its
            number (as `anchor --shortlist` computes); computed here if not given.

    Returns:
        dict[int, str]: Item id -> reason, for flagged items only.
    """
    path_of = {a["id"]: a.get("path") for a in answers}
    sentences: dict[str, list[dict]] = defaultdict(list)
    for item in found:
        sentences[re.sub(r"\[\[(.*?)\]\]", r"\1", item["sentence"])].append(item)
    flags = {}
    for group in sentences.values():
        if len(group) < 2 or not any(path_of.get(i["id"]) for i in group):
            continue
        cands = {
            i["id"]: candidates[i["id"]]
            if candidates is not None and i["id"] in candidates
            else [p for p in table if judge(signed(i), p, table) == "traced"]
            for i in group
        }
        cover: Counter = Counter()
        for i in group:
            cover.update({table_of(p, prefixes) for p in cands[i["id"]]})
        if not cover:
            continue
        n = max(cover.values())
        leaders = [t for t, c in cover.items() if c == n]
        if n < 2 or len(leaders) > 1:
            continue
        main = leaders[0]
        for i in group:
            path = path_of.get(i["id"])
            if (
                path
                and judge(signed(i), path, table) == "traced"
                and table_of(path, prefixes) != main
                and any(table_of(p, prefixes) == main for p in cands[i["id"]])
            ):
                flags[i["id"]] = (
                    f"the other numbers of this sentence come from {main}, "
                    f"which also has a cell matching {signed(i)}"
                )
    return flags


def by_status(results: list[str]) -> dict[str, int]:
    """
    Count judgements.

    Args:
        results (list[str]): Output of `judge` per item.

    Returns:
        dict[str, int]: Count per status.
    """
    counts: dict[str, int] = defaultdict(int)
    for r in results:
        counts[r] += 1
    return dict(counts)


def dump(path: str | Path, rows: list[dict]) -> None:
    """
    Write items or answers as JSON.

    Args:
        path (str | Path): Output file.
        rows (list[dict]): Data.
    """
    Path(path).write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
