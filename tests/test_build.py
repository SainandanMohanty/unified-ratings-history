import csv
import json

import duckdb
import pytest
from builders import action, bond, company, document, issuer, write_zip

from ratings_history.build import build

C1, C2, C3 = "TEST00011", "TEST00022", "TEST00033"


def rows(out, table, order="ALL", cols="*"):
    r = duckdb.sql(f"SELECT {cols} FROM '{out}/{table}.parquet' ORDER BY {order}")
    return [dict(zip(r.columns, x)) for x in r.fetchall()]


@pytest.fixture
def run(tmp_path):
    def go(moodys=(), sp=(), fitch=(), names=None, **kw):
        for agency, docs in (("moodys", moodys), ("sp", sp), ("fitch", fitch)):
            if docs:
                write_zip(tmp_path / "raw" / f"{agency}.zip", *(document(d, agency=agency) for d in docs),
                          names=names if agency == "fitch" else None)
        return tmp_path / "out", build(tmp_path / "raw", tmp_path / "out", workers=1, **kw)
    return go


def test_same_cusip_becomes_one_bond_across_agencies(run):
    out, report = run([issuer(bond(action("A2"), cusip=C1), name="Moody Name")],
                      [issuer(bond(action("A"), cusip=C1), name="SP Name")],
                      [issuer(bond(action("A-"), cusip=C1), name="Fitch Name")])
    b, = rows(out, "bonds")
    assert (b["issuer"], b["agencies"], b["agency_count"]) == ("Moody Name", "fitch,moodys,sp", 3)
    assert {a["bond_id"] for a in rows(out, "rating_actions")} == {b["bond_id"]}
    assert report["matched"] == {"moodys+sp": 1, "fitch+moodys": 1, "fitch+sp": 1, "all_three": 1}


def test_details_come_from_whichever_agency_has_them(run):
    out, _ = run([issuer(bond(action(), cusip=C1, coupon="0.05", maturity="2030-01-01", par="10", name="M"))],
                 [issuer(bond(action(), cusip=C1, name="S"))])
    b, = rows(out, "bonds")
    assert (b["name"], b["coupon"], str(b["maturity"]), b["par_value"], b["currency"]) == ("M", 0.05, "2030-01-01", 10, "USD")


def test_missing_or_malformed_cusips_never_match(run):
    out, _ = run([issuer(bond(action(), ini="1"), bond(action(), cusip="SHORT1", ini="2"))],
                 [issuer(bond(action(), ini="1"), bond(action(), cusip="SHORT1", ini="2"))])
    assert [b["agency_count"] for b in rows(out, "bonds")] == [1, 1, 1, 1]


def test_actions_keep_published_rating_beside_the_cleaned_one(run):
    out, _ = run(sp=[issuer(bond(action("AA (sf)", rac=None, rol="Stable", rst="Local Currency LT"), cusip=C1))])
    a, = rows(out, "rating_actions")
    assert (a["agency"], a["rating_published"], a["rating"], a["rating_rank"], a["rating_scale"]) == (
        "sp", "AA (sf)", "AA", 3, "global")
    assert (a["action"], a["outlook"], a["term"], str(a["date"])) == (None, "Stable", "long", "2020-01-02")


def test_bonds_carry_their_cusip_and_malformed_ones_are_blank(run):
    out, _ = run([issuer(bond(action(), cusip=C1, name="a"), bond(action(), cusip="SHORT1", name="b"), bond(action(), name="c"))])
    assert {b["name"]: b["cusip"] for b in rows(out, "bonds")} == {"a": C1, "b": None, "c": None}


def test_names_notes_and_agency_ids_are_kept_as_published(run):
    out, _ = run(fitch=[issuer(bond(action(oan=f"was {C2}"), cusip=C1, name=f"Note {C1}"),
                               bond(action(), ini=f"US{C3}7", scheme="ISIN", name="z"))])
    assert [b["name"] for b in rows(out, "bonds", "name")] == [f"Note {C1}", "z"]
    acts = rows(out, "rating_actions")
    assert {a["agency_instrument_id"] for a in acts} == {None, f"US{C3}7"}
    assert {a["note"] for a in acts} == {f"was {C2}", None}


def test_compare_shows_latest_rating_and_gap(run):
    out, _ = run([issuer(bond(action("Baa1", "2020-01-01"), action("Baa3", "2022-01-01"), cusip=C1))],
                 [issuer(bond(action("BB", "2021-01-01"), cusip=C1))])
    c, = rows(out, "ratings_compare")
    assert (c["moodys_rating"], c["sp_rating"], c["fitch_status"], c["notch_gap"]) == ("Baa3", "BB", None, 2)
    assert (str(c["moodys_date"]), c["moodys_status"]) == ("2022-01-01", "rated")


def test_compare_prefers_underlying_and_never_uses_enhanced(run):
    out, _ = run([issuer(bond(action("Aaa", rt="LT SR GO INSURED"), cusip=C1),
                         bond(action("Aaa", rt="LT SR GO INSURED"), action("A1", rt="LT SR GO UNDERLYING"), cusip=C2))],
                 [issuer(bond(action("AAA", rst="Local Currency LT"), cusip=C1),
                         bond(action("AAA", rst="Local Currency LT"),
                              action("A", rst="S&amp;P Published Underlying Rating"), cusip=C2))])
    got = sorted((c["moodys_rating"] or "", c["sp_rating"], c["notch_gap"]) for c in rows(out, "ratings_compare"))
    assert got == [("", "AAA", None), ("A1", "A", 1)]


def test_compare_blanks_conflicting_and_withdrawn_ratings(run):
    out, report = run([issuer(bond(action("A1"), action("A3"), cusip=C1),
                               bond(action("A1", "2020-01-01"), action("WR", "2021-01-01", "WO"), cusip=C2))],
                      [issuer(bond(action("A"), cusip=C1), bond(action("A"), cusip=C2))])
    got = sorted((c["moodys_status"], c["moodys_rating"], c["notch_gap"]) for c in rows(out, "ratings_compare"))
    assert got == [("ambiguous", None, None), ("withdrawn", None, None)]
    assert report["compare_ambiguous"] == {"moodys": 1, "sp": 0, "fitch": 0}


def test_compare_ignores_short_term_and_preliminary(run):
    out, _ = run([issuer(bond(action("(P)A1", "2023-01-01"), action("P-1", "2023-01-01"), action("A2", "2020-01-01"), cusip=C1))],
                 [issuer(bond(action("A"), cusip=C1))])
    c, = rows(out, "ratings_compare")
    assert c["moodys_rating"] == "A2"


def test_report_counts_what_was_read_skipped_and_unknown(run):
    _, report = run([issuer(bond(action("A1"), action("A1"), action("Zz"), cusip=C1))],
                    sp=[issuer(bond(action("A"))), company(action(box="ORD"))])
    m, s = report["agencies"]["moodys"], report["agencies"]["sp"]
    assert (m["actions_read"], m["duplicates_dropped"], m["actions_written"]) == (3, 1, 2)
    assert m["unrecognised_ratings"] == {"Zz": 1}
    assert (s["company_records_skipped"], s["bonds_without_cusip"]) == (1, 1)


def test_broken_file_is_counted_and_the_rest_still_built(tmp_path):
    write_zip(tmp_path / "raw/m.zip", document(issuer(bond(action()))), b"<broken")
    report = build(tmp_path / "raw", tmp_path / "out", workers=1)
    assert (report["agencies"]["moodys"]["files_unreadable"], report["agencies"]["moodys"]["bonds"]) == (1, 1)


def test_csv_matches_parquet_and_can_be_skipped(run, tmp_path):
    out, _ = run([issuer(bond(action(), action("A3"), cusip=C1, name='Odd, "quoted" name'))])
    with open(out / "bonds.csv", newline="") as f:
        assert next(csv.DictReader(f))["name"] == 'Odd, "quoted" name'
    build(tmp_path / "raw", tmp_path / "out2", workers=1, csv=False)
    assert not list((tmp_path / "out2").glob("*.csv"))


def test_parallel_run_gives_the_same_result(tmp_path):
    for agency in ("moodys", "sp"):
        write_zip(tmp_path / f"raw/{agency}.zip", *(document(issuer(bond(action(), cusip=f"TEST{n:05d}"), name=f"Co {n}"),
                                                            agency=agency) for n in range(30)))
    build(tmp_path / "raw", tmp_path / "a", workers=1)
    build(tmp_path / "raw", tmp_path / "b", workers=3, task_bytes=2000)
    assert rows(tmp_path / "a", "rating_actions") == rows(tmp_path / "b", "rating_actions")
    assert len(rows(tmp_path / "a", "bonds")) == 30


def test_leaves_no_working_files_behind(run):
    out, _ = run([issuer(bond(action(), cusip=C1))])
    assert sorted(p.name for p in out.iterdir()) == [
        "bonds.csv", "bonds.parquet", "rating_actions.csv", "rating_actions.parquet",
        "rating_periods.csv", "rating_periods.parquet",
        "ratings_compare.csv", "ratings_compare.parquet", "run_report.json"]


def test_compare_flags_gaps_between_different_kinds_of_rating(run):
    underlying, unstated = "LT SR GO UNDERLYING", "Municipal Debt"
    out, _ = run([issuer(bond(action("Baa1", rt=underlying), cusip=C1), bond(action("A1", rt=underlying), cusip=C2),
                         bond(action("A1", rt=underlying), cusip=C3))],
                 [issuer(bond(action("AA", rt=unstated), cusip=C1),
                         bond(action("A", rt=unstated, rst="S&amp;P Published Underlying Rating"), cusip=C2),
                         bond(action("NR", rt=unstated), cusip=C3))])
    got = [(c["moodys_basis"], c["sp_basis"], c["notch_gap"], c["same_basis"]) for c in rows(out, "ratings_compare")]
    assert sorted(got, key=str) == sorted([("underlying", "not_stated", 5, False), ("underlying", "underlying", 1, True),
                                           ("underlying", "not_stated", None, None)], key=str)


def test_actions_flag_ratings_in_or_near_default(run):
    out, _ = run([issuer(bond(action("Caa3", "2020-01-01"), action("Ca", "2021-01-01"), action("C", "2022-01-01"),
                              action("WR", "2023-01-01"), cusip=C1))])
    assert [a["in_or_near_default"] for a in rows(out, "rating_actions", "date")] == [False, True, True, None]


def test_compare_flags_bonds_every_agency_puts_in_or_near_default(run):
    out, _ = run([issuer(bond(action("Ca"), cusip=C1, name="1"), bond(action("Caa1"), cusip=C2, name="2"),
                         bond(action("WR"), cusip=C3, name="3"))],
                 [issuer(bond(action("D"), cusip=C1), bond(action("D"), cusip=C2), bond(action("NR"), cusip=C3))])
    got = {c["name"]: (c["notch_gap"], c["in_or_near_default"]) for c in rows(out, "ratings_compare")}
    assert got == {"1": (2, True), "2": (5, False), "3": (None, None)}


def test_matching_can_use_disk_inside_the_working_folder(tmp_path, monkeypatch):
    # Large inputs run out of memory on DuckDB 1.x unless matching has somewhere to spill.
    from ratings_history import build as module
    seen = []

    def watch(instruments, spill=None):
        seen.append(spill)
        return match_bonds(instruments, spill=spill)

    match_bonds = module.match_bonds
    monkeypatch.setattr(module, "match_bonds", watch)
    write_zip(tmp_path / "raw" / "m.zip", document(issuer(bond(action()))))
    module.build(tmp_path / "raw", tmp_path / "out", workers=1)
    assert seen[0] is not None and seen[0].is_relative_to(tmp_path / "out")
    assert not [p for p in (tmp_path / "out").iterdir() if p.name.startswith(".working-")]
