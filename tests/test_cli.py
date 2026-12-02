import csv

import pytest
from builders import action, bond, document, issuer, write_zip

from ratings_history.cli import main


@pytest.fixture
def data(tmp_path):
    write_zip(tmp_path / "raw/m.zip", document(
        issuer(bond(action("A1", "2020-05-05"), action("A2", "2022-05-05"), cusip="TEST00011"), name="O'Neil 100% Corp"),
        issuer(bond(action("B1")), name="Other", sector="CLO")))
    write_zip(tmp_path / "raw/s.zip", document(issuer(bond(action("A", "2021-05-05"), cusip="TEST00011")), agency="sp"))
    return tmp_path


def call(data, *args):
    return main([args[0], *(["--data", str(data / "raw")] if args[0] != "export" else []),
                 *(["--out", str(data / "out")] if args[0] == "build" else []),
                 *(["--from-build", str(data / "out")] if args[0] == "export" else []), *args[1:]])


def exported(data, *args):
    call(data, "build", "--workers", "1")
    assert call(data, "export", "--file", str(data / "x.csv"), *args) == 0
    with open(data / "x.csv", newline="") as f:
        return sorted((r["agency"], r["rating"]) for r in csv.DictReader(f))


@pytest.mark.parametrize("args,expected", [
    ([], [("moodys", "A1"), ("moodys", "A2"), ("moodys", "B1"), ("sp", "A")]),
    (["--issuer", "o'neil 100%"], [("moodys", "A1"), ("moodys", "A2"), ("sp", "A")]),
    (["--sector", "clo"], [("moodys", "B1")]),
    (["--matched-only"], [("moodys", "A1"), ("moodys", "A2"), ("sp", "A")]),
    (["--from", "2021-01-01", "--to", "2021-12-31"], [("sp", "A")])])
def test_export_filters(data, args, expected):
    assert exported(data, *args) == expected


def test_check_lists_agencies_found_and_missing(data, capsys):
    assert call(data, "check") == 0
    text = capsys.readouterr().out
    assert "m.zip" in text and "Moody's" in text and "Missing: Fitch" in text


def test_problems_are_explained_without_a_traceback(tmp_path, capsys):
    (tmp_path / "raw").mkdir()
    assert main(["build", "--data", str(tmp_path / "raw")]) == 1
    assert "No ZIP files" in capsys.readouterr().err
    assert main(["export", "--from-build", str(tmp_path), "--file", str(tmp_path / "x.csv")]) == 1
    assert "ratings build" in capsys.readouterr().err


def test_export_includes_the_cusip(data):
    exported(data)
    with open(data / "x.csv", newline="") as f:
        assert {r["cusip"] for r in csv.DictReader(f)} == {"TEST00011", ""}


def test_export_writes_parquet_when_the_file_name_says_so(data):
    call(data, "build", "--workers", "1")
    assert call(data, "export", "--file", str(data / "x.parquet")) == 0
    assert (data / "x.parquet").read_bytes()[:4] == b"PAR1"


@pytest.mark.parametrize("name", ["x.txt", "x.csv.gz", "x"])
def test_other_file_types_are_refused(data, capsys, name):
    call(data, "build", "--workers", "1")
    assert call(data, "export", "--file", str(data / name)) == 1
    assert ".csv or .parquet" in capsys.readouterr().err
    assert not (data / name).exists()


@pytest.mark.parametrize("command, name", [("export", "export.csv"), ("monthly", "ratings_monthly.parquet")])
def test_files_go_into_the_build_they_came_from(run_agencies, tmp_path, monkeypatch, command, name):
    out = run_agencies(moodys=[bond(action(), cusip="TEST00011")])
    (tmp_path / "data/output").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    assert main([command, "--from-build", str(out)]) == 0
    assert (out / name).exists() and not (tmp_path / "data/output" / name).exists()
