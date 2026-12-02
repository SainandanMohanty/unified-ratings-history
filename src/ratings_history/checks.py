"""Compare two builds, and look for problems in the ZIPs and the finished tables."""
import datetime as dt
import re
from pathlib import Path

from .output import LABELS, complete_until, quoted
from .sources import NAMES, SourceProblem, find_zips

SP_FILES = ("ABCP", "CDO", "CLO", "CMBS", "Corporate", "Financial", "INT-Public", "Insurance", "Other-ABS", "Other-SFP",
            "RMBS", "Sovereign", "US-Public")


def _side(con, name, folder):
    """Give every action a hash for its bond, its slot (what was rated, and when) and its full content."""
    con.execute(f"""CREATE VIEW {name} AS
        SELECT a.agency, b.cusip, b.issuer, b.name, a.date, a.rating_published AS rating, a.action, k AS bond,
               hash(k, a.date, a.rating_type, a.rating_subtype) AS slot,
               hash(k, a.date, a.rating_type, a.rating_subtype, a.rating_published, a.action, a.outlook, a.watch) AS whole
        FROM {quoted(folder / 'rating_actions.parquet')} a JOIN {quoted(folder / 'bonds.parquet')} b USING (bond_id),
        LATERAL (SELECT hash(a.agency, coalesce('cusip ' || b.cusip, 'id ' || a.agency_instrument_id,
                                                concat_ws('|', 'name', b.issuer, b.name, b.maturity))) AS k)""")


def diff(con, folder, args):
    old = Path(args.old)
    for f in ("bonds", "rating_actions"):
        if not (old / f"{f}.parquet").exists():
            raise SourceProblem(f"No tables in {old}. Give the folder of an older build.")
    late = "added late: dated before the older files should already have been complete."
    try:
        until = complete_until(con, old)
    except SourceProblem as problem:  # the date only separates late additions from new ones
        until, late = dt.date.min, f"{problem} Every added action is listed as new."
    _side(con, "old_side", old)
    _side(con, "new_side", folder)
    for side in ("old", "new"):  # reading the strings once per side is what takes the time
        con.execute(f"CREATE TABLE {side}_keys AS SELECT bond, whole FROM {side}_side")
    con.execute("CREATE TABLE added_keys AS SELECT whole FROM new_keys n ANTI JOIN old_keys o USING (whole)")
    con.execute("CREATE TABLE removed_keys AS SELECT whole FROM old_keys o ANTI JOIN new_keys n USING (whole)")
    for side, source in (("added", "new_side"), ("removed", "old_side")):
        con.execute(f"CREATE TABLE {side} AS SELECT * FROM {source} SEMI JOIN {side}_keys USING (whole)")
    for side, other in (("added", "old_keys"), ("removed", "new_keys")):
        con.execute(f"CREATE TABLE {side}_bonds AS SELECT DISTINCT bond FROM {side} s ANTI JOIN {other} o ON o.bond = s.bond")
    con.execute(f"""CREATE TABLE details AS SELECT n.cusip, n.issuer, n.name, concat_ws('; ', {", ".join(
        f"CASE WHEN o.{c} IS DISTINCT FROM n.{c} THEN '{c}: ' || coalesce(o.{c}::VARCHAR, 'blank') || ' to ' || coalesce(n.{c}::VARCHAR, 'blank') END"
        for c in ("issuer", "name", "sector", "coupon", "maturity"))}) AS detail
        FROM {quoted(old / 'bonds.parquet')} o JOIN {quoted(folder / 'bonds.parquet')} n USING (cusip)
        WHERE (o.issuer, o.name, o.sector, o.coupon, o.maturity) IS DISTINCT FROM (n.issuer, n.name, n.sector, n.coupon, n.maturity)""")
    con.execute("""CREATE TABLE answer AS
        WITH a AS (SELECT * FROM added ANTI JOIN added_bonds USING (bond)), r AS (SELECT * FROM removed ANTI JOIN removed_bonds USING (bond)),
        changed AS (
            SELECT slot, any_value(a.agency) AS agency, any_value(a.cusip) AS cusip, any_value(a.issuer) AS issuer, any_value(a.name) AS name,
                   any_value(a.date) AS date, string_agg(DISTINCT r.rating, ' / ' ORDER BY r.rating) AS old_rating,
                   string_agg(DISTINCT a.rating, ' / ' ORDER BY a.rating) AS new_rating
            FROM a JOIN r USING (slot) GROUP BY slot)
        SELECT 'new bond' AS change, agency, any_value(cusip) AS cusip, any_value(issuer) AS issuer, any_value(name) AS name, min(date) AS date,
               NULL::VARCHAR AS old_rating, arg_max(rating, date) AS new_rating, NULL::VARCHAR AS detail
        FROM added SEMI JOIN added_bonds USING (bond) GROUP BY bond, agency
        UNION ALL SELECT 'bond removed', agency, any_value(cusip), any_value(issuer), any_value(name), min(date), arg_max(rating, date), NULL, NULL
        FROM removed SEMI JOIN removed_bonds USING (bond) GROUP BY bond, agency
        UNION ALL SELECT 'action altered', * EXCLUDE (slot), NULL FROM changed
        UNION ALL SELECT CASE WHEN date >= $until THEN 'new action' ELSE 'added late' END, agency, cusip, issuer, name, date, NULL, rating, NULL
        FROM a ANTI JOIN changed USING (slot)
        UNION ALL SELECT 'action removed', agency, cusip, issuer, name, date, rating, NULL, NULL FROM r ANTI JOIN changed USING (slot)
        UNION ALL SELECT 'details changed', NULL, cusip, issuer, name, NULL, NULL, NULL, detail FROM details
        ORDER BY change, agency, date, cusip""", {"until": until})
    con.execute(f"""CREATE TABLE summary AS SELECT change, {', '.join(f"count(*) FILTER (agency = '{a}') AS {a}" for a in LABELS)}, count(*) AS total
        FROM answer GROUP BY change ORDER BY change""")
    return [late,
            "action altered: same bond, date and rating type, but different content. Add --file to save every change.",
            "details changed: a bond with a CUSIP has a different issuer, name, sector, coupon or maturity. These count only in the total."]


def check_zips(data, build):
    """Return what is worth knowing about the downloaded ZIPs, as lines of text."""
    try:
        found = find_zips(data)
    except SourceProblem as problem:
        return [str(problem)]
    lines = [f"{len(found)} ZIPs found."]
    missing = [NAMES[a] for a in LABELS if a not in {s.agency for s in found}]
    if missing:
        lines.append(f"Missing: {', '.join(missing)}")
    names = [s.path.name for s in found]
    absent = [f"SP-{k}" for k in SP_FILES if not any(n.startswith(f"SP-{k}-2") for n in names)]
    if absent and NAMES["sp"] not in missing:
        lines.append(f"Missing S&P files: {', '.join(absent)}")
    months = sorted({m[0] for n in names if (m := re.search(r"\d{4}-\d{2}", n))})
    if len(months) > 1:
        lines.append(f"The files are from different months ({', '.join(months)}), so the newest ratings may not line up.")
    report = build / "run_report.json"
    if report.exists() and any(s.path.stat().st_mtime > report.stat().st_mtime for s in found):
        lines.append("Some ZIPs are newer than the last build. Run `ratings build` again.")
    return lines


def doctor(con, folder, args):
    value = "(strpos('0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ*@#', substr(cusip, {i}, 1)) - 1) * {m}"
    digits = [value.format(i=i, m=2 - i % 2) for i in range(1, 9)]
    total = " + ".join(f"({d}) // 10 + ({d}) % 10" for d in digits)
    notes = []
    try:
        until = complete_until(con, folder)
    except SourceProblem as problem:  # the other checks do not need it
        until, notes = dt.date.min, [f"{problem} Bonds still rated after maturity were not checked."]
    held = "FROM periods p JOIN bonds b USING (bond_id) WHERE p.valid_to IS NULL AND"
    checks = {
        "still rated after maturity": f"SELECT p.agency, b.*, p.rating || ', matured ' || b.maturity AS detail {held} p.status IN ('rated', 'unranked') AND b.maturity < $until",
        "latest ratings conflict": f"SELECT p.agency, b.*, 'since ' || p.valid_from AS detail {held} p.status = 'ambiguous'",
        "wrong CUSIP check digit": f"SELECT NULL AS agency, b.*, NULL AS detail FROM bonds b WHERE substr(cusip, 9, 1) <> ((10 - ({total}) % 10) % 10)::VARCHAR",
        "dated after its file": "SELECT DISTINCT a.agency, b.*, a.date::VARCHAR AS detail FROM actions a JOIN bonds b USING (bond_id) WHERE a.date > a.file_date",
        "moved 10 or more notches at once": """SELECT m.agency, b.*, from_rating || ' to ' || to_rating || ' on ' || date AS detail
            FROM moves m JOIN bonds b USING (bond_id) WHERE abs(now - before) >= 10""",
        "coupon above 25%": "SELECT NULL AS agency, b.*, coupon::VARCHAR AS detail FROM bonds b WHERE coupon > 0.25"}
    con.execute("CREATE TABLE answer (\"check\" VARCHAR, agency VARCHAR, cusip VARCHAR, issuer VARCHAR, name VARCHAR, detail VARCHAR)")
    for check, sql in checks.items():
        con.execute(f"INSERT INTO answer SELECT ?, agency, cusip, issuer, name, detail FROM ({sql.replace('$until', f'DATE {quoted(until)}')}) ORDER BY issuer, cusip, name", [check])
    order = " ".join(f"WHEN '{c}' THEN {n}" for n, c in enumerate(checks))
    con.execute(f"""CREATE TABLE summary AS SELECT "check", count(*) AS found, first(cusip) FILTER (cusip IS NOT NULL) AS example
        FROM answer GROUP BY "check" ORDER BY CASE "check" {order} END""")
    return notes + ["These come from the agencies' files as published. Nothing was changed. Add --file to list every case."]
