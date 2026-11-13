"""Group bonds by company, even when the agencies spell its name differently.

LEIs and CUSIP prefixes identify companies well, but not municipal or structured issuers: there, one prefix or LEI
can stand for a conduit, trustee or sponsor behind many unrelated deals. Those are grouped by name only."""

SECTORS = ("Corporate", "Financial", "Insurance", "Sovereign", "INT Public")
MOST_NAMES = 3  # a CUSIP prefix with more names than this is probably shared

# Spelling only. The legal form stays, so "Acme Inc." and "Acme LLC" are different companies.
WORDS = {"CORPORATION": "CORP", "INCORPORATED": "INC", "COMPANY": "CO", "COMPANIES": "COS", "LIMITED": "LTD", "AND": "&"}


def clean_name_sql(name):
    s = f"replace(upper(strip_accents({name})), '(THE)', ' ')"
    s = rf"regexp_replace({s}, '[.''’]', '', 'g')"
    s = rf"' ' || regexp_replace({s}, '[^\pL\pN&]+', '  ', 'g') || ' '"  # doubled, so neighbouring words both match below
    for long, short in WORDS.items():
        s = f"replace({s}, ' {long} ', ' {short} ')"
    return rf"regexp_replace(trim(regexp_replace({s}, ' +', ' ', 'g')), '^THE ', '')"


# Best evidence first. Each step uses a clue only if it points to one company, and links are never chained.
# Separate steps, because DuckDB plans them badly as one query (30 seconds instead of 1).
STEPS = (
    f"""CREATE TEMP TABLE names AS SELECT issuer, coalesce(nullif({clean_name_sql('issuer')}, ''), issuer) AS clean
        FROM (SELECT DISTINCT issuer FROM bonds)""",
    f"""CREATE TEMP TABLE known AS
        SELECT b.bond_id, b.issuer, n.clean, coalesce(b.sector IN {SECTORS}, false) AS is_company, b.issuer_lei AS lei, left(b.cusip, 6) AS prefix
        FROM bonds b LEFT JOIN names n USING (issuer)""",
    f"""CREATE TEMP TABLE prefixes AS SELECT prefix, any_value(lei) AS lei, mode(clean ORDER BY clean) AS clean
        FROM known WHERE prefix IS NOT NULL GROUP BY prefix
        HAVING bool_and(is_company) AND count(DISTINCT clean) <= {MOST_NAMES} AND count(DISTINCT lei) <= 1""",
    """CREATE TEMP TABLE by_name AS SELECT clean, any_value(lei) AS lei FROM known WHERE is_company AND lei IS NOT NULL
        GROUP BY clean HAVING count(DISTINCT lei) = 1""",
    """CREATE TEMP TABLE linked AS
        SELECT k.bond_id, k.issuer,
               CASE WHEN is_company THEN coalesce(k.lei, p.lei, n.lei, pn.lei, p.clean, k.clean) ELSE k.clean END AS company_id,
               CASE WHEN NOT is_company THEN 'name' WHEN k.lei IS NOT NULL THEN 'lei' WHEN p.lei IS NOT NULL THEN 'cusip'
                    WHEN n.lei IS NOT NULL THEN 'name' WHEN p.clean <> k.clean THEN 'cusip' ELSE 'name' END AS company_basis
        FROM known k LEFT JOIN prefixes p USING (prefix) LEFT JOIN by_name n ON n.clean = k.clean LEFT JOIN by_name pn ON pn.clean = p.clean""",
    """CREATE TABLE companies AS
        WITH titles AS (
            SELECT company_id, arg_max(issuer, (n, issuer)) AS company
            FROM (SELECT company_id, issuer, count(*) AS n FROM linked WHERE issuer IS NOT NULL GROUP BY ALL) GROUP BY company_id)
        SELECT bond_id, company_id, company, CASE WHEN company_id IS NOT NULL THEN company_basis END AS company_basis
        FROM linked LEFT JOIN titles USING (company_id)""",
    *(f"DROP TABLE {t}" for t in ("names", "known", "prefixes", "by_name", "linked")))


def group_companies(con):
    """Create `companies`, with a row for every row of `bonds`."""
    for step in STEPS:
        con.execute(step)
