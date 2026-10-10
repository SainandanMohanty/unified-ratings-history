import pytest

from ratings_history.normalize import clean_rating, enhancement, term


@pytest.mark.parametrize("raw,agency,clean,rank,scale", [
    ("Aaa", "moodys", "Aaa", 1, "global"), ("Baa3", "moodys", "Baa3", 10, "global"),
    ("Caa3", "moodys", "Caa3", 19, "global"), ("C", "moodys", "C", 21, "global"),
    ("AAA", "sp", "AAA", 1, "global"), ("BBB-", "fitch", "BBB-", 10, "global"),
    ("CC", "fitch", "CC", 20, "global"), ("C", "sp", "C", 21, "global"),
    ("CCC", "fitch", "CCC", 18, "global"),
    ("D", "sp", "D", 22, "global"), ("RD", "fitch", "RD", 22, "global"), ("SD", "sp", "SD", 22, "global"),
    ("AA (sf)", "sp", "AA", 3, "global"),
    ("AAA/A-1+", "sp", "AAA", 1, "global"), ("AA+ (sf)/A-1 (sf)", "sp", "AA+", 2, "global"),
    ("AA/NR", "sp", "AA", 3, "global"),
    ("NR", "sp", None, None, "withdrawn"), ("NR/NR", "sp", None, None, "withdrawn"),
    ("WR", "moodys", None, None, "withdrawn"), ("WD", "fitch", None, None, "withdrawn"),
    ("PIF", "fitch", None, None, "withdrawn"),
    ("(P)Baa3", "moodys", "Baa3", None, "preliminary"), ("BBprelim", "sp", "BB", None, "preliminary"),
    ("AA+pre", "fitch", "AA+", None, "preliminary"), ("NRprelim", "sp", None, None, "withdrawn"),
    ("Aa2.mx", "moodys", "Aa2.mx", None, "national"), ("twAA-", "sp", "twAA-", None, "national"),
    ("P-1", "moodys", "P-1", None, "short_term"), ("VMIG 1", "moodys", "VMIG 1", None, "short_term"),
    ("A-1+", "sp", "A-1+", None, "short_term"), ("SP-1+", "sp", "SP-1+", None, "short_term"),
    ("F1+", "fitch", "F1+", None, "short_term"), ("F1+/F1", "fitch", "F1+/F1", None, "short_term"),
    ("Ap", "sp", "Ap", None, "special"), ("BBB(xgs)", "fitch", "BBB(xgs)", None, "special"),
    ("#Aaa", "moodys", "#Aaa", None, "unrecognised"), ("Aa", "moodys", "Aa", None, "unrecognised"),
    ("Baa1", "sp", "Baa1", None, "unrecognised"), (None, "sp", None, None, "unrecognised"),
])
def test_clean_rating(raw, agency, clean, rank, scale):
    assert clean_rating(raw, agency, None) == (clean, rank, scale)


@pytest.mark.parametrize("subtype,scale", [
    ("Canada National Scale Preferred Share", "national"), ("ASEAN Regional Scale LT", "national"),
    ("Local Currency Preliminary LT", "preliminary"), ("Local Currency LT", "global")])
def test_sp_subtype_can_rule_out_the_global_scale(subtype, scale):
    clean, rank, got = clean_rating("BBB", "sp", subtype)
    assert got == scale and (rank is None) == (scale != "global")


@pytest.mark.parametrize("rating_type,subtype,expected", [
    ("LT SR GO UNDERLYING", None, "underlying"), ("LT SR Annual Appropriation Obligation Underlying", None, "underlying"),
    ("LT SR GO INSURED", None, "enhanced"), ("LT IRB/PC Enhanced", None, "enhanced"),
    ("Unenhanced Long Term Rating", None, "underlying"), ("Enhanced Long Term Rating", None, "enhanced"),
    ("Municipal Debt", "S&P Published Underlying Rating", "underlying"),
    ("Municipal Debt", "Local Currency LT", None), ("Senior Unsecured", None, None)])
def test_enhancement(rating_type, subtype, expected):
    assert enhancement(rating_type, subtype) == expected


@pytest.mark.parametrize("scale,rating_type,subtype,term_text,expected", [
    ("short_term", "Senior Unsecured", None, None, "short"),
    ("withdrawn", "Senior Unsecured", None, "Short-Term Debt Rating", "short"),
    ("withdrawn", "Short Term Rating", None, None, "short"),
    ("withdrawn", "Commercial Paper", "Local Currency LT", None, "short"),
    ("withdrawn", "Senior Unsecured", "Local Currency ST", None, "short"),
    ("withdrawn", "ST SR BAN UNDERLYING", None, None, "short"),
    ("withdrawn", "Senior Unsecured", "Local Currency LT", None, "long"),
    ("global", "Commercial Paper", None, None, "long")])
def test_term(scale, rating_type, subtype, term_text, expected):
    assert term(scale, rating_type, subtype, term_text) == expected
