import duckdb
import pytest
from builders import action, bond, document, issuer, write_zip

from ratings_history.build import build

L1, L2 = "LEI00000000000000001", "LEI00000000000000002"


@pytest.fixture
def companies(tmp_path):
    """Build one bond per (issuer name, CUSIP, LEI, sector) and return {bond name: (company_id, company_basis)}."""
    def go(*entries):
        write_zip(tmp_path / "raw/m.zip", document(*(
            issuer(bond(action(), cusip=cusip, name=str(n)), name=name, lei=lei, sector=sector)
            for n, (name, cusip, lei, sector) in enumerate(entries))))
        build(tmp_path / "raw", tmp_path / "out", workers=1, csv=False)
        found = duckdb.sql(f"SELECT name, company_id, company_basis FROM '{tmp_path}/out/bonds.parquet' ORDER BY name::INT").fetchall()
        return [f[1:] for f in found]
    return go


def test_spelling_differences_are_one_company_but_legal_forms_are_not(companies):
    got = companies(("Acme Corp.", None, None, "Corporate"), ("The ACME Corporation", None, None, "Corporate"),
                    ("Acmé Corp", None, None, "Corporate"), ("Acme LLC", None, None, "Corporate"), ("Smith and Company, S.A.", None, None, "Corporate"))
    assert [g[0] for g in got] == ["ACME CORP"] * 3 + ["ACME LLC", "SMITH & CO SA"]


def test_company_ids_and_cusip_prefixes_link_different_names(companies):
    got = companies(("Old Name Inc", "AAAAAA111", L1, "Corporate"), ("New Name Inc", "BBBBBB111", L1, "Corporate"),
                    ("Third Name Inc", "AAAAAA222", None, "Corporate"), ("New Name, Inc.", None, None, "Financial"))
    assert got == [(L1, "lei"), (L1, "lei"), (L1, "cusip"), (L1, "name")]


def test_a_clue_pointing_to_two_companies_is_not_used(companies):
    got = companies(("One Inc", "AAAAAA111", L1, "Corporate"), ("Two Inc", "AAAAAA222", L2, "Corporate"),
                    ("Three Inc", "AAAAAA333", None, "Corporate"))
    assert [g[0] for g in got] == [L1, L2, "THREE INC"]


def test_municipal_and_structured_issuers_are_grouped_by_name_only(companies):
    got = companies(("Town A", "AAAAAA111", L1, "US Public"), ("Town B", "AAAAAA222", L1, "US Public"),
                    ("Power Co", "AAAAAA333", None, "Corporate"), ("Trust 1", "BBBBBB111", L1, "RMBS"))
    assert got == [("TOWN A", "name"), ("TOWN B", "name"), ("POWER CO", "name"), ("TRUST 1", "name")]
