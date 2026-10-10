"""Match bonds across agencies on CUSIP."""
import duckdb
import pyarrow as pa

PRIORITY = "CASE agency WHEN 'moodys' THEN 1 WHEN 'sp' THEN 2 ELSE 3 END"


def match_bonds(instruments: pa.Table, spill=None):
    """Return (bonds, links, stats). links maps each agency's entry (ikey) to a bond_id.

    spill is a folder for working files when memory runs short; without it, nothing is written to disk."""
    con = duckdb.connect(":memory:")
    con.execute("SET temp_directory=$1", [str(spill or "")])  # never the user's current folder
    if spill:
        con.execute("SET memory_limit='6GB'")
    con.register("arrow_in", instruments)
    con.execute(f"""CREATE TABLE inst AS SELECT * REPLACE (
        CASE WHEN regexp_full_match(cusip, '[0-9A-Z*@#]{{9}}') THEN cusip END AS cusip), {PRIORITY} AS prio FROM arrow_in""")
    con.unregister("arrow_in")
    # A bond is one CUSIP, or one entry on its own when there is no usable CUSIP.
    con.execute("""CREATE TABLE ids AS SELECT leader, row_number() OVER (ORDER BY issuer, name, leader) AS bond_id FROM (
        SELECT min(ikey) AS leader, arg_min(issuer, (prio, ikey)) AS issuer, arg_min(name, (prio, ikey)) AS name
        FROM inst GROUP BY coalesce(cusip, 'entry ' || ikey))""")
    con.execute("""CREATE TABLE linked AS SELECT i.*, ids.bond_id FROM (
        SELECT *, min(ikey) OVER (PARTITION BY coalesce(cusip, 'entry ' || ikey)) AS leader FROM inst) i
        JOIN ids USING (leader)""")
    pick = ", ".join(f"arg_min({c}, (prio, ikey)) FILTER ({c} IS NOT NULL) AS {n}" for c, n in [
        ("issuer", "issuer"), ("lei", "issuer_lei"), ("name", "name"), ("sector", "sector"), ("kind", "kind"),
        ("coupon", "coupon"), ("maturity", "maturity"), ("par", "par_value"), ("currency", "currency")])
    bonds = con.sql(f"""SELECT bond_id, any_value(cusip) AS cusip, {pick}, string_agg(DISTINCT agency, ',' ORDER BY agency) AS agencies,
        count(DISTINCT agency)::INT AS agency_count FROM linked GROUP BY bond_id ORDER BY bond_id""").to_arrow_table()
    links = con.sql("SELECT ikey, bond_id, agency_id FROM linked").to_arrow_table()
    no_cusip = dict(con.execute("SELECT agency, count(*) FROM inst WHERE cusip IS NULL GROUP BY 1").fetchall())
    con.close()
    return bonds, links, no_cusip
