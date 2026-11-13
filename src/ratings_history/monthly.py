"""Write each bond's ratings at every month end."""
import datetime as dt
import tempfile
from pathlib import Path

import duckdb

from .output import LABELS, complete_until, file_options, overall_sql, quoted, side_by_side
from .sources import SourceProblem


def write_monthly(folder, file, issuer=None, sector=None, cusip=None, start=None, end=None):
    """Write the table as Parquet or CSV, depending on the file name. Return the row count and the last month covered."""
    folder, file = Path(folder), Path(file)
    if not (folder / "rating_periods.parquet").exists():
        raise SourceProblem(f"No rating periods in {folder}. Run `ratings build` first.")
    where, params = ["true"], []
    for clause, value in (("contains(lower(issuer), lower(?))", issuer), ("lower(sector) = lower(?)", sector),
                          ("cusip = upper(?)", cusip)):
        if value:
            where.append(clause)
            params.append(value)
    with tempfile.TemporaryDirectory(prefix=".working-", dir=folder) as spill:
        con = duckdb.connect()
        con.execute(f"SET temp_directory={quoted(spill)}")
        con.execute("SET memory_limit='6GB'")
        stop = complete_until(con, folder)
        con.execute(f"CREATE TABLE picked AS SELECT * FROM {quoted(folder / 'bonds.parquet')} WHERE {' AND '.join(where)}", params)
        con.execute(f"""CREATE TABLE p AS SELECT * FROM {quoted(folder / 'rating_periods.parquet')}
            WHERE bond_id IN (SELECT bond_id FROM picked) AND status IN ('rated', 'unranked')""")
        shown = ", ".join(f"{a}_rating, {a}_rank" for a in LABELS)
        # Split each bond's life wherever any agency changes, then list the month ends inside each stretch.
        rows, = con.execute(f"""COPY (
            WITH points AS (SELECT bond_id, valid_from AS day FROM p UNION SELECT bond_id, valid_to FROM p WHERE valid_to IS NOT NULL),
            stretches AS (SELECT *, lead(day) OVER (PARTITION BY bond_id ORDER BY day) AS until FROM points),
            wide AS (
                SELECT s.bond_id, s.day, s.until, {side_by_side('p')}
                FROM stretches s JOIN p ON p.bond_id = s.bond_id AND p.valid_from <= s.day AND (p.valid_to IS NULL OR s.day < p.valid_to)
                GROUP BY ALL),
            dated AS (
                SELECT w.*, k.* EXCLUDE (bond_id), unnest(range(
                    greatest(date_trunc('month', w.day), date_trunc('month', $first::DATE))::TIMESTAMP,
                    date_trunc('month', least(w.until, k.maturity, $stop::DATE))::TIMESTAMP, INTERVAL 1 MONTH)) AS month
                FROM wide w JOIN (SELECT bond_id, cusip, issuer, sector, maturity FROM picked) k USING (bond_id))
            SELECT bond_id, cusip, issuer, sector, maturity, last_day(month) AS month_end, {shown},
                   {overall_sql([f'{a}_rank' for a in LABELS], [f'{a}_basis' for a in LABELS])}
            FROM dated WHERE last_day(month) <= coalesce($end::DATE, last_day(month)) AND last_day(month) >= coalesce($first::DATE, last_day(month))
            ORDER BY bond_id, month
        ) TO {quoted(file)} ({file_options(file)})""",
                            {"first": start, "stop": stop, "end": end}).fetchone()
        con.close()
    return rows, stop - dt.timedelta(days=1)
