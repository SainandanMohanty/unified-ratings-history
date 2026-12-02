"""The `ratings` command."""
import argparse
import datetime as dt
import sys
from pathlib import Path

import duckdb

from . import checks, queries
from .build import build
from .monthly import write_monthly
from .output import file_options, quoted
from .sources import NAMES, SourceProblem, find_zips

EXCEL_ROWS = 1_048_575


def _check(args):
    found = find_zips(args.data)
    for s in found:
        print(f"{NAMES[s.agency]:8} {s.path.name}")
    missing = [NAMES[a] for a in NAMES if a not in {s.agency for s in found}]
    print(f"Missing: {', '.join(missing)}" if missing else "All three agencies found.")


def _build(args):
    r = build(args.data, args.out, workers=args.workers, csv=not args.no_csv, progress=lambda m: print(m, file=sys.stderr))
    for a, c in r["agencies"].items():
        print(f"{NAMES[a]:8} {c['bonds']:>12,} bond entries {c['actions_written']:>12,} rating actions")
        if c["files_unreadable"]:
            print(f"         {c['files_unreadable']:,} files could not be read")
    print(f"{r['bonds_total']:,} bonds in total; {r['matched']['all_three']:,} rated by all three agencies")
    print(f"Written to {args.out}")


def _export(args):
    folder = Path(args.from_build)
    args.file = args.file or folder / "export.csv"
    if not (folder / "rating_actions.parquet").exists():
        raise SourceProblem(f"No tables in {folder}. Run `ratings build` first.")
    where, params = ["true"], []
    for clause, value in (("contains(lower(b.issuer), lower(?))", args.issuer), ("lower(b.sector) = lower(?)", args.sector),
                          ("a.date >= ?", args.from_date), ("a.date <= ?", args.to_date)):
        if value:
            where.append(clause)
            params.append(value)
    if args.matched_only:
        where.append("b.agency_count > 1")
    con = duckdb.connect()
    n, = con.execute(f"""COPY (SELECT b.cusip, b.issuer, b.name, b.sector, b.coupon, b.maturity, a.*
        FROM {quoted(folder / 'rating_actions.parquet')} a JOIN {quoted(folder / 'bonds.parquet')} b USING (bond_id)
        WHERE {' AND '.join(where)} ORDER BY a.bond_id, a.agency, a.date) TO {quoted(args.file)} ({file_options(args.file)})""", params).fetchone()
    print(f"{n:,} rows written to {args.file}")
    if n > EXCEL_ROWS:
        print("That is more than Excel can open. Narrow it down with --issuer, --sector, --from or --to.")


def _monthly(args):
    args.file = args.file or Path(args.from_build) / "ratings_monthly.parquet"
    n, last = write_monthly(args.from_build, args.file, issuer=args.issuer, sector=args.sector, cusip=args.cusip,
                            start=args.from_date, end=args.to_date)
    print(f"{n:,} rows written to {args.file}")
    if args.to_date is None or args.to_date > last:
        print(f"Stops at {last}. Agencies may publish up to 12 months late, so later months could be out of date.")


def _table(columns, rows):
    text = [[("" if v is None else str(v))[:40] for v in r] for r in [columns, *rows]]
    widths = [max(map(len, c)) for c in zip(*text)]
    for r in text:
        print("  ".join(v.ljust(w) for v, w in zip(r, widths)).rstrip())


def _answer(args):
    """Run one of the questions in queries.py, then save the whole answer or print the start of it."""
    folder = Path(args.from_build)
    if not (folder / "rating_periods.parquet").exists():
        raise SourceProblem(f"No rating periods in {folder}. Run `ratings build` first.")
    with queries.opened(folder) as con:
        notes = getattr(checks if args.command in ("diff", "doctor") else queries, args.command)(con, folder, args) or []
        total, = con.execute("SELECT count(*) FROM answer").fetchone()
        if args.file:
            con.execute(f"COPY answer TO {quoted(args.file)} ({file_options(args.file)})")
            print(f"{total:,} rows written to {args.file}")
        elif args.command == "stats":
            for agency, columns, rows in queries.matrices(con):
                print(f"{NAMES[agency]} (% of {columns[-1]})")
                _table(columns, rows)
                print()
        elif con.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'summary'").fetchone()[0]:
            shown = con.execute("SELECT * FROM summary")
            columns, rows = [d[0] for d in shown.description], shown.fetchall()
            if not rows:
                print("No changes." if args.command == "diff" else "Nothing found.")
                if args.command == "diff":  # its notes only explain the kinds of change
                    return
            else:
                _table(columns, rows)
        else:
            shown = con.execute(f"SELECT {args.columns} FROM answer LIMIT ?", [args.limit])
            _table([d[0] for d in shown.description], shown.fetchall())
            if total > args.limit:
                print(f"... {total - args.limit:,} more. Use --limit to see more, or --file to save them all.")
        for n in notes:
            print(n)


def _doctor(args):
    for line in checks.check_zips(args.data, Path(args.from_build)):
        print(line)
    folder = Path(args.from_build)
    if not (folder / "rating_periods.parquet").exists():
        print(f"No build in {folder} to check.")
        return
    print()
    _answer(args)


def _question(sub, name, help, columns="*", limit=50):
    q = sub.add_parser(name, help=help)
    q.add_argument("--from-build", default="data/output", help="folder written by `ratings build`")
    q.add_argument("--file", help="save the whole answer as .csv or .parquet")
    if name not in ("stats", "first", "diff", "doctor"):
        q.add_argument("--limit", type=int, default=limit, help=f"how many rows to print (default: {limit})")
    q.set_defaults(columns=columns)
    return q


def main(argv=None):
    p = argparse.ArgumentParser(prog="ratings", description="Turn downloaded rating history ZIPs into matched bond tables.")
    sub = p.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check", help="list the ZIPs found and which agencies are missing")
    b = sub.add_parser("build", help="process all ZIPs")
    for s in (c, b):
        s.add_argument("--data", default="data/raw", help="folder with the ZIPs (default: data/raw)")
    b.add_argument("--out", default="data/output", help="where to write tables (default: data/output)")
    b.add_argument("--workers", type=int, help="how many files to read at once")
    b.add_argument("--no-csv", action="store_true", help="write Parquet only")
    e = sub.add_parser("export", help="write a smaller CSV, for example for Excel")
    m = sub.add_parser("monthly", help="write each bond's ratings at every month end")
    for s, file in ((e, "export.csv"), (m, "ratings_monthly.parquet")):
        s.add_argument("--from-build", default="data/output", help="folder written by `ratings build`")
        s.add_argument("--file", help=f"a .csv or .parquet file (default: {file} in the build's folder)")
        s.add_argument("--issuer", help="part of the issuer name")
        s.add_argument("--sector", help="for example Corporate or 'US Public'")
        s.add_argument("--from", dest="from_date", type=dt.date.fromisoformat, metavar="YYYY-MM-DD")
        s.add_argument("--to", dest="to_date", type=dt.date.fromisoformat, metavar="YYYY-MM-DD")
    m.add_argument("--cusip", help="a single bond")
    e.add_argument("--matched-only", action="store_true", help="only bonds rated by two or more agencies")

    ranks = "moodys_rating AS moodys, sp_rating AS sp, fitch_rating AS fitch, overall_rank AS overall, grade"
    q = _question(sub, "show", "one bond's full history from all agencies",
                  "date, agency, rating_published, rating_rank AS rank, action, outlook, watch, rating_type", limit=500)
    q.add_argument("cusip")
    q = _question(sub, "issuer", "a company's bonds with their latest ratings", f"cusip, issuer, name, maturity, {ranks}")
    q.add_argument("name", help="part of the issuer name")
    q = _question(sub, "lookup", "ratings for your own list of CUSIPs", f"cusip, found, issuer, maturity, {ranks}")
    q.add_argument("list", help="a CSV with a cusip column, or one CUSIP per line")
    q.add_argument("--date", type=dt.date.fromisoformat, metavar="YYYY-MM-DD", help="ratings held on this date (default: latest)")
    q = _question(sub, "changes", "upgrades and downgrades")
    q.add_argument("--from", dest="from_date", type=dt.date.fromisoformat, metavar="YYYY-MM-DD")
    q.add_argument("--to", dest="to_date", type=dt.date.fromisoformat, metavar="YYYY-MM-DD")
    q.add_argument("--crossed", action="store_true", help="only moves between investment grade and high yield")
    s = _question(sub, "splits", "bonds the agencies disagree on most")
    s.add_argument("--min-gap", type=int, default=2, help="smallest gap in notches (default: 2)")
    t = _question(sub, "stats", "where ratings were a year later, as a table of percentages")
    t.add_argument("--from", dest="from_year", type=int, metavar="YEAR", help="first year (default: 2013)")
    t.add_argument("--to", dest="to_year", type=int, metavar="YEAR", help="last year (default: the last complete one)")
    t.add_argument("--by", choices=("bond", "company"), default="bond", help="count every bond, or each company once (default: bond)")
    f = _question(sub, "first", "which agency moves first when two make the same change")
    f.add_argument("--within", type=int, default=180, metavar="DAYS", help="how close together the moves must be (default: 180)")
    f.add_argument("--from", dest="from_date", type=dt.date.fromisoformat, metavar="YYYY-MM-DD", help="default: 2013-01-01")
    f.add_argument("--to", dest="to_date", type=dt.date.fromisoformat, metavar="YYYY-MM-DD")
    o = _question(sub, "outlooks", "what happened within a year of a new outlook or watch")
    o.add_argument("--from", dest="from_year", type=int, metavar="YEAR", help="first year (default: 2013)")
    x = _question(sub, "diff", "what changed since an older build")
    x.add_argument("old", help="folder with the older build")
    x = _question(sub, "doctor", "look for missing files and odd data")
    x.add_argument("--data", default="data/raw", help="folder with the ZIPs (default: data/raw)")
    for x in (q, s, f, o):
        x.add_argument("--issuer", help="part of the issuer name")
    for x in (q, s, t, f, o):
        x.add_argument("--sector", help="for example Corporate or 'US Public'")
    args = p.parse_args(argv)
    try:
        if getattr(args, "file", None):
            file_options(args.file)  # refuse a bad name before doing the work
        {"check": _check, "build": _build, "export": _export, "monthly": _monthly, "doctor": _doctor}.get(args.command, _answer)(args)
    except SourceProblem as problem:
        print(problem, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
