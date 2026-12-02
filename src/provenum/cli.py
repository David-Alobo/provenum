"""provenum: keep the numbers in a manuscript tied to the data that produced them.

Commands:
    provenum values SPEC --tables DIR --out numbers.tex   generate \\val{} entries from tables
    provenum lint MANUSCRIPT...                            list hard-coded decimals in prose
    provenum migrate MANUSCRIPT --answers A.json SPEC --tables DIR
                                                           replace anchored numbers with \\val{}
    provenum audit MANUSCRIPT... --tables DIR [--config C] trace numbers to tables by context
    provenum diff numbers.tex [--rev HEAD | --old OLD.tex] --manuscript FILE...
                                                           what a rerun changed in the text
    provenum check MANUSCRIPT... --values numbers.tex      guards and wording against the values
    provenum init TABLES_DIR [--out numbers.toml]          guess a starting spec from the tables
    provenum serve [--port 8765]                           web app for the whole workflow
"""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path


def _values(args: argparse.Namespace) -> int:
    """
    Write numbers.tex from the tables named in the spec.

    Args:
        args (argparse.Namespace): Parsed arguments.

    Returns:
        int: Exit code.
    """
    from provenum.macros import generate, load_specs

    text, n = generate(load_specs(args.spec), args.tables)
    args.out.write_text(text, encoding="utf-8", newline="\n")
    print(f"{n} values written to {args.out}")
    return 0


def _lint(args: argparse.Namespace) -> int:
    """
    Print hard-coded decimals; exit 1 if any (so CI can enforce \\val{} once a paper is migrated).

    Args:
        args (argparse.Namespace): Parsed arguments.

    Returns:
        int: Exit code.
    """
    from provenum.macros import lint

    total = 0
    for f in args.manuscript:
        hits = lint(f)
        total += len(hits)
        for line, number, text in hits:
            print(f"{f}:{line}: hard-coded {number}  | {text[:90]}")
    print(f"{total} hard-coded decimal(s)")
    return 1 if total and args.strict else 0


def _migrate(args: argparse.Namespace) -> int:
    """
    Replace anchored, value-checked numbers with \\val{} in place (writes a .bak copy first).

    Args:
        args (argparse.Namespace): Parsed arguments.

    Returns:
        int: Exit code.
    """
    from provenum.anchor import values
    from provenum.macros import load_specs
    from provenum.migrate import migrate

    table = values(load_specs(args.spec), args.tables)
    answers = json.loads(args.answers.read_text(encoding="utf-8"))
    report = migrate(args.manuscript, answers, table, dry_run=args.dry_run)
    for status, n in Counter(r["status"] for r in report).items():
        print(f"{status}: {n}")
    for r in report:
        if r["status"] != "replaced":
            reason = f": {r['reason']}" if r.get("reason") else ""
            print(f"  line {r['line']}: {r['number']} -> {r.get('path')} ({r['status']}{reason})")
    return 0


def _audit(args: argparse.Namespace) -> int:
    """
    Context-anchored audit without macros: trace each number to the cell its words point to.

    Args:
        args (argparse.Namespace): Parsed arguments.

    Returns:
        int: 1 if any mismatch or unsourced number, else 0.
    """
    from provenum.context import Config, Matcher, extract
    from provenum.tables import load

    cfg = Config.load(args.config)
    matcher = Matcher(load(args.tables, derived=False, exclude=cfg.exclude), cfg)
    flagged = 0
    for f in args.manuscript:
        for item in extract(f, cfg):
            j = matcher.judge(item)
            if j.status in ("mismatch", "unsourced"):
                flagged += 1
                exp = (
                    f" (anchor: {j.best.value:.4g} in {Path(j.best.file).name} [{j.best.column}])"
                    if j.best
                    else ""
                )
                print(f"{f}:{item.stated.line}: {j.status} {item.stated.text}{exp}")
    print(f"{flagged} number(s) flagged")
    return 1 if flagged else 0


def _diff(args: argparse.Namespace) -> int:
    """
    Report cited values that changed between two values files, flagging claim-breaking changes.

    Args:
        args (argparse.Namespace): Parsed arguments.

    Returns:
        int: 1 with --strict if a cited value changed sign, crossed alpha, changed whether its
            interval includes zero, or was removed; else 0.
    """
    from provenum.diff import compare, old_from_git, read_values, report, uses

    if hasattr(sys.stdout, "reconfigure"):  # the report has non-ASCII text (Å, →)
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    new = read_values(args.values.read_text(encoding="utf-8"))
    try:
        old_text = (
            args.old.read_text(encoding="utf-8")
            if args.old
            else old_from_git(args.values, args.rev)
        )
    except (OSError, RuntimeError) as e:
        print(f"provenum diff: cannot read the old values ({e})", file=sys.stderr)
        return 2
    changes = compare(read_values(old_text), new, args.alpha)
    cited = uses(args.manuscript)
    print(
        report(changes, cited, new, markdown=args.format == "markdown", show_all=args.all), end=""
    )
    flagged = [c for c in changes if c.path in cited and (c.flags or c.new is None)]
    return 1 if args.strict and flagged else 0


def _check(args: argparse.Namespace) -> int:
    """
    Check guards (errors) and wording (warnings) against the current values.

    Args:
        args (argparse.Namespace): Parsed arguments.

    Returns:
        int: 1 if a guard fails, or with --strict if any wording warning; else 0.
    """
    from provenum.diff import read_values
    from provenum.guards import check

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    values = read_values(args.values.read_text(encoding="utf-8"))
    findings = check(args.manuscript, values, args.alpha)
    for x in findings:
        label = "error" if x.kind == "guard" else "warning"
        print(f"{x.file}:{x.line}: {label}: {x.message}\n    {' '.join(x.sentence.split())[:240]}")
    errors = sum(x.kind == "guard" for x in findings)
    print(f"{errors} failed guard(s), {len(findings) - errors} wording warning(s)")
    return 1 if errors or (args.strict and findings) else 0


def _init(args: argparse.Namespace) -> int:
    """
    Write a starting spec guessed from the tables (never overwriting one without --force).

    Args:
        args (argparse.Namespace): Parsed arguments.

    Returns:
        int: Exit code.
    """
    from provenum.scaffold import scaffold

    if args.out.exists() and not args.force:
        print(f"{args.out} exists; use --force to overwrite it", file=sys.stderr)
        return 1
    text, n = scaffold(args.tables)
    if not n:
        print(f"no CSV tables under {args.tables}", file=sys.stderr)
        return 1
    args.out.write_text(text, encoding="utf-8", newline="\n")
    checks = text.count("# CHECK")
    print(f"{n} table(s) described in {args.out}"
          + (f"; {checks} need a key checked (search for CHECK)" if checks else ""))  # fmt: skip
    return 0


def _anchor(args: argparse.Namespace) -> int:
    """
    Ask a local model (Ollama) which value each hand-typed number reports; write [{id, path}].

    Args:
        args (argparse.Namespace): Parsed arguments.

    Returns:
        int: Exit code.
    """
    from provenum.anchor import catalogue, items, judge, one_table_flags, signed, values
    from provenum.llm import anchor_all
    from provenum.macros import load_specs

    specs = load_specs(args.spec)
    notes = args.notes.read_text(encoding="utf-8") if args.notes else ""
    found = items(args.manuscript)
    table = values(specs, args.tables)
    shortlists = None
    if args.shortlist:  # migration mode: the model only picks among value-matching cells
        shortlists = {
            i["id"]: [p for p in table if judge(signed(i), p, table) == "traced"] for i in found
        }

    def progress(done: int, total: int) -> None:
        if done % 25 == 0 or done == total:
            print(f"  {done}/{total}", flush=True)

    answers = anchor_all(
        found, catalogue(specs, args.tables), notes, args.model, args.host, progress, shortlists
    )
    # a link that leaves its sentence's table goes to a person ("flag"); migrate leaves it as is
    prefixes = {s.file.removesuffix(".csv") for s in specs}
    flags = one_table_flags(found, answers, table, prefixes, shortlists)
    for a in answers:
        if a["id"] in flags:
            a["flag"] = flags[a["id"]]
    args.out.write_text(json.dumps(answers, indent=1), encoding="utf-8", newline="\n")
    print(
        f"{sum(1 for a in answers if a['path'])} of {len(answers)} anchored "
        f"({len(flags)} flagged to confirm); written to {args.out}"
    )
    return 0


def _serve(args: argparse.Namespace) -> int:
    """
    Run the local web app.

    Args:
        args (argparse.Namespace): Parsed arguments.

    Returns:
        int: Exit code.
    """
    from provenum.web.server import serve

    serve(args.host, args.port, args.workdir, args.ttl * 3600, tuple(args.allow_host))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """
    Dispatch a provenum command.

    Args:
        argv (Sequence[str] | None): Command-line arguments; sys.argv if None.

    Returns:
        int: Exit code.
    """
    parser = argparse.ArgumentParser(prog="provenum", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("values", help="generate \\val{} entries from tables")
    p.add_argument("spec", type=Path)
    p.add_argument("--tables", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(run=_values)

    p = sub.add_parser("anchor", help="ask a local model which value each number reports")
    p.add_argument("manuscript", type=Path)
    p.add_argument("--spec", type=Path, required=True)
    p.add_argument("--tables", type=Path, required=True)
    p.add_argument("--model", default="qwen2.5:14b-instruct")
    p.add_argument("--host", default="http://127.0.0.1:11434", help="Ollama server URL")
    p.add_argument("--notes", type=Path, help="text file of project vocabulary for the model")
    p.add_argument(
        "--shortlist",
        action="store_true",
        help="migration mode: the model picks among cells whose value matches (not for audits)",
    )
    p.add_argument("--out", type=Path, required=True, help="answers JSON for migrate")
    p.set_defaults(run=_anchor)

    p = sub.add_parser("lint", help="list hard-coded decimals in prose")
    p.add_argument("manuscript", nargs="+", type=Path)
    p.add_argument("--strict", action="store_true", help="exit 1 if any are found")
    p.set_defaults(run=_lint)

    p = sub.add_parser("migrate", help="replace anchored numbers with \\val{}")
    p.add_argument("manuscript", type=Path)
    p.add_argument("--answers", type=Path, required=True, help="JSON [{id, path}] from anchoring")
    p.add_argument("--spec", type=Path, required=True)
    p.add_argument("--tables", type=Path, required=True)
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(run=_migrate)

    p = sub.add_parser("audit", help="trace numbers to tables by context (no macros needed)")
    p.add_argument("manuscript", nargs="+", type=Path)
    p.add_argument("--tables", nargs="+", type=Path, required=True)
    p.add_argument("--config", type=Path)
    p.set_defaults(run=_audit)

    p = sub.add_parser("diff", help="what a rerun changed in the text")
    p.add_argument("values", type=Path, help="the regenerated values file (numbers.tex)")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--rev", default="HEAD", help="git revision of the old values (default HEAD)")
    src.add_argument("--old", type=Path, help="old values file, instead of git")
    p.add_argument("--manuscript", nargs="+", type=Path, default=[], help="files citing \\val{}")
    p.add_argument("--alpha", type=float, default=0.05, help="significance level (default 0.05)")
    p.add_argument("--format", choices=["text", "markdown"], default="text")
    p.add_argument("--all", action="store_true", help="also list changes not cited in the text")
    p.add_argument("--strict", action="store_true", help="exit 1 if a cited claim needs a look")
    p.set_defaults(run=_diff)

    p = sub.add_parser("check", help="check guards and wording against the current values")
    p.add_argument("manuscript", nargs="+", type=Path)
    p.add_argument("--values", type=Path, required=True, help="values file (numbers.tex)")
    p.add_argument("--alpha", type=float, default=0.05, help="significance level (default 0.05)")
    p.add_argument("--strict", action="store_true", help="exit 1 on wording warnings too")
    p.set_defaults(run=_check)

    p = sub.add_parser("init", help="guess a starting spec from a folder of tables")
    p.add_argument("tables", type=Path, help="directory of result tables (CSV)")
    p.add_argument("--out", type=Path, default=Path("numbers.toml"))
    p.add_argument("--force", action="store_true", help="overwrite an existing spec")
    p.set_defaults(run=_init)

    p = sub.add_parser("serve", help="web app: upload a LaTeX project and tables, review, download")
    p.add_argument("--host", default="127.0.0.1", help="interface to listen on")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--workdir", type=Path, help="where sessions are kept (default: temp)")
    p.add_argument(
        "--ttl",
        type=float,
        default=6.0,
        help="hours a session may sit idle before its files are deleted (default 6)",
    )
    p.add_argument("--allow-host", action="append", default=[], metavar="HOST:PORT",
                   help="extra Host header to accept, e.g. behind a reverse proxy")  # fmt: skip
    p.set_defaults(run=_serve)

    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
