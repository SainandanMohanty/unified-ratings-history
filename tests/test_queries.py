"""The commands that answer questions from a finished build. The made-up files are dated 2026-10-01."""
import csv

import pytest
from builders import action, bond, document, issuer, write_zip

from ratings_history.cli import main

C1, C2, C3 = "TEST00011", "TEST00022", "TEST00033"


@pytest.fixture
def ask(run_agencies, tmp_path, capsys):
    """Run a command on made-up bonds and return the rows it writes."""
    def go(*args, **agencies):
        out = run_agencies(**agencies)
        file = tmp_path / "answer.csv"
        assert main([*args, "--from-build", str(out), "--file", str(file)]) == 0
        with open(file, newline="") as f:
            return list(csv.DictReader(f))
    return go


def pick(rows, *cols):
    return [tuple(r[c] for c in cols) for r in rows]


def test_show_lists_every_action_from_all_agencies_in_date_order(ask):
    got = ask("show", C1.lower(), moodys=[bond(action("A1", "2020-01-01"), action("P-1", "2022-01-01"), cusip=C1), bond(action("B1"), cusip=C2)],
              sp=[bond(action("A (sf)", "2021-01-01"), cusip=C1)])
    assert pick(got, "date", "agency", "rating_published") == [
        ("2020-01-01", "moodys", "A1"), ("2021-01-01", "sp", "A (sf)"), ("2022-01-01", "moodys", "P-1")]


def test_show_prints_the_bond_and_its_overall_rating(run_agencies, capsys):
    out = run_agencies(moodys=[bond(action("Baa3"), cusip=C1, name="4% Notes")], sp=[bond(action("BB+"), cusip=C1)])
    assert main(["show", C1, "--from-build", str(out)]) == 0
    text = capsys.readouterr().out
    assert "Example Corp" in text and "4% Notes" in text and "HY" in text and "Baa3" in text


def test_issuer_lists_all_its_bonds_with_current_ratings(ask):
    got = ask("issuer", "example", moodys=[
        bond(action("A1", "2020-01-01"), action("A3", "2021-01-01"), cusip=C1, maturity="2030-01-01"),
        bond(action("A1", "2020-01-01"), action("WR", "2021-01-01", "WO"), cusip=C2, maturity="2029-01-01")],
        sp=[bond(action("A"), cusip=C1)])
    assert pick(got, "cusip", "moodys_rating", "sp_rating", "overall_rank") == [(C1, "A3", "A", "7"), (C2, "", "", "")]  # rated ones first


@pytest.mark.parametrize("args", [["show", "NOPE00000"], ["issuer", "nobody"]])
def test_nothing_found_is_an_error(run_agencies, capsys, args):
    out = run_agencies(moodys=[bond(action(), cusip=C1)])
    assert main([*args, "--from-build", str(out)]) == 1
    assert "No bond" in capsys.readouterr().err


@pytest.mark.parametrize("text", [f"name,CUSIP\nx,{C2.lower()}\ny,NOPE00000\nz, {C1} \n", f"{C2}\nNOPE00000\n{C1}\n"])
def test_lookup_keeps_the_order_of_the_list_and_shows_what_is_missing(ask, tmp_path, text):
    (tmp_path / "mine.csv").write_text(text, encoding="utf-8-sig")
    bonds = [bond(action("A1", "2020-01-01"), action("A3", "2021-01-01"), cusip=C1), bond(action("B1"), cusip=C2)]
    latest = ask("lookup", str(tmp_path / "mine.csv"), moodys=bonds)
    assert pick(latest, "cusip", "found", "moodys_rating") == [(C2, "true", "B1"), ("NOPE00000", "false", ""), (C1, "true", "A3")]
    dated = ask("lookup", str(tmp_path / "mine.csv"), "--date", "2020-12-31", moodys=bonds)
    assert pick(dated, "moodys_rating") == [("B1",), ("",), ("A1",)]


def test_lookup_explains_an_unusable_list(run_agencies, tmp_path, capsys):
    out = run_agencies(moodys=[bond(action(), cusip=C1)])
    assert main(["lookup", str(tmp_path / "none.csv"), "--from-build", str(out)]) == 1
    (tmp_path / "empty.csv").write_text("")
    assert main(["lookup", str(tmp_path / "empty.csv"), "--from-build", str(out)]) == 1


CHANGING = [bond(action("Baa3", "2020-01-01"), action("Ba2", "2021-01-01"), action("Ba2", "2021-06-01"), action("Baa3", "2022-01-01"), cusip=C1),
            bond(action("A1", "2020-01-01"), action("A2", "2021-03-01"), action("WR", "2021-04-01", "WO"), cusip=C2)]


@pytest.mark.parametrize("args, expected", [
    ([], [("2021-01-01", C1, "downgrade", "Baa3", "Ba2", "2", "IG to HY"), ("2021-03-01", C2, "downgrade", "A1", "A2", "1", ""),
          ("2022-01-01", C1, "upgrade", "Ba2", "Baa3", "2", "HY to IG")]),
    (["--from", "2021-01-02", "--to", "2021-12-31"], [("2021-03-01", C2, "downgrade", "A1", "A2", "1", "")]),
    (["--crossed", "--to", "2021-12-31"], [("2021-01-01", C1, "downgrade", "Baa3", "Ba2", "2", "IG to HY")]),
])
def test_changes_lists_upgrades_and_downgrades(ask, args, expected):
    got = ask("changes", *args, moodys=CHANGING)
    assert pick(got, "date", "cusip", "direction", "from_rating", "to_rating", "notches", "crossed") == expected


def test_splits_lists_the_widest_like_for_like_gaps(ask):
    under = "LT SR GO UNDERLYING"
    got = ask("splits", moodys=[bond(action("A1"), cusip=C1), bond(action("Baa1", rt=under), cusip=C2), bond(action("A1"), cusip=C3),
                                bond(action("Ca"), cusip="TEST00044"), bond(action("A1"), cusip="TEST00055", maturity="2024-01-01")],
              sp=[bond(action("BBB"), cusip=C1), bond(action("AAA"), cusip=C2), bond(action("BB"), cusip=C3),
                  bond(action("D"), cusip="TEST00044"), bond(action("BB"), cusip="TEST00055")])
    assert pick(got, "cusip", "notch_gap") == [(C3, "7"), (C1, "4")]  # not: mixed kinds of rating, near default, matured


def test_stats_counts_where_ratings_were_a_year_later(ask):
    got = ask("stats", "--from", "2020", "--to", "2021", moodys=[
        bond(action("A1", "2019-01-01"), action("Baa1", "2020-06-01"), cusip=C1),                     # A -> BBB, BBB -> BBB
        bond(action("A3", "2019-01-01"), action("WR", "2021-06-01", "WO"), cusip=C2),                 # A -> A, A -> NR
        bond(action("A2", "2019-01-01"), cusip=C3, maturity="2020-03-01")])                           # A -> NR
    assert pick(got, "agency", "from_rating", "to_rating", "bonds", "percent") == [
        ("moodys", "A", "A", "1", "25.0"), ("moodys", "A", "BBB", "1", "25.0"), ("moodys", "A", "NR", "2", "50.0"),
        ("moodys", "BBB", "BBB", "1", "100.0")]


def test_stats_only_uses_years_that_are_complete(ask):
    got = ask("stats", moodys=[bond(action("A1", "2010-01-01"), cusip=C1)])
    assert pick(got, "from_rating", "to_rating", "bonds") == [("A", "A", "12")]  # 2013 to 2024


def test_long_answers_are_cut_short_on_screen(run_agencies, capsys):
    out = run_agencies(moodys=[bond(action(), cusip=f"TEST{n:05d}") for n in range(5)])
    assert main(["issuer", "example", "--limit", "2", "--from-build", str(out)]) == 0
    text = capsys.readouterr().out
    assert text.count("TEST0") == 2 and "3 more" in text


def test_commands_need_a_build_first(tmp_path, capsys):
    for args in (["show", C1], ["issuer", "x"], ["changes"], ["splits"], ["stats"]):
        assert main([*args, "--from-build", str(tmp_path)]) == 1
        assert "ratings build" in capsys.readouterr().err


def test_issuer_finds_the_companys_bonds_under_its_other_names(run_agencies, tmp_path, capsys):
    write_zip(tmp_path / "raw/m.zip", document(issuer(bond(action(), cusip="AAAAAA111"), name="Old Name Inc"),
                                               issuer(bond(action(), cusip="AAAAAA222"), name="New Name Inc")))
    out = run_agencies()
    assert main(["issuer", "old name", "--from-build", str(out)]) == 0
    text = capsys.readouterr().out
    assert "AAAAAA111" in text and "AAAAAA222" in text


def test_stats_can_count_each_company_once(ask):
    a, b = action("A1", "2019-01-01"), action("Baa1", "2020-06-01")
    got = ask("stats", "--by", "company", "--from", "2020", "--to", "2020",
              moodys=[bond(a, cusip=C1), bond(a, cusip=C2), bond(a, cusip=C3), bond(a, b, cusip="TEST00044")])
    assert pick(got, "from_rating", "to_rating", "companies", "percent") == [("A", "A", "0.75", "75.0"), ("A", "BBB", "0.25", "25.0")]


def leads(rows):
    return pick(rows, "agencies", "direction", "first", "days", "bonds")


def test_first_shows_who_moved_first_and_counts_a_company_once(ask):
    m = [action("A1", "2020-01-01"), action("A3", "2021-01-01")]
    s = [action("A+", "2020-01-01"), action("A-", "2021-01-31")]
    got = ask("first", moodys=[bond(*m, cusip=C1), bond(*m, cusip=C2)], sp=[bond(*s, cusip=C1), bond(*s, cusip=C2)])
    assert leads(got) == [("moodys, sp", "downgrade", "moodys", "30", "2")]


@pytest.mark.parametrize("sp, expected", [
    ([("A-", "2021-01-01")], [("moodys, sp", "downgrade", "same day", "0", "1")]),
    ([("AA", "2021-01-31")], []),                                                            # other direction
    ([("A-", "2022-01-31")], []),                                                            # too long after
    ([("A", "2021-01-10"), ("A-", "2021-03-01")], [("moodys, sp", "downgrade", "moodys", "9", "1")]),  # one episode
])
def test_first_pairs_only_moves_that_belong_together(ask, sp, expected):
    got = ask("first", moodys=[bond(action("A1", "2020-01-01"), action("A3", "2021-01-01"), cusip=C1)],
              sp=[bond(action("A+", "2020-01-01"), *(action(*x) for x in sp), cusip=C1)])
    assert leads(got) == expected


def test_outlooks_shows_what_happened_within_a_year(ask):
    def b(cusip, *later, first="Negative", **kw):
        return bond(action("A", "2019-01-01", rol="Stable"), action("A", "2020-01-01", rol=first, rac=None), *later, cusip=cusip, **kw)
    got = ask("outlooks", sp=[
        b("AAAAAA111", action("A-", "2020-06-01", rol="Stable")),
        b("AAAAAA222", action("A", "2020-03-01", rol="Negative", rac=None), action("A-", "2021-06-01", rol="Negative")),   # too late
        b("AAAAAA333", action("NR", "2020-02-01", "WO")), b("AAAAAA444", maturity="2020-05-01")])
    negative, = [r for r in got if r["signal"] == "Negative outlook"]
    assert tuple(negative[k] for k in ("agency", "downgrade", "upgrade", "unchanged", "ended", "events")) == ("sp", "25.0", "0.0", "25.0", "50.0", "1")
    assert negative["median_days_to_downgrade"] == "152.0"


def test_outlooks_covers_watches_and_skips_years_not_over_yet(ask):
    got = ask("outlooks", sp=[bond(action("A", "2019-01-01"), action("A", "2020-01-01", wst="WatchNeg", rac=None), action("BBB", "2020-02-01", rac="DG"),
                                   action("BBB", "2025-06-01", wst="WatchPos", rac=None), cusip=C1)])
    assert pick(got, "signal", "downgrade") == [("Negative watch", "100.0")]


@pytest.mark.parametrize("args, expected", [
    (["outlooks"], "Negative outlook"), (["first"], "median_days"), (["stats"], "% of bonds"), (["stats", "--by", "company"], "% of companies"),
    (["changes"], "downgrade"), (["splits", "--min-gap", "1"], "notch_gap"), (["doctor"], "found"), (["diff", "SELF"], "No changes")])
def test_every_answer_prints_on_screen(run_agencies, capsys, args, expected):
    b = [bond(action("A1" if a == "moodys" else "A+", "2019-01-01"), action("A3" if a == "moodys" else "A", d, rol="Negative" if a == "sp" else None), cusip=C1)
         for a, d in (("moodys", "2020-01-01"), ("sp", "2020-02-01"))]
    out = run_agencies(moodys=[b[0]], sp=[b[1]])
    assert main([str(out) if x == "SELF" else x for x in args] + ["--from-build", str(out)]) == 0
    assert expected in capsys.readouterr().out


def test_first_uses_a_later_move_when_the_earliest_is_too_far_away(ask):
    got = ask("first", moodys=[bond(action("A1", "2015-01-01"), action("A2", "2016-01-01"), action("A3", "2016-06-15"), cusip=C1)],
              sp=[bond(action("A+", "2015-01-01"), action("A", "2016-11-25"), cusip=C1)])
    assert leads(got) == [("moodys, sp", "downgrade", "moodys", "163", "1")]


LATE = {"moodys": [bond(action("A1", "2020-01-01"), action("A3", "2025-11-01"), cusip=C1)],
        "sp": [bond(action("A+", "2020-01-01"), action("A-", "2025-11-20"), cusip=C1)]}


def test_first_leaves_out_months_that_may_be_incomplete_unless_asked(ask):
    assert ask("first", **LATE) == []
    assert leads(ask("first", "--to", "2025-12-31", **LATE)) == [("moodys, sp", "downgrade", "moodys", "19", "1")]


@pytest.mark.parametrize("args, warned", [(["changes"], True), (["changes", "--to", "2025-09-30"], False), (["changes", "--to", "2025-10-01"], True),
                                          (["first", "--to", "2025-12-31"], True), (["first", "--to", "2025-09-30"], False)])
def test_months_that_may_be_incomplete_come_with_a_warning(run_agencies, capsys, tmp_path, args, warned):
    out = run_agencies(**LATE)
    assert main([*args, "--from-build", str(out), "--file", str(tmp_path / "a.csv")]) == 0
    assert ("12 months late" in capsys.readouterr().out) is warned


def test_lookup_on_a_date_ignores_bonds_that_had_matured(ask, tmp_path):
    (tmp_path / "mine.csv").write_text(f"{C1}\n{C2}\n")
    bonds = [bond(action("A1", "2015-01-01"), cusip=C1, maturity="2018-06-30"), bond(action("A1", "2015-01-01"), cusip=C2, maturity="2018-07-01")]
    got = ask("lookup", str(tmp_path / "mine.csv"), "--date", "2018-06-30", moodys=bonds)
    assert pick(got, "found", "moodys_rating", "overall_rank") == [("true", "", ""), ("true", "A1", "5")]


@pytest.mark.parametrize("text", [f"id,CUSIP9\n1,{C1}\n", f"bond;cusip\nx;{C1}\n", f"bond\tcusip\nx\t{C1}\n"])
def test_lookup_refuses_to_guess_the_column(run_agencies, tmp_path, capsys, text):
    out = run_agencies(moodys=[bond(action(), cusip=C1)])
    (tmp_path / "mine.csv").write_text(text)
    assert main(["lookup", str(tmp_path / "mine.csv"), "--from-build", str(out)]) == 1
    assert "column called cusip" in capsys.readouterr().err


def test_first_says_why_recent_months_are_empty(run_agencies, capsys):
    out = run_agencies(**LATE)
    assert main(["first", "--from", "2025-10-01", "--from-build", str(out)]) == 0
    text = capsys.readouterr().out
    assert "Nothing found" in text and "Stops at 2025-09-30" in text
