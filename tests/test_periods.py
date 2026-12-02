import csv

import duckdb
import pytest
from builders import action, bond, document, issuer, write_zip

from ratings_history.cli import main

C1, C2 = "TEST00011", "TEST00022"


def rows(path):
    r = duckdb.sql(f"SELECT * FROM '{path}' ORDER BY ALL")
    return [dict(zip(r.columns, x)) for x in r.fetchall()]


def periods(out):
    return [(p["agency"], str(p["valid_from"]), p["valid_to"] and str(p["valid_to"]), p["status"], p["rating"], p["rating_rank"])
            for p in rows(out / "rating_periods.parquet")]


def monthly(out, *args, file="m.parquet"):
    assert main(["monthly", "--from-build", str(out), "--file", str(out / file), *args]) == 0
    return rows(out / file)


def test_each_period_ends_when_the_next_begins(run_agencies):
    out = run_agencies(moodys=[bond(action("A1", "2020-01-15"), action("A3", "2021-02-01"), action("WR", "2022-03-01", "WO"), cusip=C1)])
    assert periods(out) == [("moodys", "2020-01-15", "2021-02-01", "rated", "A1", 5),
                            ("moodys", "2021-02-01", "2022-03-01", "rated", "A3", 7),
                            ("moodys", "2022-03-01", None, "withdrawn", None, None)]
    assert {p["cusip"] for p in rows(out / "rating_periods.parquet")} == {C1}


def test_repeating_the_same_rating_does_not_start_a_new_period(run_agencies):
    out = run_agencies(sp=[bond(action("A", "2020-01-15"), action("A", "2021-02-01"), cusip=C1)])
    assert periods(out) == [("sp", "2020-01-15", None, "rated", "A", 6)]


def test_conflicting_ratings_are_ambiguous_only_while_they_conflict(run_agencies):
    out = run_agencies(moodys=[bond(action("A1", "2020-01-01", rt="Senior"), action("A2", "2021-01-01", rt="Other"),
                           action("A2", "2022-01-01", rt="Senior"), cusip=C1)])
    assert [p[3:5] for p in periods(out)] == [("rated", "A1"), ("ambiguous", None), ("rated", "A2")]


def test_periods_leave_out_insured_short_term_and_preliminary_ratings(run_agencies):
    out = run_agencies(moodys=[bond(action("Aaa", rt="LT SR GO INSURED"), action("P-1"), action("(P)A1"), action("A2"), cusip=C1)])
    assert [p[4] for p in periods(out)] == ["A2"]


def test_compare_carries_the_cusip(run_agencies):
    out = run_agencies(moodys=[bond(action("A1"), cusip=C1)], sp=[bond(action("A"), cusip=C1)])
    c, = rows(out / "ratings_compare.parquet")
    assert c["cusip"] == C1


@pytest.mark.parametrize("ratings, overall, worst, grade", [
    ({"moodys": "Baa2"}, 9, 9, "IG"),
    ({"moodys": "Baa3", "sp": "BB+"}, 11, 11, "HY"),                     # two ratings: the lower one
    ({"moodys": "Baa1", "sp": "BBB-", "fitch": "BB"}, 10, 12, "IG"),     # three ratings: the middle one
    ({"moodys": "Baa1", "sp": "BBB+", "fitch": "BB"}, 8, 12, "IG"),
    ({"moodys": "WR"}, None, None, None),
])
def test_one_overall_rating_per_bond(run_agencies, ratings, overall, worst, grade):
    out = run_agencies(**{a: [bond(action(r), cusip=C1)] for a, r in ratings.items()})
    tables = ["bonds", "ratings_compare"] if len(ratings) > 1 else ["bonds"]
    for t in tables:
        b, = rows(out / f"{t}.parquet")
        assert (b["overall_rank"], b["worst_rank"], b["grade"]) == (overall, worst, grade)


def test_bonds_say_whether_the_overall_rating_mixes_bases(run_agencies):
    out = run_agencies(moodys=[bond(action("Baa1", rt="LT SR GO UNDERLYING"), cusip=C1)], sp=[bond(action("AA"), cusip=C1)])
    assert rows(out / "bonds.parquet")[0]["same_basis"] is False


def test_monthly_uses_the_rating_held_at_each_month_end(run_agencies):
    out = run_agencies(moodys=[bond(action("A1", "2020-01-15"), action("A3", "2020-02-29"), action("Baa1", "2020-03-30"),
                           action("WR", "2020-05-31", "WO"), cusip=C1)],
              sp=[bond(action("A", "2020-03-05"), cusip=C1)])
    got = [(str(m["month_end"]), m["moodys_rating"], m["sp_rating"], m["overall_rank"]) for m in monthly(out, "--to", "2020-05-31")]
    assert got == [("2020-01-31", "A1", None, 5), ("2020-02-29", "A3", None, 7), ("2020-03-31", "Baa1", "A", 8),
                   ("2020-04-30", "Baa1", "A", 8), ("2020-05-31", None, "A", 6)]


def test_monthly_stops_where_publishing_may_still_be_behind(run_agencies):
    out = run_agencies(moodys=[bond(action("A1", "2025-07-15"), action("A2", "2026-02-01"), cusip=C1)])
    for args in ([], ["--to", "2026-09-30"]):
        assert [str(m["month_end"]) for m in monthly(out, *args)] == ["2025-07-31", "2025-08-31", "2025-09-30"]


def test_monthly_stops_at_maturity(run_agencies):
    out = run_agencies(moodys=[bond(action("A1", "2020-01-15"), cusip=C1, maturity="2020-03-31")])
    assert [str(m["month_end"]) for m in monthly(out)] == ["2020-01-31", "2020-02-29"]


def test_monthly_can_be_narrowed_and_written_as_csv(run_agencies):
    out = run_agencies(moodys=[bond(action("A1", "2020-01-15"), cusip=C1), bond(action("A1", "2020-01-15"), cusip=C2)])
    monthly(out, "--cusip", C2.lower(), "--from", "2020-02-01", "--to", "2020-03-15", file="m.csv")
    with open(out / "m.csv", newline="") as f:
        assert [(r["cusip"], r["month_end"]) for r in csv.DictReader(f)] == [(C2, "2020-02-29")]


def test_monthly_without_a_build_says_what_to_do(tmp_path, capsys):
    assert main(["monthly", "--from-build", str(tmp_path)]) == 1
    assert "ratings build" in capsys.readouterr().err


def test_the_oldest_zip_decides_where_monthly_stops(run_agencies, tmp_path):
    for sector, date, cusip in (("Corporate", "2025-10-01", C1), ("Financial", "2026-10-01", C2)):
        write_zip(tmp_path / f"raw/SP-{sector}-{date}.zip", document(issuer(bond(action("A", "2024-07-15"), cusip=cusip)), agency="sp", date=date))
    assert str(monthly(run_agencies())[-1]["month_end"]) == "2024-09-30"


@pytest.mark.parametrize("command", [["monthly", "--file", "m.csv"], ["stats"], ["outlooks"], ["first"]])
def test_files_without_a_date_are_explained(run_agencies, tmp_path, monkeypatch, capsys, command):
    monkeypatch.chdir(tmp_path)
    write_zip(tmp_path / "raw/s.zip", document(issuer(bond(action("A"), cusip=C1)), agency="sp", date=None))
    out = run_agencies(moodys=[bond(action("A1"), cusip=C1)])
    assert main([*command, "--from-build", str(out)]) == 1
    text = capsys.readouterr().err
    assert "S&P" in text and "Moody's" not in text
