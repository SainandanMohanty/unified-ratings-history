import pytest
from builders import action, bond, document, issuer, write_zip

from ratings_history.sources import SourceProblem, find_zips

DOC = {a: document(issuer(bond(action())), agency=a) for a in ("moodys", "sp", "fitch")}


def test_identifies_agency_from_contents_not_folder(tmp_path):
    write_zip(tmp_path / "anything" / "one.zip", DOC["sp"])
    write_zip(tmp_path / "two.zip", DOC["fitch"])
    assert sorted((s.path.name, s.agency) for s in find_zips(tmp_path)) == [("one.zip", "sp"), ("two.zip", "fitch")]


def test_two_editions_of_the_same_download_are_refused(tmp_path):
    write_zip(tmp_path / "SP-Corporate-2026-09-01.zip", DOC["sp"])
    write_zip(tmp_path / "SP-Corporate-2026-10-01.zip", DOC["sp"])
    with pytest.raises(SourceProblem, match="SP-Corporate"):
        find_zips(tmp_path)


def test_zip_that_is_not_a_ratings_download_is_refused(tmp_path):
    write_zip(tmp_path / "other.zip", b"hello")
    with pytest.raises(SourceProblem, match="other.zip"):
        find_zips(tmp_path)


def test_damaged_zip_is_refused(tmp_path):
    (tmp_path / "bad.zip").write_bytes(b"not a zip")
    with pytest.raises(SourceProblem, match="bad.zip"):
        find_zips(tmp_path)
