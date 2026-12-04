"""Inspect allowed source schemas without emitting source row values."""
from pathlib import Path
import duckdb

ROOT = Path(__file__).resolve().parents[2]
con = duckdb.connect()
for name in ('bedrijfsvoering_plus', 'testhistorie'):
    path = ROOT / 'data/Data Challenge - Spoortunnel Best/opgeschoonde data/logboek' / (name + '.parquet')
    print(name, con.execute('DESCRIBE SELECT * FROM read_parquet(?)', [str(path)]).fetchall())
