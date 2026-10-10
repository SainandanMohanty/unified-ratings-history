import datetime as dt

import pytest
from builders import action, bond, company, document, issuer

from ratings_history.parse import BadFile, parse_file


def test_reads_bond_with_its_actions():
    doc = document(issuer(bond(action("Baa1", "2020-01-02", "NW", rtt="Long-Term Debt Rating"),
                               action("Baa2", "2021-03-04", "DG"),
                               cusip="TEST00011", ini="999", coupon="0.05",
                               maturity="2030-01-01", par="25.5", currency="EUR")))
    b, = parse_file(doc).bonds
    assert (b.issuer, b.sector, b.name) == ("Example Corp", "Corporate", "Test Note")
    assert (b.cusip, b.agency_id, b.id_scheme) == ("TEST00011", "999", "NRSRO")
    assert (b.coupon, b.maturity, b.par, b.currency) == (0.05, dt.date(2030, 1, 1), 25.5, "EUR")
    assert [(a.rating, a.date, a.action) for a in b.actions] == [
        ("Baa1", dt.date(2020, 1, 2), "NW"), ("Baa2", dt.date(2021, 3, 4), "DG")]
    assert b.actions[0].issuer_paid is True


def test_identifies_agency_and_file_date():
    for agency in ("moodys", "sp", "fitch"):
        r = parse_file(document(issuer(bond(action())), agency=agency))
        assert (r.agency, r.file_date) == (agency, dt.date(2026, 10, 1))


def test_reads_outlook_watch_and_subtype_when_given():
    a = parse_file(document(issuer(bond(action(
        wst="WatchNeg", rol="Stable", oan="Affirmation", rst="Local Currency LT"))))).bonds[0].actions[0]
    assert (a.watch, a.outlook, a.note, a.subtype) == ("WatchNeg", "Stable", "Affirmation", "Local Currency LT")


def test_empty_and_absent_fields_are_none():
    a = parse_file(document(issuer(bond(action(rac=None, wst="", rol=""))))).bonds[0].actions[0]
    assert (a.action, a.watch, a.outlook, a.subtype) == (None, None, None, None)


def test_skips_company_records_and_counts_them():
    r = parse_file(document(company(action(box="ORD"))))
    assert (r.bonds, r.company_records) == ([], 1)


def test_keeps_issuers_apart_in_a_file_with_several():
    r = parse_file(document(issuer(bond(action()), name="One"), issuer(bond(action()), name="Two", sector="CLO")))
    assert [(b.issuer, b.sector) for b in r.bonds] == [("One", "Corporate"), ("Two", "CLO")]


def test_later_issuer_does_not_inherit_a_missing_field():
    r = parse_file(document(issuer(bond(action()), lei="LEI1"), issuer(bond(action()), name="Two")))
    assert [b.lei for b in r.bonds] == ["LEI1", None]


def test_drops_exact_duplicate_actions_and_counts_them():
    r = parse_file(document(issuer(bond(action("A"), action("A"), action("A", rt="Other")))))
    assert (len(r.bonds[0].actions), r.duplicates, r.actions_read) == (2, 1, 3)


def test_trims_quotes_and_spaces_around_names():
    b, = parse_file(document(issuer(bond(action(), name='"A bond"'), name='"Bank "', sector="US Public "))).bonds
    assert (b.name, b.issuer, b.sector) == ("A bond", "Bank", "US Public")


def test_impossible_date_becomes_none_and_is_counted():
    r = parse_file(document(issuer(bond(action(rad="2020-02-31")))))
    assert (r.bonds[0].actions[0].date, r.bad_dates) == (None, 1)


@pytest.mark.parametrize("data", [
    b"<not xml", b"", b"<a/>",
    document(issuer(bond(action())), prolog='<!DOCTYPE x [<!ENTITY e "boom">]>'),
    document(issuer(bond(action()))).decode().replace("UTF-8", "UTF-16").encode("utf-16"),
])
def test_refuses_broken_unknown_or_unsafe_files(data):
    with pytest.raises(BadFile):
        parse_file(data)
