"""Questions answered from a finished build. Each one leaves its result in a table called `answer`."""
import contextlib
import csv
import datetime as dt
import itertools
import tempfile

import duckdb

from .output import CHOSEN_SQL, LABELS, LOWEST_INVESTMENT_GRADE, complete_until, overall_sql, quoted, side_by_side
from .sources import NAMES, SourceProblem

FIRST_YEAR = 2013  # Files generally cover ratings outstanding from June 2012, so earlier years miss bonds already gone.
GROUPS = ("AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC/C", "D", "NR")
GROUP_SQL = """CASE WHEN {r} = 1 THEN 'AAA' WHEN {r} <= 4 THEN 'AA' WHEN {r} <= 7 THEN 'A' WHEN {r} <= 10 THEN 'BBB'
    WHEN {r} <= 13 THEN 'BB' WHEN {r} <= 16 THEN 'B' WHEN {r} <= 19 THEN 'CCC' WHEN {r} <= 21 THEN 'CC/C' WHEN {r} = 22 THEN 'D' END"""

# Moves straight from one rating to another: not across a withdrawal or a spell of conflicting ratings.
MOVES_SQL = """CREATE VIEW moves AS SELECT *, CASE WHEN now > before THEN 'downgrade' ELSE 'upgrade' END AS direction FROM (
    SELECT bond_id, agency, basis, valid_from AS date, rating AS to_rating, rating_rank AS now,
           lag(rating) OVER w AS from_rating, lag(rating_rank) OVER w AS before
    FROM periods WINDOW w AS (PARTITION BY bond_id, agency ORDER BY valid_from)) WHERE now <> before"""


@contextlib.contextmanager
def opened(folder):
    with tempfile.TemporaryDirectory(prefix=".working-", dir=folder) as spill:
        con = duckdb.connect()
        try:
            con.execute(f"SET temp_directory={quoted(spill)}")
            con.execute("SET memory_limit='6GB'")
            for view, table in (("bonds", "bonds"), ("actions", "rating_actions"), ("periods", "rating_periods"), ("compare", "ratings_compare")):
                con.execute(f"CREATE VIEW {view} AS SELECT * FROM {quoted(folder / (table + '.parquet'))}")
            con.execute(MOVES_SQL)
            yield con
        finally:
            con.close()


def _filters(args):
    where, params = ["true"], {}
    if getattr(args, "issuer", None):
        where.append("contains(lower(b.issuer), lower($issuer))")
        params["issuer"] = args.issuer
    if args.sector:
        where.append("lower(b.sector) = lower($sector)")
        params["sector"] = args.sector
    return where, params


def _late(con, folder, end):
    """A warning if a question reaches past what the agencies must have published."""
    try:
        until = complete_until(con, folder)
    except SourceProblem as problem:
        return [str(problem)]
    if end and end < until:
        return []
    return [f"Agencies may publish up to 12 months late, so anything after {until - dt.timedelta(days=1)} may be incomplete or out of date."]


def _side_by_side(con, date=None):
    """Create `held`: each picked bond's ratings on a date, or the latest ones. A matured bond has none on that date."""
    when = "p.valid_from <= $day AND (p.valid_to IS NULL OR p.valid_to > $day)" if date else "p.valid_to IS NULL"
    alive = "WHERE maturity IS NULL OR maturity > $day" if date else ""
    con.execute(f"""CREATE TABLE held AS SELECT * EXCLUDE ({', '.join(f'{a}_basis' for a in LABELS)}),
            {overall_sql([f'{a}_rank' for a in LABELS], [f'{a}_basis' for a in LABELS])}
        FROM (SELECT p.bond_id, {side_by_side('p')} FROM periods p
              WHERE p.bond_id IN (SELECT bond_id FROM picked {alive}) AND p.status IN ('rated', 'unranked') AND {when} GROUP BY ALL)""",
                {"day": date} if date else {})


def show(con, folder, args):
    cusip = args.cusip.strip().upper()
    b = con.execute("""SELECT bond_id, issuer, name, sector, coupon, maturity, overall_rank, grade, same_basis
        FROM bonds WHERE cusip = ?""", [cusip]).fetchone()
    if not b:
        raise SourceProblem(f"No bond with CUSIP {cusip}.")
    con.execute("CREATE TABLE answer AS SELECT ? AS cusip, * EXCLUDE (bond_id) FROM actions WHERE bond_id = ? ORDER BY date, agency",
                [cusip, b[0]])
    if not args.file:
        coupon = "" if b[4] is None else f"{b[4]:.3%}, "
        print(f"{cusip}  {b[1]}\n{b[2]}\n{b[3]}, {coupon}matures {b[5] or 'unknown'}")
        if b[6]:
            print(f"Overall: rank {b[6]} ({b[7]})" + (", mixing insured and underlying ratings" if b[8] is False else ""))
        else:
            print("Overall: no current rating")
        print()


def issuer(con, folder, args):
    # Include the company's other names, so a renamed or differently spelled issuer is found too.
    con.execute("""CREATE TABLE picked AS SELECT * FROM bonds
        WHERE company_id IN (SELECT company_id FROM bonds WHERE contains(lower(issuer), lower(?)))""", [args.name])
    if not con.execute("SELECT count(*) FROM picked").fetchone()[0]:
        raise SourceProblem(f"No bonds from an issuer with '{args.name}' in its name.")
    _side_by_side(con)
    con.execute("""CREATE TABLE answer AS SELECT b.cusip, b.company, b.issuer, b.name, b.sector, b.coupon, b.maturity, h.* EXCLUDE (bond_id)
        FROM picked b LEFT JOIN held h USING (bond_id) ORDER BY h.overall_rank IS NULL, b.company, b.issuer, b.maturity, b.cusip""")


def _read_list(path):
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            lines = [r for r in csv.reader(f) if any(c.strip() for c in r)]
    except (OSError, UnicodeDecodeError, csv.Error) as e:
        raise SourceProblem(f"Could not read {path}: {e}") from e
    if any(sum(bool(c.strip()) for c in r) > 1 or ";" in r[0] or "\t" in r[0] for r in lines) and "cusip" not in [c.strip().lower() for c in lines[0]]:
        raise SourceProblem(f"Cannot tell which column of {path} holds the CUSIPs. Use commas between columns and a column called cusip.")
    header = [c.strip().lower() for c in lines[0]] if lines else []
    column = header.index("cusip") if "cusip" in header else 0
    cusips = [r[column].strip().upper() if len(r) > column else "" for r in lines[1 if "cusip" in header else 0:]]
    if not cusips:
        raise SourceProblem(f"No CUSIPs in {path}. Use a column called cusip, or one CUSIP per line.")
    return cusips


def lookup(con, folder, args):
    cusips = _read_list(args.list)
    con.execute("CREATE TABLE wanted AS SELECT unnest(range(len($c))) AS n, unnest($c::VARCHAR[]) AS cusip", {"c": cusips})
    con.execute("CREATE TABLE picked AS SELECT * FROM bonds WHERE cusip IN (SELECT cusip FROM wanted)")
    _side_by_side(con, args.date)
    con.execute("""CREATE TABLE answer AS SELECT w.cusip, b.bond_id IS NOT NULL AS found, b.issuer, b.name, b.sector, b.coupon, b.maturity,
        h.* EXCLUDE (bond_id) FROM wanted w LEFT JOIN picked b USING (cusip) LEFT JOIN held h USING (bond_id) ORDER BY w.n""")
    missing, = con.execute("SELECT count(*) FROM answer WHERE NOT found").fetchone()
    notes = [f"{missing:,} of {len(cusips):,} not found."] if missing else []
    return notes + (_late(con, folder, args.date) if args.date else [])


def changes(con, folder, args):
    where, params = _filters(args)
    for clause, name, value in (("date >= $first", "first", args.from_date), ("date <= $last", "last", args.to_date)):
        if value:
            where.append(clause)
            params[name] = value
    if args.crossed:
        where.append("crossed IS NOT NULL")
    limit = LOWEST_INVESTMENT_GRADE
    con.execute(f"""CREATE TABLE answer AS
        SELECT m.date, b.cusip, b.issuer, b.name, m.agency, m.direction, m.from_rating, m.to_rating, abs(now - before) AS notches,
               CASE WHEN before <= {limit} AND now > {limit} THEN 'IG to HY' WHEN before > {limit} AND now <= {limit} THEN 'HY to IG' END AS crossed
        FROM moves m JOIN bonds b USING (bond_id) WHERE {' AND '.join(where)} ORDER BY m.date, b.issuer, b.cusip, m.agency""", params)
    return _late(con, folder, args.to_date)


def splits(con, folder, args):
    where, params = _filters(args)
    con.execute(f"""CREATE TABLE answer AS SELECT b.cusip, b.issuer, b.name, b.maturity, c.moodys_rating, c.sp_rating, c.fitch_rating, c.notch_gap
        FROM compare c JOIN bonds b USING (bond_id)
        WHERE c.same_basis AND NOT c.in_or_near_default AND c.notch_gap >= $gap AND {' AND '.join(where)}
          AND (b.maturity IS NULL OR b.maturity > (SELECT max(file_date) FROM actions))
        ORDER BY c.notch_gap DESC, b.issuer, b.cusip""", params | {"gap": args.min_gap})


def stats(con, folder, args):
    where, params = _filters(args)
    last_day = complete_until(con, folder) - dt.timedelta(days=1)
    newest = last_day.year if (last_day.month, last_day.day) == (12, 31) else last_day.year - 1
    first, last = args.from_year or FIRST_YEAR, min(args.to_year or newest, newest)
    if first > last:
        raise SourceProblem(f"No complete year to measure. The last one in these files is {newest}.")
    by_company, unit = args.by == "company", {"company": "companies", "bond": "bonds"}[args.by]
    order = " ".join(f"WHEN '{g}' THEN {n}" for n, g in enumerate(GROUPS))
    con.execute(f"""CREATE TABLE answer AS
        WITH ends AS (SELECT make_date(y::INT, 12, 31) AS day, y AS year FROM range($first - 1, $last + 1) t(y)),
        held AS (
            SELECT p.bond_id, b.company_id, p.agency, e.year, p.status, {GROUP_SQL.format(r='p.rating_rank')} AS rating
            FROM periods p JOIN bonds b USING (bond_id)
            JOIN ends e ON p.valid_from <= e.day AND (p.valid_to IS NULL OR p.valid_to > e.day) AND (b.maturity IS NULL OR b.maturity > e.day)
            WHERE p.status IN ('rated', 'ambiguous') AND {' AND '.join(where)}),
        moves AS (
            SELECT s.agency, s.rating AS from_rating, coalesce(t.rating, 'NR') AS to_rating,
                   {'1 / count(*) OVER (PARTITION BY s.agency, s.year, s.company_id, s.rating)' if by_company else '1'} AS weight
            FROM held s LEFT JOIN held t ON t.bond_id = s.bond_id AND t.agency = s.agency AND t.year = s.year + 1
            WHERE s.status = 'rated' AND s.year < $last AND t.status IS DISTINCT FROM 'ambiguous'),
        counted AS (SELECT agency, from_rating, to_rating, {'round(sum(weight), 2)' if by_company else 'count(*)'} AS {unit}, sum(weight) AS total FROM moves GROUP BY ALL)
        SELECT * EXCLUDE (total), round(100.0 * total / sum(total) OVER (PARTITION BY agency, from_rating), 2)::DOUBLE AS percent
        FROM counted ORDER BY agency, CASE from_rating {order} END, CASE to_rating {order} END""", params | {"first": first, "last": last})
    counted = ("Each company counts once a year in each rating it holds, with its bonds sharing that weight." if by_company else
               "Each bond counts once a year, so large issuers weigh more than in the agencies' own studies. Try --by company.")
    return [f"Years {first} to {last}. {counted}", "NR: withdrawn, matured or no longer ranked."]


def matrices(con):
    """Yield (agency, columns, rows) with the percentages laid out as a table."""
    unit = con.execute("SELECT * FROM answer LIMIT 0").description[3][0]
    for agency in LABELS:
        found = con.execute(f"SELECT from_rating, to_rating, {unit}, percent FROM answer WHERE agency = ?", [agency]).fetchall()
        if not found:
            continue
        cells = {(a, b): p for a, b, _, p in found}
        count = {}
        for a, _, n, _ in found:
            count[a] = count.get(a, 0) + n
        yield agency, ["from", *GROUPS, unit], [
            [g, *(f"{cells[g, t]:.2f}" if (g, t) in cells else "-" for t in GROUPS), f"{count[g]:,.0f}"] for g in GROUPS if g in count]


def first(con, folder, args):
    where, params = _filters(args)
    until = complete_until(con, folder)
    if not (args.to_date and args.to_date >= until):  # later months are used only when asked for
        where.append("m.date < $until")
        params["until"] = until
    params |= {"within": args.within, "first": args.from_date or dt.date(FIRST_YEAR, 1, 1), "last": args.to_date or dt.date.max}
    pairs = " UNION ALL ".join(
        f"SELECT '{a}, {b}' AS agencies, agency = '{a}' AS is_a, * FROM picked WHERE agency IN ('{a}', '{b}')"
        for a, b in itertools.combinations(LABELS, 2))
    con.execute(f"""CREATE TABLE picked AS SELECT m.*, b.company_id, b.company FROM moves m JOIN bonds b USING (bond_id)
        WHERE b.agency_count > 1 AND {' AND '.join(where)}""", {k: v for k, v in params.items() if k in ("issuer", "sector", "until")})
    # An episode is a run of moves in one direction, by either agency, each within the window of the one before.
    con.execute(f"""CREATE TABLE answer AS
        WITH paired AS ({pairs}),
        marked AS (
            SELECT *, coalesce(lag(direction) OVER w <> direction OR date - lag(date) OVER w > $within, true) AS starts
            FROM paired WINDOW w AS (PARTITION BY agencies, bond_id ORDER BY date, direction, is_a)),
        numbered AS (SELECT *, sum(starts::INT) OVER (PARTITION BY agencies, bond_id ORDER BY date, direction, is_a) AS episode FROM marked),
        met AS (  -- the earliest two moves, one by each agency, that are close enough together
            SELECT agencies, bond_id, x.company_id, x.company, x.direction, x.date AS a, y.date AS b
            FROM (SELECT * FROM numbered WHERE is_a) x JOIN (SELECT * FROM numbered WHERE NOT is_a) y USING (agencies, bond_id, episode)
            WHERE x.basis = y.basis AND abs(x.date - y.date) <= $within
            QUALIFY row_number() OVER (PARTITION BY agencies, bond_id, episode ORDER BY greatest(x.date, y.date), least(x.date, y.date)) = 1)
        SELECT any_value(company) AS company, agencies, direction,
               CASE WHEN a < b THEN split_part(agencies, ', ', 1) WHEN b < a THEN split_part(agencies, ', ', 2) ELSE 'same day' END AS first,
               least(a, b) AS first_date, greatest(a, b) AS second_date, abs(a - b) AS days, count(*) AS bonds
        FROM met WHERE least(a, b) BETWEEN $first AND $last
        GROUP BY company_id, agencies, direction, a, b ORDER BY first_date, company, agencies""", {k: params[k] for k in ("within", "first", "last")})
    con.execute("""CREATE TABLE summary AS SELECT agencies, direction, first, count(*) AS events,
            round(100.0 * count(*) / sum(count(*)) OVER (PARTITION BY agencies, direction), 1) AS percent, median(days) AS median_days
        FROM answer GROUP BY agencies, direction, first ORDER BY agencies, direction, first = 'same day', first""")
    return [f"Moves in the same direction within {args.within} days of each other. A company's bonds moving on the same dates count once.",
            "Add --file to save every event."] + (_late(con, folder, args.to_date) if args.to_date else [
                f"Stops at {until - dt.timedelta(days=1)}, because later months may be incomplete. Use --to to include them."])


def outlooks(con, folder, args):
    where, params = _filters(args)
    params |= {"start": dt.date(args.from_year or FIRST_YEAR, 1, 1), "stop": complete_until(con, folder)}
    con.execute(CHOSEN_SQL)
    con.execute("""CREATE TABLE days AS SELECT bond_id, agency, date, bool_or(action = 'HS') AS already,
            CASE WHEN count(DISTINCT outlook) = 1 THEN any_value(outlook) END AS outlook,
            CASE WHEN count(DISTINCT watch) = 1 THEN any_value(watch) END AS watch
        FROM (SELECT * REPLACE (CASE WHEN outlook IN ('Negative', 'Positive', 'Stable', 'Developing') THEN outlook END AS outlook,
                                CASE watch WHEN 'WatchNeg' THEN 'Negative' WHEN 'WatchPos' THEN 'Positive' WHEN 'WatchDev' THEN 'Developing' END AS watch)
              FROM chosen WHERE agency IN (SELECT DISTINCT agency FROM actions WHERE outlook IS NOT NULL OR watch IS NOT NULL))
        GROUP BY ALL""")
    # A signal starts on the day it first appears. A blank outlook says nothing; a blank watch means it is not on watch.
    con.execute(f"""CREATE TABLE signals AS
        WITH marked AS (
            SELECT *, lag(outlook IGNORE NULLS) OVER w AS old_outlook, lag(watch) OVER w AS old_watch
            FROM days WINDOW w AS (PARTITION BY bond_id, agency ORDER BY date)),
        started AS (
            SELECT bond_id, agency, date, outlook || ' outlook' AS signal FROM marked WHERE outlook IS DISTINCT FROM old_outlook AND NOT coalesce(already, false)
            UNION ALL
            SELECT bond_id, agency, date, watch || ' watch' FROM marked WHERE watch IS DISTINCT FROM old_watch AND NOT coalesce(already, false))
        SELECT s.*, b.company_id, b.maturity FROM started s JOIN bonds b USING (bond_id)
        JOIN periods p ON p.bond_id = s.bond_id AND p.agency = s.agency AND p.status = 'rated' AND p.valid_from <= s.date AND (p.valid_to IS NULL OR p.valid_to > s.date)
        WHERE signal IS NOT NULL AND s.date >= $start AND s.date + INTERVAL 1 YEAR < $stop
          AND (b.maturity IS NULL OR b.maturity > s.date) AND {' AND '.join(where)}""", params)
    con.execute("""CREATE TABLE answer AS
        WITH later AS (
            SELECT bond_id, agency, date, direction AS what FROM moves
            UNION ALL SELECT bond_id, agency, valid_from, 'ended' FROM periods WHERE status = 'withdrawn'),
        next AS (
            SELECT s.bond_id, s.agency, s.signal, s.date, arg_min(l.what, l.date) AS what, min(l.date) AS day
            FROM signals s JOIN later l ON l.bond_id = s.bond_id AND l.agency = s.agency AND l.date > s.date AND l.date <= s.date + INTERVAL 1 YEAR
            GROUP BY ALL),
        ends AS (
            SELECT s.agency, s.signal, 1 / count(*) OVER (PARTITION BY s.agency, s.signal, s.company_id, s.date) AS weight,
                   n.day - s.date AS days,
                   CASE WHEN s.maturity <= least(coalesce(n.day, s.maturity), s.date + INTERVAL 1 YEAR) THEN 'ended' ELSE coalesce(n.what, 'unchanged') END AS what
            FROM signals s LEFT JOIN next n USING (bond_id, agency, signal, date))
        SELECT agency, signal, """ + ", ".join(
            f"round(100 * coalesce(sum(weight) FILTER (what = '{w}'), 0) / sum(weight), 1) AS {w}" for w in ("downgrade", "upgrade", "unchanged", "ended")) + """,
               median(days) FILTER (what = 'downgrade') AS median_days_to_downgrade, median(days) FILTER (what = 'upgrade') AS median_days_to_upgrade,
               round(sum(weight))::BIGINT AS events
        FROM ends GROUP BY agency, signal ORDER BY agency, signal LIKE '%watch', signal""")
    silent = [NAMES[a] for a, in con.execute("""SELECT DISTINCT agency FROM actions WHERE agency NOT IN (
        SELECT DISTINCT agency FROM actions WHERE outlook IS NOT NULL OR watch IS NOT NULL) ORDER BY 1""").fetchall()]
    return ["Percent of new outlooks and watches, by the first thing that happened to the rating within a year. A company's bonds share one event.",
            "ended: withdrawn or matured first.",
            "S&P gives outlooks mainly for US public finance bonds. Few corporate bonds carry one, so check the number of events."] + ([f"No outlooks or watches in the files from {' and '.join(silent)}."] if silent else [])
