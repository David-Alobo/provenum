import pytest

from provenum.anchor import items, judge, one_table_flags, signed, table_of, values
from provenum.macros import TableSpec, fmt, generate, lint
from provenum.migrate import migrate


@pytest.mark.parametrize(
    "value, how, expected",
    [
        (0.53037, "pct1", "53.0"),
        (6.776, "+f1", "+6.8"),
        (-1.86, "f1", r"\ensuremath{-}1.9"),
        (0.000413, "p", r"\ensuremath{4.1 \times 10^{-4}}"),
        (0.2, "p", "0.20"),
        (41.0, "int", "41"),
        (-16.355, "~f1", "16.4"),
    ],
)
def test_fmt(value, how, expected):
    assert fmt(value, how) == expected


@pytest.fixture
def project(tmp_path):
    (tmp_path / "summary.csv").write_text(
        "engine,run,top1\nvina,baseline,0.46262\nvina,box2,0.53037\n"
    )
    spec = [TableSpec("summary.csv", ["engine", "run"], default="pct1")]
    tex = tmp_path / "paper.tex"
    tex.write_text("Success rose from 46.3\\% to 53.0\\% and then to 99.9\\%.\n", newline="\n")
    return tmp_path, spec, tex


def test_generate_defines_every_cell(project):
    root, spec, _ = project
    text, n = generate(spec, root)
    assert n == 2
    assert r"\provenumset{summary/vina/box2/top1}{53.0}" in text


def test_judge_traces_and_flags(project):
    root, spec, _ = project
    table = values(spec, root)
    assert judge("53.0", "summary/vina/box2/top1", table) == "traced"
    assert judge("53.3", "summary/vina/box2/top1", table) == "mismatch"
    assert judge("53.0", "summary/vina/box9/top1", table) == "bad-path"
    assert judge("53.0", None, table) == "unanchored"


def test_migrate_replaces_only_checked_numbers_and_keeps_line_endings(project):
    root, spec, tex = project
    table = values(spec, root)
    answers = [
        {"id": 0, "path": "summary/vina/baseline/top1"},
        {"id": 1, "path": "summary/vina/box2/top1"},
        {"id": 2, "path": "summary/vina/box2/top1"},
    ]  # 99.9 is wrong: must stay
    report = migrate(tex, answers, table)
    out = tex.read_bytes().decode()
    assert r"\val{summary/vina/baseline/top1}" in out and r"\val{summary/vina/box2/top1}" in out
    assert "99.9" in out and "\r\n" not in out
    assert [r["status"] for r in report] == ["replaced", "replaced", "mismatch"]
    assert lint(tex) == [(1, "99.9", out.strip())]


@pytest.fixture
def signs(tmp_path):
    """Two tables with the same magnitudes, one change positive and one negative."""
    (tmp_path / "astex.csv").write_text(
        "engine,diff_pts,diff_low\nvina,1.18,-2.9\nsmina,-1.22,-7.3\n"
    )
    (tmp_path / "comparisons.csv").write_text("engine,delta_low,delta_pts\ngnina,-1.2195,-2.91\n")
    specs = [TableSpec("astex.csv", ["engine"]), TableSpec("comparisons.csv", ["engine"])]
    return values(specs, tmp_path), {"astex", "comparisons"}


def test_judge_needs_the_written_sign_to_agree(signs):
    table, _ = signs
    assert judge("+1.2", "astex/vina/diff_pts", table) == "traced"
    assert judge("+1.2", "comparisons/gnina/delta_low", table) == "sign-differs"
    assert judge("-1.2", "astex/vina/diff_pts", table) == "sign-differs"
    assert judge("−1.2", "comparisons/gnina/delta_low", table) == "traced"  # Unicode minus
    # no sign written ("fell by 1.2"): the size alone decides, as before
    assert judge("1.2", "comparisons/gnina/delta_low", table) == "traced"
    assert judge("1.3", "astex/vina/diff_pts", table) == "mismatch"


def test_items_record_an_explicit_plus(tmp_path):
    tex = tmp_path / "p.tex"
    tex.write_text("The changes were $+1.2$ [-2.9, 5.2] and 0.857 for Vina.\n")
    found = {i["number"]: i for i in items(tex)}
    assert signed(found["1.2"]) == "+1.2" and found["1.2"]["written"] == "1.2"
    assert signed(found["-2.9"]) == "-2.9" and signed(found["0.857"]) == "0.857"


def test_table_of_takes_the_longest_prefix():
    prefixes = {"summary", "subset_308/summary"}
    assert table_of("subset_308/summary/vina/baseline/top1", prefixes) == "subset_308/summary"
    assert table_of("summary/vina/baseline/top1", prefixes) == "summary"
    assert table_of("other/x", prefixes) == "other"


def test_one_table_flags_a_link_that_leaves_its_sentence_table(signs):
    table, prefixes = signs
    sentence = "For Vina and Smina the changes were 1.2 [-2.9] and -7.3."
    found = [
        {"id": 0, "number": "1.2", "sign": "+", "sentence": sentence.replace("1.2", "[[1.2]]")},
        {"id": 1, "number": "-2.9", "sign": "", "sentence": sentence.replace("-2.9", "[[-2.9]]")},
        {"id": 2, "number": "-7.3", "sign": "", "sentence": sentence.replace("-7.3", "[[-7.3]]")},
    ]
    answers = [
        {"id": 0, "path": "astex/vina/diff_pts"},
        {"id": 1, "path": "comparisons/gnina/delta_pts"},  # same value, but leaves astex
        {"id": 2, "path": "astex/smina/diff_low"},
    ]
    flags = one_table_flags(found, answers, table, prefixes)
    assert list(flags) == [1] and "astex" in flags[1]
    # all three in the main table: nothing to flag
    answers[1]["path"] = "astex/vina/diff_low"
    assert one_table_flags(found, answers, table, prefixes) == {}


def test_migrate_leaves_flagged_and_sign_differing_numbers(tmp_path):
    (tmp_path / "t.csv").write_text("engine,delta,rate\nvina,-1.22,0.53037\n")
    table = values([TableSpec("t.csv", ["engine"], default="pct1")], tmp_path)
    tex = tmp_path / "paper.tex"
    tex.write_text("Success was 53.0\\% and the change $+1.2$ points.\n", newline="\n")
    answers = [
        {"id": 0, "path": "t/vina/rate", "flag": "the other numbers of this sentence come from x"},
        {"id": 1, "path": "t/vina/delta"},
    ]
    report = migrate(tex, answers, table)
    assert [r["status"] for r in report] == ["to-confirm", "sign-differs"]
    assert report[0]["reason"].startswith("the other numbers")
    assert "\\val" not in tex.read_text()
