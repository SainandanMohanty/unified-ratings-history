"""`ratings diff` and `ratings doctor`. The made-up files are dated 2026-10-01, so they are complete to 2025-09-30."""
import csv

import pytest
from builders import action, bond, document, issuer, write_zip

from ratings_history.build import build
from ratings_history.cli import main

C1, C2 = "TEST00011", "TEST00022"


@pytest.fixture
def diff(tmp_path):
    def go(old, new):
        for name, bonds in (("old", old), ("new", new)):
            write_zip(tmp_path / name / "raw/m.zip", document(issuer(*bonds)))
            build(tmp_path / name / "raw", tmp_path / name / "out", workers=1, csv=False)
        file = tmp_path / "d.csv"
        assert main(["diff", str(tmp_path / "old/out"), "--from-build", str(tmp_path / "new/out"), "--file", str(file)]) == 0
        with open(file, newline="") as f:
            return [(r["change"], r["cusip"], r["date"], r["old_rating"], r["new_rating"]) for r in csv.DictReader(f)]
    return go


A1 = action("A1", "2020-01-01")


@pytest.mark.parametrize("old, new, expected", [
    ([A1], [A1], []),
    ([A1], [A1, action("A2", "2026-01-01")], [("new action", C1, "2026-01-01", "", "A2")]),
    ([A1], [A1, action("A2", "2021-01-01")], [("added late", C1, "2021-01-01", "", "A2")]),
    ([A1, action("A2", "2021-01-01")], [A1], [("action removed", C1, "2021-01-01", "A2", "")]),
    ([A1, action("A2", "2021-01-01")], [A1, action("A3", "2021-01-01")], [("action altered", C1, "2021-01-01", "A2", "A3")]),
])
def test_diff_sorts_changes_into_kinds(diff, old, new, expected):
    assert diff([bond(*old, cusip=C1)], [bond(*new, cusip=C1)]) == expected


def test_diff_lists_bonds_added_and_removed_once_each(diff):
    got = diff([bond(A1, action("A2", "2021-01-01"), cusip=C1)], [bond(A1, action("A3", "2021-01-01"), cusip=C2)])
    assert sorted(got) == [("bond removed", C1, "2020-01-01", "A2", ""), ("new bond", C2, "2020-01-01", "", "A3")]


def test_diff_matches_bonds_without_a_cusip(diff):
    assert diff([bond(A1, ini="7"), bond(A1, name="x")], [bond(A1, name="x"), bond(A1, ini="7")]) == []


def test_diff_reports_corrected_bond_details(tmp_path, capsys):
    for name, bonds in (("old", bond(A1, cusip=C1, name="Old", maturity="2030-01-01")), ("new", bond(A1, cusip=C1, name="New", maturity="2040-01-01"))):
        write_zip(tmp_path / name / "raw/m.zip", document(issuer(bonds)))
        build(tmp_path / name / "raw", tmp_path / name / "out", workers=1, csv=False)
    args = ["diff", str(tmp_path / "old/out"), "--from-build", str(tmp_path / "new/out")]
    assert main(args) == 0
    assert "details changed" in capsys.readouterr().out
    assert main([*args, "--file", str(tmp_path / "d.csv")]) == 0
    with open(tmp_path / "d.csv", newline="") as f:
        r, = csv.DictReader(f)
    assert (r["change"], r["cusip"], r["detail"]) == ("details changed", C1, "name: Old to New; maturity: 2030-01-01 to 2040-01-01")


def test_diff_needs_an_older_build(tmp_path, run_agencies, capsys):
    out = run_agencies(moodys=[bond(A1)])
    assert main(["diff", str(tmp_path / "nothing"), "--from-build", str(out)]) == 1
    assert "nothing" in capsys.readouterr().err


def doctor(tmp_path, capsys, *args):
    assert main(["doctor", "--data", str(tmp_path / "raw"), "--from-build", str(tmp_path / "out"), *args]) == 0
    return capsys.readouterr().out


def test_doctor_checks_the_zips(tmp_path, capsys):
    write_zip(tmp_path / "raw/SP-Corporate-2026-09-01.zip", document(issuer(bond(A1)), agency="sp"))
    write_zip(tmp_path / "raw/Fitch_Ratings-2026-10-01.zip", document(issuer(bond(A1)), agency="fitch"))
    text = doctor(tmp_path, capsys)
    assert "Missing: Moody's" in text and "SP-RMBS" in text and "SP-Corporate" not in text.split("Missing S&P files")[1].split("\n")[0]
    assert "different months" in text and "No build" in text


def test_doctor_reports_a_bad_zip_and_carries_on(tmp_path, capsys):
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw/bad.zip").write_bytes(b"no")
    text = doctor(tmp_path, capsys)
    assert "bad.zip is damaged" in text and "No build" in text


def test_doctor_flags_oddities_in_the_build(run_agencies, tmp_path, capsys):
    run_agencies(moodys=[bond(A1, cusip="TEST00014", maturity="2022-01-01"), bond(A1, cusip="TEST00015", name="wrong digit"),
                         bond(A1, action("Caa1", "2021-01-01"), name="big move"), bond(action("A1", "2027-01-01"), name="future"),
                         bond(A1, action("A3", "2020-01-01"), name="conflict"), bond(A1, coupon="0.4", name="coupon")])
    doctor(tmp_path, capsys, "--file", str(tmp_path / "odd.csv"))
    with open(tmp_path / "odd.csv", newline="") as f:
        got = {r["check"]: r["name"] for r in csv.DictReader(f)}
    assert got == {"still rated after maturity": "Test Note", "wrong CUSIP check digit": "wrong digit", "moved 10 or more notches at once": "big move",
                   "dated after its file": "future", "latest ratings conflict": "conflict", "coupon above 25%": "coupon"}


def test_doctor_says_when_the_zips_are_newer_than_the_build(run_agencies, tmp_path, capsys):
    import os
    out = run_agencies(moodys=[bond(A1)])
    assert "newer than" not in doctor(tmp_path, capsys)
    os.utime(out / "run_report.json", (1, 1))
    assert "newer than" in doctor(tmp_path, capsys)


def test_doctor_says_when_files_have_no_date_and_carries_on(tmp_path, capsys):
    write_zip(tmp_path / "raw/m.zip", document(issuer(bond(A1, coupon="0.4")), date=None))
    build(tmp_path / "raw", tmp_path / "out", workers=1)
    text = doctor(tmp_path, capsys)
    assert "no creation date" in text and "coupon above 25%" in text


def test_diff_still_works_when_the_older_files_have_no_date(tmp_path, capsys):
    for name, date, actions in (("old", None, [A1]), ("new", "2026-10-01", [A1, action("A2", "2021-01-01")])):
        write_zip(tmp_path / name / "raw/m.zip", document(issuer(bond(*actions, cusip=C1)), date=date))
        build(tmp_path / name / "raw", tmp_path / name / "out", workers=1, csv=False)
    assert main(["diff", str(tmp_path / "old/out"), "--from-build", str(tmp_path / "new/out")]) == 0
    text = capsys.readouterr().out
    assert "new action" in text and "no creation date" in text and "added late" not in text
