"""Loader: job rows → DuckDB (schema.sql enforces the contract) → Parquet snapshot under data/snapshots/<id>/."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

import duckdb

from .fetch import DATA_DIR, now_iso

SNAPSHOTS_DIR = DATA_DIR / 'snapshots'
SCHEMA = (Path(__file__).parent / 'schema.sql').read_text()


def load(con: duckdb.DuckDBPyConnection, table: str, rows: list[dict]) -> None:
    """Insert dict rows by column name. NDJSON + read_json is ~100x faster than executemany for 300k rows."""
    if not rows:
        return
    with tempfile.NamedTemporaryFile('w', suffix='.ndjson', delete=False) as f:
        for r in rows:
            f.write(json.dumps(r) + '\n')
    try:
        types = {c: t for c, t, *_ in con.execute(f'DESCRIBE {table}').fetchall()}
        spec = '{' + ', '.join(f"'{c}': '{t}'" for c, t in types.items()) + '}'
        con.execute(
            f"INSERT INTO {table} BY NAME SELECT * FROM read_json(?, format='newline_delimited', columns={spec}, maximum_object_size=268435456)",
            [f.name],
        )
    finally:
        Path(f.name).unlink()


def build_snapshot(snapshot_id: str, tables: dict[str, list[dict]], jobs: dict, root: Path = SNAPSHOTS_DIR,
                   carry: bool = False) -> Path:
    """Validate every row against schema.sql, then publish atomically and point LATEST at it.

    carry=True (``run --refresh``): only the tables named in `tables` are rebuilt. Every other table is hardlinked from
    LATEST's Parquet file (no copy, so daily snapshots stay small), and LATEST's catalog entries and manifest jobs that
    this run did not report are copied over. The manifest records what was refreshed and where carried tables came from."""
    prev = latest(root) if carry else None
    if carry and not (prev and (prev / 'manifest.json').exists()):
        raise ValueError('nothing to carry: no published snapshot yet (run a full `python -m pipeline run` first)')
    prev_manifest = json.loads((prev / 'manifest.json').read_text()) if prev else {}
    con = duckdb.connect()
    con.execute(SCHEMA)
    for name, rows in tables.items():
        try:
            load(con, name, rows)
        except duckdb.Error as e:
            raise ValueError(f'{name}: rows violate the data contract: {e}') from e
    names = [r[0] for r in con.execute('SHOW TABLES').fetchall()]
    carried = {}  # table → snapshot that produced the data (followed back through earlier carries)
    if prev:
        reported = {r['id'] for r in tables.get('catalog', [])}
        con.execute(f"INSERT INTO catalog BY NAME SELECT * FROM read_parquet('{parquet(prev, 'catalog')}') WHERE id NOT IN "
                    f"(SELECT unnest(?::VARCHAR[]))", [sorted(reported)])
        for name in names:
            if name in tables or name == 'catalog' or not (prev / f'{name}.parquet').exists():
                continue
            cols = [r[:2] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{parquet(prev, name)}')").fetchall()]
            if cols != [r[:2] for r in con.execute(f'DESCRIBE {name}').fetchall()]:
                raise ValueError(f'{name}: schema.sql changed since snapshot {prev.name}; run a full `python -m pipeline run`')
            carried[name] = prev_manifest.get('carried', {}).get(name, prev.name)
        jobs = {**{k: {**v, 'carried_from': v.get('carried_from', prev.name)} for k, v in prev_manifest['jobs'].items() if k not in jobs},
                **jobs}
    root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f'.{snapshot_id}-', dir=root))
    counts = {}
    for name in names:
        out = staging / f'{name}.parquet'
        if name in carried:
            os.link(prev / f'{name}.parquet', out)
            counts[name] = prev_manifest['tables'][name]
        else:
            con.execute(f"COPY {name} TO '{out}' (FORMAT parquet, COMPRESSION zstd)")
            counts[name] = con.execute(f'SELECT count(*) FROM {name}').fetchone()[0]
    manifest = {
        'snapshot_id': snapshot_id,
        'created': now_iso(),
        'tables': counts,
        'refreshed': sorted(n for n in names if n not in carried),  # catalog is always rebuilt
        'carried': carried,
        'jobs': jobs,
    }
    (staging / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    final = root / snapshot_id
    if final.exists():
        shutil.rmtree(final)  # safe even when final is LATEST: the hardlinks above keep the carried files alive
    staging.rename(final)
    (root / 'LATEST').write_text(snapshot_id + '\n')
    return final


def latest(root: Path = SNAPSHOTS_DIR) -> Path | None:
    p = root / 'LATEST'
    return root / p.read_text().strip() if p.exists() else None


def parquet(snapshot: Path, table: str) -> str:
    """Path for read_parquet(). Relative, because DuckDB treats `*` as a glob and this repo's path contains `**`."""
    return os.path.relpath(snapshot / f'{table}.parquet')
