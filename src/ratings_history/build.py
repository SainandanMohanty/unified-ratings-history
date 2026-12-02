"""Turn the downloaded ZIPs into matched tables."""
import json
import os
import shutil
import tempfile
import zipfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from .match import match_bonds
from .normalize import clean_rating, enhancement, term
from .output import LABELS, publish, quoted, write_tables
from .parse import BadFile, parse_file
from .sources import SourceProblem, find_zips

MAX_FILE = 1_000_000_000  # refuse absurdly large entries (ZIP bombs)
INSTRUMENTS = pa.schema([
    ("ikey", pa.int64()), ("agency", pa.string()), ("issuer", pa.string()), ("lei", pa.string()), ("sector", pa.string()),
    ("name", pa.string()), ("kind", pa.string()), ("cusip", pa.string()), ("agency_id", pa.string()),
    ("id_scheme", pa.string()), ("coupon", pa.float64()), ("maturity", pa.date32()), ("par", pa.float64()),
    ("currency", pa.string())])
PARTS = pa.schema([
    ("ikey", pa.int64()), ("seq", pa.int32()), ("agency", pa.string()), ("date", pa.date32()),
    ("rating_published", pa.string()), ("rating", pa.string()), ("rating_rank", pa.int32()), ("rating_scale", pa.string()),
    ("action", pa.string()), ("rating_type", pa.string()), ("rating_subtype", pa.string()), ("term", pa.string()),
    ("enhancement", pa.string()), ("outlook", pa.string()), ("watch", pa.string()), ("note", pa.string()),
    ("issuer_paid", pa.bool_()), ("file_date", pa.date32())])


def _table(rows, schema):
    cols = zip(*rows) if rows else [[] for _ in schema]
    return pa.table([pa.array(c, f.type) for c, f in zip(cols, schema)], schema=schema)


def _process(zip_path, zip_no, entries, part_path):
    """Read some files from one ZIP. Actions go to a working file, bond details back to the caller."""
    inst, acts, count, unknown, dates = [], [], Counter(), Counter(), set()
    with zipfile.ZipFile(zip_path) as z:
        for file_no, entry in entries:
            count["files_read"] += 1
            try:
                if z.getinfo(entry).file_size > MAX_FILE:
                    raise BadFile("too large")
                r = parse_file(z.read(entry))
            except (BadFile, zipfile.BadZipFile):
                count["files_unreadable"] += 1
                continue
            dates.add(r.file_date)
            count.update(company_records_skipped=r.company_records, actions_read=r.actions_read,
                         duplicates_dropped=r.duplicates, bad_dates=r.bad_dates, bonds=len(r.bonds))
            for n, b in enumerate(r.bonds):
                ikey = zip_no << 48 | file_no << 24 | n
                inst.append((ikey, r.agency, *b[:-1]))
                for seq, a in enumerate(b.actions):
                    clean, rank, scale = clean_rating(a.rating, r.agency, a.subtype)
                    if scale == "unrecognised":
                        unknown[a.rating or "(blank)"] += 1
                    acts.append((ikey, seq, r.agency, a.date, a.rating, clean, rank, scale, a.action, a.rating_type,
                                 a.subtype, term(scale, a.rating_type, a.subtype, a.term_text),
                                 enhancement(a.rating_type, a.subtype), a.outlook, a.watch,
                                 a.note, a.issuer_paid, r.file_date))
    count["actions_written"] = len(acts)
    pq.write_table(_table(acts, PARTS), part_path, compression="zstd")
    return _table(inst, INSTRUMENTS), count, unknown, dates


def _tasks(sources, task_bytes):
    """Split the ZIPs into similar-sized jobs, biggest first."""
    jobs = []
    for zip_no, s in enumerate(sources):
        with zipfile.ZipFile(s.path) as z:
            batch, size = [], 0
            for file_no, i in enumerate(z.infolist()):
                if not i.filename.lower().endswith(".xml"):
                    continue
                batch.append((file_no, i.filename))
                size += i.file_size + 2000
                if size >= task_bytes:
                    jobs.append((size, s, zip_no, batch))
                    batch, size = [], 0
            if batch:
                jobs.append((size, s, zip_no, batch))
    return sorted(jobs, key=lambda j: -j[0])


def build(raw, out, workers=None, csv=True, task_bytes=50_000_000, progress=lambda msg: None):
    raw, out = Path(raw), Path(out)
    sources = find_zips(raw) if raw.is_dir() else []
    if not sources:
        raise SourceProblem(f"No ZIP files found in {raw}. Download them from the agencies' websites and put them there.")
    workers = workers or max(1, min(8, (os.cpu_count() or 2) - 2))
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".working-", dir=out))
    try:
        (work / "parts").mkdir()
        jobs = [(s.agency, (str(s.path), zip_no, batch, str(work / "parts" / f"{n}.parquet")))
                for n, (_, s, zip_no, batch) in enumerate(_tasks(sources, task_bytes))]
        tables, counts, unknown, dates = [], {}, {}, {}

        def collect(agency, zip_no, result):
            table, c, u, d = result
            tables.append(table)
            counts.setdefault(agency, Counter()).update(c)
            unknown.setdefault(agency, Counter()).update(u)
            dates.setdefault(agency, {}).setdefault(zip_no, set()).update(d)
            progress(f"Read {len(tables)} of {len(jobs)} batches")

        if workers == 1:
            for agency, args in jobs:
                collect(agency, args[1], _process(*args))
        else:
            with ProcessPoolExecutor(workers) as pool:
                running = {pool.submit(_process, *args): (agency, args[1]) for agency, args in jobs}
                for f in as_completed(running):
                    collect(*running[f], f.result())

        progress("Matching bonds")
        bonds, links, no_cusip = match_bonds(pa.concat_tables(tables), spill=work / "spill")
        tables.clear()

        progress("Writing tables")
        con = duckdb.connect(":memory:")
        con.execute(f"SET temp_directory={quoted(work / 'spill')}")
        con.execute("SET memory_limit='6GB'")
        for name, t in (("bonds", bonds), ("links", links)):
            con.register("incoming", t)
            con.execute(f"CREATE TABLE {name} AS SELECT * FROM incoming")
            con.unregister("incoming")
        del bonds, links
        con.execute(f"CREATE VIEW parts AS SELECT * FROM read_parquet({quoted(work / 'parts' / '*.parquet')})")
        write_tables(con, work, csv)
        report = _report(con, counts, unknown, no_cusip, dates)
        con.close()
        (work / "run_report.json").write_text(json.dumps(report, indent=2))
        publish(work, out)
        return report
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _oldest(zips):
    """The date of an agency's oldest ZIP, or None if any ZIP has no date."""
    newest = [max((d for d in dates if d), default=None) for dates in zips.values() if dates]
    return min(newest).isoformat() if newest and None not in newest else None


def _report(con, counts, unknown, no_cusip, dates):
    keys = ("files_read", "files_unreadable", "company_records_skipped", "bonds", "actions_read", "duplicates_dropped",
            "actions_written", "bad_dates")
    has = lambda *a: " AND ".join(f"contains(agencies, '{x}')" for x in a)
    pairs = {"moodys+sp": ("moodys", "sp"), "fitch+moodys": ("fitch", "moodys"), "fitch+sp": ("fitch", "sp"), "all_three": LABELS}
    one = lambda sql: con.execute(sql).fetchone()[0]
    ambiguous = dict(con.execute("SELECT agency, count(*) FROM latest WHERE status = 'ambiguous' GROUP BY 1").fetchall())
    return {
        "agencies": {a: {k: counts[a][k] for k in keys} | {
            "oldest_zip_date": _oldest(dates[a]),
            "bonds_without_cusip": no_cusip.get(a, 0),
            "unrecognised_ratings": dict(unknown[a].most_common())} for a in LABELS if a in counts},
        "bonds_total": one("SELECT count(*) FROM bonds"),
        "matched": {k: one(f"SELECT count(*) FROM bonds WHERE {has(*v)}") for k, v in pairs.items()},
        "compare_ambiguous": {a: ambiguous.get(a, 0) for a in LABELS},
    }
