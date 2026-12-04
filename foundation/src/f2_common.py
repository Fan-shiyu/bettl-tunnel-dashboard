"""Shared F2 helpers: DuckDB settings, paths, saved evidence queries and traceability files.

Importing this module has no side effects. Every query that produces a reported
result is saved under foundation/sql/ with its evidence ID as the file name.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import os
import shutil
import threading
import time
from pathlib import Path

import duckdb
import psutil

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / 'foundation_output'
TABLES = BASE / 'tables'
REPORTS = BASE / 'reports'
VERIFY = BASE / 'verification'
SQL = ROOT / 'foundation' / 'sql'
F2_RESULTS = REPORTS / 'f2'
DATA = ROOT / 'data' / 'Data Challenge - Spoortunnel Best'
MEASUREMENTS = DATA / 'opgeschoonde data' / 'meetwaarden'
DICTIONARY = DATA / 'Signaalwoordenboek BETTL - v4.xlsx'
MONTHS = ['2026-06', '2026-07', '2026-08', '2026-09', '2026-10']
STATS = [('Value', 'v_value', 1), ('Average', 'v_avg', 2), ('Min', 'v_min', 4), ('Max', 'v_max', 8)]
# Tables written by Part A (F1 patch). Each keeps a pristine <name>_v1.parquet copy.
PATCHED_F1 = ['dim_object', 'fact_episode', 'link_incident_driver', 'fact_test_run', 'agg_daily_object', 'agg_daily_system']
# Tables written by Part B, partitioned by source month where listed.
PARTITIONED = ['fact_measurement', 'measurement_coverage', 'agg_signal_hourly']

EVIDENCE_FIELDS = ['evidence_id', 'requirement_id', 'description', 'query_or_script', 'result_file', 'rows', 'result_sha256', 'seconds', 'created_utc']


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def posix(path):
    return Path(path).as_posix()


def rel(path):
    return Path(path).resolve().relative_to(ROOT).as_posix()


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        while chunk := f.read(2 ** 20):
            h.update(chunk)
    return h.hexdigest()


def write_csv(path, rows, fields=None):
    rows = list(rows)
    fields = fields or (list(rows[0]) if rows else [])
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


def read_csv(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def month_file(month):
    return MEASUREMENTS / f'meetwaarden_{month}.parquet'


def replace_folder(staging, target):
    """Move every file of a freshly written partitioned folder into place.

    Works file by file because OneDrive can lock (empty) folders against deletion or rename.
    Old files in the target are removed first; empty leftover folders are removed best-effort.
    """
    staging, target = Path(staging), Path(target)
    target.mkdir(parents=True, exist_ok=True)
    for old in sorted(target.rglob('*'), reverse=True):
        if old.is_file():
            old.unlink()
    for new in sorted(staging.rglob('*')):
        if new.is_file():
            dest = target / new.relative_to(staging)
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(new, dest)
    for folder in sorted([staging, *staging.rglob('*'), *target.rglob('*')], key=lambda x: len(str(x)), reverse=True):
        if folder.is_dir() and not any(folder.iterdir()):
            try:
                folder.rmdir()
            except OSError:
                pass


def connect(database=':memory:', timezone='UTC', temp_name='tmp'):
    """DuckDB with memory_limit at 60% of RAM, threads at the core count and a spill folder."""
    con = duckdb.connect(database)
    ram = psutil.virtual_memory().total
    temp = REPORTS / temp_name
    temp.mkdir(parents=True, exist_ok=True)
    settings = dict(logical_cores=os.cpu_count(), ram_bytes=ram, memory_limit_bytes=int(ram * .6),
                    threads=os.cpu_count(), temp_directory=rel(temp), free_disk_bytes=shutil.disk_usage(temp).free,
                    duckdb_version=duckdb.__version__, timezone=timezone)
    con.execute(f"SET memory_limit='{int(ram * .6)}B'")
    con.execute(f'SET threads={os.cpu_count()}')
    con.execute(f"SET TimeZone='{timezone}'")
    con.execute(f'SET temp_directory={literal(posix(temp))}')
    con.execute('SET preserve_insertion_order=false')
    return con, settings


def table_scan(name):
    """Read expression for a foundation table, single file or month-partitioned folder."""
    folder = TABLES / name
    if folder.is_dir():
        return f"read_parquet({literal(posix(folder / '**/*.parquet'))},hive_partitioning=true,union_by_name=true)"
    return f"read_parquet({literal(posix(TABLES / (name + '.parquet')))})"


def register_tables(con, names=None, skip=()):
    """Create one view per foundation table (backups *_v1 are exposed under their own names)."""
    found = []
    for path in sorted(TABLES.iterdir()):
        name = path.stem if path.suffix == '.parquet' else path.name if path.is_dir() else None
        if not name or '.' in name or name in skip or (names and name not in names):
            continue
        con.execute(f'CREATE OR REPLACE VIEW {name} AS SELECT * FROM {table_scan(name)}')
        found.append(name)
    return found


def rows_of(con, sql, params=None):
    cur = con.execute(sql, params or [])
    cols = [c[0] for c in cur.description] if cur.description else []
    return [dict(zip(cols, r)) for r in cur.fetchall()]


class Evidence:
    """Registry for F2 evidence: saved query text, result file, row count, hash and run time."""

    def __init__(self, con, prefix='EV-F2', timeout=900):
        self.con = con
        self.prefix = prefix
        self.timeout = timeout
        self.path = REPORTS / 'f2_evidence_register.csv'
        self.rows = {r['evidence_id']: r for r in read_csv(self.path)} if self.path.exists() else {}
        self.runtime_path = REPORTS / 'f2_runtime.json'
        self.runtime = json.loads(self.runtime_path.read_text(encoding='utf-8')) if self.runtime_path.exists() else {}
        F2_RESULTS.mkdir(parents=True, exist_ok=True)
        SQL.mkdir(parents=True, exist_ok=True)

    def _run(self, sql):
        timer = threading.Timer(self.timeout, self.con.interrupt)
        timer.daemon = True
        timer.start()
        try:
            return self.con.execute(sql)
        finally:
            timer.cancel()

    def save_sql(self, eid, sql):
        (SQL / f'{eid}.sql').write_text(sql.strip().rstrip(';') + ';\n', encoding='utf-8')

    def record(self, eid, requirement, description, script, result_file, rows, seconds):
        result_file = Path(result_file)
        digest = sha(result_file) if result_file.is_file() else 'directory'
        self.rows[eid] = dict(evidence_id=eid, requirement_id=requirement, description=description,
                              query_or_script=script, result_file=rel(result_file) if result_file.exists() else str(result_file),
                              rows=rows, result_sha256=digest, seconds=round(seconds, 2),
                              created_utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'))
        self.flush()

    def csv(self, eid, requirement, description, sql):
        """Run a query, save its SQL as foundation/sql/<eid>.sql and its result as CSV."""
        self.save_sql(eid, sql)
        out = F2_RESULTS / f'{eid}.csv'
        started = time.perf_counter()
        self._run(f'COPY ({sql}) TO {literal(posix(out))} (FORMAT CSV, HEADER true)')
        result = rows_of(self.con, f'SELECT * FROM read_csv({literal(posix(out))},header=true,auto_detect=true)')
        self.record(eid, requirement, description, f'foundation/sql/{eid}.sql', out, len(result), time.perf_counter() - started)
        print(f'{eid}: {len(result)} rows, {time.perf_counter() - started:.1f} s', flush=True)
        return result

    def table(self, eid, requirement, name, sql, description, partition_by=None):
        """Write a foundation table as Parquet (atomic replace) and register it as evidence."""
        self.save_sql(eid, sql)
        started = time.perf_counter()
        if partition_by:
            folder = TABLES / name
            staging = TABLES / f'{name}.building'
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            self._run(f'COPY ({sql}) TO {literal(posix(staging))} (FORMAT PARQUET, COMPRESSION ZSTD, PARTITION_BY ({partition_by}))')
            replace_folder(staging, folder)
            target = folder
        else:
            target = TABLES / f'{name}.parquet'
            staging = TABLES / f'{name}.building.parquet'
            self._run(f'COPY ({sql}) TO {literal(posix(staging))} (FORMAT PARQUET, COMPRESSION ZSTD)')
            staging.replace(target)
        self.con.execute(f'CREATE OR REPLACE VIEW {name} AS SELECT * FROM {table_scan(name)}')
        n = self.con.execute(f'SELECT count(*) FROM {name}').fetchone()[0]
        seconds = time.perf_counter() - started
        self.record(eid, requirement, description, f'foundation/sql/{eid}.sql', target, n, seconds)
        self.runtime[name] = round(seconds, 1)
        self.flush()
        print(f'{eid}: {name} {n} rows, {seconds:.1f} s', flush=True)
        return n

    def flush(self):
        write_csv(self.path, sorted(self.rows.values(), key=lambda r: r['evidence_id']), EVIDENCE_FIELDS)
        self.runtime_path.write_text(json.dumps(self.runtime, indent=2), encoding='utf-8')


def load_dictionary_sheet(sheet):
    """Read one dictionary sheet as a list of dicts with string values (read-only)."""
    import openpyxl
    book = openpyxl.load_workbook(DICTIONARY, read_only=True, data_only=True)
    try:
        it = book[sheet].iter_rows(values_only=True)
        header = [str(h).strip() for h in next(it)]
        out = []
        for row in it:
            if any(v is not None for v in row):
                out.append({h: (None if v is None else str(v)) for h, v in zip(header, row)})
        return out
    finally:
        book.close()


def register_arrow(con, name, rows, schema=None):
    import pyarrow as pa
    if schema is None:
        keys = list(rows[0]) if rows else []
        schema = pa.schema([(k, pa.string()) for k in keys])
    con.register(name, pa.Table.from_pylist(rows, schema=schema))
