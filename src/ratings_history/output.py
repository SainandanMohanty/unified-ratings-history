"""Write the finished tables."""
import os

LABELS = ("moodys", "sp", "fitch")
NEAR_DEFAULT = 20  # Ca / CC and below. The agencies label default differently, so gaps down here mean little.

ACTIONS_SQL = f"""
SELECT l.bond_id, p.agency, l.agency_id AS agency_instrument_id, p.date, p.rating_published, p.rating,
       p.rating_rank, p.rating_rank >= {NEAR_DEFAULT} AS in_or_near_default, p.rating_scale, p.action, p.rating_type, p.rating_subtype, p.term, p.enhancement,
       p.outlook, p.watch, p.note, p.issuer_paid, p.file_date
FROM parts p JOIN links l USING (ikey) ORDER BY l.bond_id, p.agency, p.date, p.ikey, p.seq"""

# Latest published long-term rating per agency. Insured/guaranteed ratings are left out, and an explicitly
# underlying rating wins over one that does not say. Anything that conflicts is marked, not guessed.
LATEST_SQL = """
CREATE TABLE latest AS
WITH usable AS (
    SELECT a.* FROM actions a JOIN bonds b USING (bond_id)
    WHERE b.agency_count > 1 AND a.term = 'long' AND a.date IS NOT NULL
      AND a.rating_scale NOT IN ('national', 'preliminary', 'special') AND a.enhancement IS DISTINCT FROM 'enhanced'),
chosen AS (
    SELECT * FROM usable
    QUALIFY enhancement = 'underlying' OR NOT coalesce(bool_or(enhancement = 'underlying') OVER (PARTITION BY bond_id, agency), false)),
newest AS (
    SELECT *, rating_scale = 'withdrawn' AS gone FROM chosen
    QUALIFY date = max(date) OVER (PARTITION BY bond_id, agency, rating_type, rating_subtype)),
series AS (
    SELECT *, bool_or(gone) OVER w AND NOT bool_and(gone) OVER w AS mixed FROM newest
    WINDOW w AS (PARTITION BY bond_id, agency, rating_type, rating_subtype)),
summed AS (
    SELECT bond_id, agency, bool_or(mixed) AS mixed, count(DISTINCT rating) FILTER (NOT gone) AS live,
           any_value(rating) FILTER (NOT gone) AS rating, any_value(rating_rank) FILTER (NOT gone) AS rank,
           max(date) FILTER (NOT gone) AS live_date, max(date) AS any_date,
           coalesce(any_value(enhancement), 'not_stated') AS basis
    FROM series GROUP BY ALL)
SELECT bond_id, agency,
       CASE WHEN mixed OR live > 1 THEN 'ambiguous' WHEN live = 0 THEN 'withdrawn'
            WHEN rank IS NULL THEN 'unranked' ELSE 'rated' END AS status,
       CASE WHEN live = 1 AND NOT mixed THEN rating END AS rating,
       CASE WHEN live = 1 AND NOT mixed THEN rank END AS rank,
       coalesce(live_date, any_date) AS date, basis
FROM summed"""


def compare_sql():
    cols = ", ".join(f"{a}.rating AS {a}_rating, {a}.rank AS {a}_rank, {a}.date AS {a}_date, {a}.status AS {a}_status, {a}.basis AS {a}_basis"
                     for a in LABELS)
    joins = " ".join(f"LEFT JOIN latest {a} ON {a}.bond_id = b.bond_id AND {a}.agency = '{a}'" for a in LABELS)
    ranks = ", ".join(f"{a}.rank" for a in LABELS)
    ranked = f"list_filter([{ranks}], lambda x: x IS NOT NULL)"
    # An insured bond can look far better rated by an agency that does not say its rating relies on the insurance.
    bases = ", ".join(f"CASE WHEN {a}.rank IS NOT NULL THEN {a}.basis END" for a in LABELS)
    return f"""SELECT b.bond_id, b.issuer, b.name, b.sector, b.maturity, {cols},
        CASE WHEN len({ranked}) > 1 THEN greatest({ranks}) - least({ranks}) END AS notch_gap,
        CASE WHEN len({ranked}) > 1 THEN list_unique([{bases}]) = 1 END AS same_basis,
        least({ranks}) >= {NEAR_DEFAULT} AS in_or_near_default
        FROM bonds b {joins} WHERE b.agency_count > 1 ORDER BY b.bond_id"""


def quoted(path):
    return "'" + str(path).replace("'", "''") + "'"


def write_tables(con, work, csv):
    con.execute(f"COPY bonds TO {quoted(work / 'bonds.parquet')} (FORMAT parquet, COMPRESSION zstd)")
    con.execute(f"COPY ({ACTIONS_SQL}) TO {quoted(work / 'rating_actions.parquet')} (FORMAT parquet, COMPRESSION zstd)")
    con.execute(f"CREATE VIEW actions AS SELECT * FROM {quoted(work / 'rating_actions.parquet')}")
    con.execute(LATEST_SQL)
    con.execute(f"COPY ({compare_sql()}) TO {quoted(work / 'ratings_compare.parquet')} (FORMAT parquet, COMPRESSION zstd)")
    if csv:
        for t in ("bonds", "rating_actions", "ratings_compare"):
            con.execute(f"COPY (SELECT * FROM {quoted(work / (t + '.parquet'))}) TO {quoted(work / (t + '.csv'))} (HEADER)")


def publish(work, out):
    """Move finished files into place, so a failed run never leaves half-written tables."""
    for p in work.iterdir():
        if p.is_file():
            os.replace(p, out / p.name)
