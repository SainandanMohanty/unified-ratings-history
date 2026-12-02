"""Write the finished tables."""
import datetime as dt
import json
import os

from .companies import group_companies
from .sources import NAMES, SourceProblem

LABELS = ("moodys", "sp", "fitch")
LOWEST_INVESTMENT_GRADE = 10  # Baa3 / BBB-
NEAR_DEFAULT = 20  # Ca / CC and below. The agencies label default differently, so gaps down here mean little.

ACTIONS_SQL = f"""
SELECT l.bond_id, p.agency, l.agency_id AS agency_instrument_id, p.date, p.rating_published, p.rating,
       p.rating_rank, p.rating_rank >= {NEAR_DEFAULT} AS in_or_near_default, p.rating_scale, p.action, p.rating_type, p.rating_subtype, p.term, p.enhancement,
       p.outlook, p.watch, p.note, p.issuer_paid, p.file_date
FROM parts p JOIN links l USING (ikey) ORDER BY l.bond_id, p.agency, p.date, p.ikey, p.seq"""

# The ratings that count towards a bond's rating history. Insured/guaranteed ratings are left out, and explicitly
# underlying ratings win over ones that do not say.
CHOSEN_SQL = """
CREATE VIEW chosen AS
WITH usable AS (
    SELECT * FROM actions
    WHERE term = 'long' AND date IS NOT NULL
      AND rating_scale NOT IN ('national', 'preliminary', 'special') AND enhancement IS DISTINCT FROM 'enhanced')
SELECT *, rating_scale = 'withdrawn' AS gone FROM usable
QUALIFY enhancement = 'underlying' OR NOT coalesce(bool_or(enhancement = 'underlying') OVER (PARTITION BY bond_id, agency), false)"""

# Latest published long-term rating per agency. Anything that conflicts is marked, not guessed.
LATEST_SQL = """
CREATE TABLE latest AS
WITH newest AS (
    SELECT c.* FROM chosen c JOIN bonds b USING (bond_id) WHERE b.agency_count > 1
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

# The same rules as `latest`, applied on every date something changed. An agency can rate a bond under several
# headings (rating_type, rating_subtype); each keeps its last value until it changes, and they are combined per day.
PERIODS_SQL = """
CREATE TABLE periods AS
WITH states AS (
    SELECT bond_id, agency, rating_type, rating_subtype, date, bool_or(gone) AND NOT bool_and(gone) AS mixed,
           min(rating) FILTER (NOT gone) AS low, max(rating) FILTER (NOT gone) AS high,
           max(rating_rank) FILTER (NOT gone) AS rank, coalesce(any_value(enhancement), 'not_stated') AS basis
    FROM chosen GROUP BY ALL),
spans AS (
    SELECT *, lead(date) OVER (PARTITION BY bond_id, agency, rating_type, rating_subtype ORDER BY date) AS until FROM states),
days AS (SELECT DISTINCT bond_id, agency, date FROM states),
summed AS (
    SELECT d.bond_id, d.agency, d.date, bool_or(mixed) OR coalesce(min(low) <> max(high), false) AS conflict,
           min(low) AS rating, max(rank) AS rank, any_value(basis) AS basis
    FROM days d JOIN spans s ON s.bond_id = d.bond_id AND s.agency = d.agency
         AND s.date <= d.date AND (s.until IS NULL OR d.date < s.until)
    GROUP BY ALL),
named AS (
    SELECT bond_id, agency, date, basis,
           CASE WHEN conflict THEN 'ambiguous' WHEN rating IS NULL THEN 'withdrawn' WHEN rank IS NULL THEN 'unranked' ELSE 'rated' END AS status,
           CASE WHEN NOT conflict THEN rating END AS rating, CASE WHEN NOT conflict THEN rank END AS rating_rank
    FROM summed),
changes AS (
    SELECT * FROM named WINDOW w AS (PARTITION BY bond_id, agency ORDER BY date)
    QUALIFY (lag(status) OVER w, lag(rating) OVER w) IS DISTINCT FROM (status, rating))
SELECT bond_id, agency, date AS valid_from, lead(date) OVER (PARTITION BY bond_id, agency ORDER BY date) AS valid_to,
       status, rating, rating_rank, basis
FROM changes"""


def overall_sql(ranks, bases):
    """Columns summing up several agencies: the middle of three ratings, the lower of two, or the only one."""
    ranked = f"list_sort(list_filter([{', '.join(ranks)}], lambda x: x IS NOT NULL))"
    overall = f"{ranked}[least(len({ranked}), 2)]"
    # An insured bond can look far better rated by an agency that does not say its rating relies on the insurance.
    used = ", ".join(f"CASE WHEN {r} IS NOT NULL THEN {b} END" for r, b in zip(ranks, bases))
    return f"""{overall} AS overall_rank, {ranked}[-1] AS worst_rank,
        CASE WHEN {overall} <= {LOWEST_INVESTMENT_GRADE} THEN 'IG' WHEN {overall} IS NOT NULL THEN 'HY' END AS grade,
        CASE WHEN len({ranked}) > 1 THEN list_unique([{used}]) = 1 END AS same_basis"""


def bonds_sql():
    now = ", ".join(f"any_value({c}) FILTER (agency = '{a}') AS {a}_{c}" for a in LABELS for c in ("rating_rank", "basis"))
    return f"""SELECT b.*, company_id, company, company_basis, {overall_sql([f'{a}_rating_rank' for a in LABELS], [f'{a}_basis' for a in LABELS])}
        FROM bonds b JOIN companies USING (bond_id) LEFT JOIN (SELECT bond_id, {now} FROM periods WHERE valid_to IS NULL GROUP BY bond_id) USING (bond_id)
        ORDER BY bond_id"""


def compare_sql():
    cols = ", ".join(f"{a}.rating AS {a}_rating, {a}.rank AS {a}_rank, {a}.date AS {a}_date, {a}.status AS {a}_status, {a}.basis AS {a}_basis"
                     for a in LABELS)
    joins = " ".join(f"LEFT JOIN latest {a} ON {a}.bond_id = b.bond_id AND {a}.agency = '{a}'" for a in LABELS)
    ranks = ", ".join(f"{a}.rank" for a in LABELS)
    ranked = f"list_filter([{ranks}], lambda x: x IS NOT NULL)"
    return f"""SELECT b.bond_id, b.cusip, b.issuer, b.name, b.sector, b.maturity, {cols},
        CASE WHEN len({ranked}) > 1 THEN greatest({ranks}) - least({ranks}) END AS notch_gap,
        {overall_sql([f'{a}.rank' for a in LABELS], [f'{a}.basis' for a in LABELS])},
        least({ranks}) >= {NEAR_DEFAULT} AS in_or_near_default
        FROM bonds b {joins} WHERE b.agency_count > 1 ORDER BY b.bond_id"""


def quoted(path):
    return "'" + str(path).replace("'", "''") + "'"


def side_by_side(alias):
    """Turn one row per agency into one set of columns per agency."""
    return ", ".join(f"any_value({alias}.{c}) FILTER ({alias}.agency = '{a}') AS {a}_{n}"
                     for a in LABELS for c, n in (("rating", "rating"), ("rating_rank", "rank"), ("basis", "basis")))


def file_options(file):
    name = str(file).lower()
    if name.endswith(".csv"):
        return "FORMAT csv, HEADER"
    if name.endswith(".parquet"):
        return "FORMAT parquet, COMPRESSION zstd"
    raise SourceProblem(f"Cannot write {file}. End the file name in .csv or .parquet.")


def complete_until(con, folder):
    """The first day not safely covered. Agencies may publish 12 months late, so the oldest ZIP decides."""
    actions = quoted(folder / "rating_actions.parquet")
    dates = dict(con.execute(f"SELECT agency, max(file_date) FROM {actions} GROUP BY agency").fetchall())
    # An agency can have several ZIPs of different ages. Only the report knows each one's date; older builds lack it.
    report = folder / "run_report.json"
    if report.exists():
        for agency, about in json.loads(report.read_text())["agencies"].items():
            if agency in dates and "oldest_zip_date" in about:
                dates[agency] = about["oldest_zip_date"] and dt.date.fromisoformat(about["oldest_zip_date"])
    undated = [NAMES[a] for a in LABELS if a in dates and dates[a] is None]
    if undated or not dates:
        raise SourceProblem(f"Some {' and '.join(undated)} files have no creation date, so it is not clear which months are complete."
                            if undated else f"No rating actions in {folder}.")
    oldest = min(dates.values())
    return dt.date(oldest.year - 1, oldest.month, 1)


def write_tables(con, work, csv):
    def save(name, sql):
        con.execute(f"COPY ({sql}) TO {quoted(work / (name + '.parquet'))} (FORMAT parquet, COMPRESSION zstd)")

    save("rating_actions", ACTIONS_SQL)
    con.execute(f"CREATE VIEW actions AS SELECT * FROM {quoted(work / 'rating_actions.parquet')}")
    for sql in (CHOSEN_SQL, LATEST_SQL, PERIODS_SQL):
        con.execute(sql)
    group_companies(con)
    save("bonds", bonds_sql())
    save("rating_periods", """SELECT bond_id, cusip, p.* EXCLUDE (bond_id) FROM periods p JOIN bonds USING (bond_id)
        ORDER BY bond_id, agency, valid_from""")
    save("ratings_compare", compare_sql())
    if csv:
        for t in ("bonds", "rating_actions", "rating_periods", "ratings_compare"):
            con.execute(f"COPY (SELECT * FROM {quoted(work / (t + '.parquet'))}) TO {quoted(work / (t + '.csv'))} (HEADER)")


def publish(work, out):
    """Move finished files into place, so a failed run never leaves half-written tables."""
    for p in work.iterdir():
        if p.is_file():
            os.replace(p, out / p.name)
