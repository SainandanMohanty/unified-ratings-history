"""The `ratings` command."""
import argparse
import datetime as dt
import sys
from pathlib import Path

import duckdb

from .build import build
from .output import quoted
from .sources import SourceProblem, find_zips

NAMES = {"moodys": "Moody's", "sp": "S&P", "fitch": "Fitch"}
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
        WHERE {' AND '.join(where)} ORDER BY a.bond_id, a.agency, a.date) TO {quoted(args.file)} (FORMAT csv, HEADER)""", params).fetchone()
    print(f"{n:,} rows written to {args.file}")
    if n > EXCEL_ROWS:
        print("That is more than Excel can open. Narrow it down with --issuer, --sector, --from or --to.")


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
    e.add_argument("--from-build", default="data/output", help="folder written by `ratings build`")
    e.add_argument("--file", default="data/output/export.csv")
    e.add_argument("--issuer", help="part of the issuer name")
    e.add_argument("--sector", help="for example Corporate or 'US Public'")
    e.add_argument("--from", dest="from_date", type=dt.date.fromisoformat, metavar="YYYY-MM-DD")
    e.add_argument("--to", dest="to_date", type=dt.date.fromisoformat, metavar="YYYY-MM-DD")
    e.add_argument("--matched-only", action="store_true", help="only bonds rated by two or more agencies")
    args = p.parse_args(argv)
    try:
        {"check": _check, "build": _build, "export": _export}[args.command](args)
    except SourceProblem as problem:
        print(problem, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
