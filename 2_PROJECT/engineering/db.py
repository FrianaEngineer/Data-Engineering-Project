# Connection switch for the core schema (db/*.sql): DuckDB or Postgres, chosen by DB_BACKEND.
# Settings come from 2_PROJECT/.env (see .env.example), then the environment, which wins:
#   DB_BACKEND    duckdb (default) or postgres
#   DATABASE_URL  postgresql://localhost:5432/de_project   (postgres only)
#   DUCKDB_PATH   data/warehouse.duckdb                    (duckdb only; relative to 2_PROJECT)
# SQL is written once with ? or :name placeholders; the adapter rewrites them for psycopg (%s / %(name)s)
# or DuckDB ($name).
# Only the core schema goes through this module. The app's own DuckDB tables still use daily_inputs.connect().
from contextlib import contextmanager
from pathlib import Path
import os, re

ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = ROOT / 'db'
BACKENDS = ('duckdb', 'postgres')
_NAMED = re.compile(r'(?<![:\w]):([A-Za-z_]\w*)')   # :name, but not Postgres ::casts (not used in db/*.sql)


def _read_env_file(path=ROOT / '.env'):
    values = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def settings():
    merged = {'DB_BACKEND': 'duckdb', 'DATABASE_URL': 'postgresql://localhost:5432/de_project',
              'DUCKDB_PATH': 'data/warehouse.duckdb',
              'TEST_DATABASE_URL': 'postgresql://localhost:5432/de_project_test'}
    merged.update(_read_env_file())
    merged.update({k: v for k, v in os.environ.items() if k in merged})
    merged['DB_BACKEND'] = merged['DB_BACKEND'].lower()
    if merged['DB_BACKEND'] not in BACKENDS:
        raise ValueError(f"DB_BACKEND must be one of {BACKENDS}, got {merged['DB_BACKEND']!r}")
    return merged


class Db:
    """Same few calls on both backends: execute, executemany, rows, one, df, script, transaction."""

    def __init__(self, backend, raw):
        self.backend, self.raw = backend, raw
        self._in_tx = False

    def _sql(self, sql, params):
        """Positional ? or named :name placeholders, rewritten for the backend."""
        if isinstance(params, dict):
            names = set(_NAMED.findall(sql))
            params = {k: v for k, v in params.items() if k in names}
            sql = _NAMED.sub(r'%(\1)s' if self.backend == 'postgres' else r'$\1', sql)
            return sql, params
        if self.backend == 'postgres':
            sql = sql.replace('?', '%s')
        return sql, list(params)

    def execute(self, sql, params=()):
        sql, params = self._sql(sql, params)
        if self.backend == 'postgres':
            cur = self.raw.cursor()
            cur.execute(sql, params or None)
            return cur
        return self.raw.execute(sql, params)

    def executemany(self, sql, seq):
        seq = [list(p) for p in seq]
        if not seq:
            return
        sql, _ = self._sql(sql, ())
        if self.backend == 'postgres':
            self.raw.cursor().executemany(sql, seq)
        else:
            self.raw.executemany(sql, seq)

    def rows(self, sql, params=()):
        return self.execute(sql, params).fetchall()

    def one(self, sql, params=()):
        row = self.execute(sql, params).fetchone()
        return row[0] if row else None

    def df(self, sql, params=()):
        import pandas as pd
        cur = self.execute(sql, params)
        return pd.DataFrame(cur.fetchall(), columns=[d[0] for d in cur.description])

    def script(self, path):
        """Run a .sql file of several statements (no parameters)."""
        text = Path(path).read_text()
        if self.backend == 'postgres':
            self.raw.cursor().execute(text)
        else:
            self.raw.execute(text)

    @contextmanager
    def transaction(self):
        if self._in_tx:            # nested: join the outer transaction
            yield self
            return
        self._in_tx = True
        try:
            if self.backend == 'postgres':
                with self.raw.transaction():
                    yield self
            else:
                self.raw.begin()
                try:
                    yield self
                except BaseException:
                    self.raw.rollback()
                    raise
                self.raw.commit()
        finally:
            self._in_tx = False

    def close(self):
        self.raw.close()


def connect(backend=None, url=None, duckdb_path=None):
    """Open the configured backend. Arguments override .env / environment (handy in tests)."""
    cfg = settings()
    backend = (backend or cfg['DB_BACKEND']).lower()
    if backend == 'postgres':
        import psycopg
        return Db('postgres', psycopg.connect(url or cfg['DATABASE_URL'], autocommit=True))
    if backend == 'duckdb':
        import duckdb
        path = Path(duckdb_path or cfg['DUCKDB_PATH'])
        path = path if path.is_absolute() else ROOT / path
        if path.stem == 'core':   # DuckDB names the catalog after the file, which would clash with the core schema
            raise ValueError('DUCKDB_PATH must not be named core.duckdb (clashes with the core schema)')
        return Db('duckdb', duckdb.connect(str(path)))
    raise ValueError(f'unknown backend {backend!r}')


def schema_file(backend):
    return SQL_DIR / f'{backend}_schema.sql'


def named_queries(path):
    """Read a file of '-- name: x' blocks into {name: sql}."""
    blocks, name = {}, None
    for line in Path(path).read_text().splitlines():
        m = re.match(r'--\s*name:\s*(\w+)', line)
        if m:
            name = m.group(1)
            blocks[name] = ''
        elif name:
            blocks[name] += line + '\n'
    return {k: v.strip().rstrip(';') for k, v in blocks.items()}
