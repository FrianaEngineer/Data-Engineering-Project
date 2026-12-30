# The one database connection for the whole project: DuckDB or Postgres, chosen by DB_BACKEND.
# Settings come from 2_PROJECT/.env (see .env.example), then the environment, which wins:
#   DB_BACKEND         duckdb (default) or postgres
#   DATABASE_URL       postgresql://localhost:5432/de_project         (postgres)
#   DUCKDB_PATH        data/warehouse.duckdb, relative to 2_PROJECT    (duckdb)
#   TEST_DATABASE_URL  the Postgres database the tests may wipe
#   REDIS_URL          redis://localhost:6379/0, for the last 7 days (recent_cache.py); empty (default) = no cache
# On Postgres the app's tables live in schema `app` and the core schema in `core`, in one database; every
# connection searches app, core, public, so the app's SQL names tables without a schema. On DuckDB the app's
# tables are in `main` and the core in `core`, in one file.
# A Db behaves like a DuckDB connection on both backends, so the app's code doesn't depend on the backend:
#   con.execute(sql, params) -> Result with fetchone(), fetchall(), df(), description
#   (for INSERT / UPDATE / DELETE, fetchone() gives (rows affected,), as DuckDB does)
#   with connect() as con: ...    closes the connection afterwards
# SQL uses ? (positional) or :name (with a dict) placeholders; numpy and pandas values are converted first.
from contextlib import contextmanager
from pathlib import Path
import os, re, threading, time

ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = ROOT / 'db'
BACKENDS = ('duckdb', 'postgres')
APP_SCHEMA = 'app'
_NAMED = re.compile(r'(?<![:\w]):([A-Za-z_]\w*)')   # :name, but not Postgres ::casts
_SCHEMA_MADE = set()                                 # Postgres URLs whose app schema exists (this process)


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
              'TEST_DATABASE_URL': 'postgresql://localhost:5432/de_project_test', 'REDIS_URL': ''}
    merged.update(_read_env_file())
    merged.update({k: v for k, v in os.environ.items() if k in merged})
    merged['DB_BACKEND'] = merged['DB_BACKEND'].lower()
    if merged['DB_BACKEND'] not in BACKENDS:
        raise ValueError(f"DB_BACKEND must be one of {BACKENDS}, got {merged['DB_BACKEND']!r}")
    return merged


def backend():
    return settings()['DB_BACKEND']


def _errors():
    out = []
    for module in ('duckdb', 'psycopg'):
        try:
            out.append(__import__(module).Error)
        except ImportError:
            pass
    return tuple(out)


Error = _errors()   # catch database errors from either backend: except db.Error


def _value(v):
    """A parameter both drivers can send: numpy scalars and pandas timestamps become plain Python values."""
    module = type(v).__module__
    if module == 'numpy' and hasattr(v, 'item'):
        return v.item()
    if module.startswith('pandas'):
        import pandas as pd
        if v is pd.NaT:
            return None
        if isinstance(v, pd.Timestamp):
            return v.to_pydatetime()
    return v


class Result:
    def __init__(self, cur, backend):
        self._cur, self._backend = cur, backend

    @property
    def description(self):
        return self._cur.description

    def _affected(self):
        return self._backend == 'postgres' and self._cur.description is None

    def fetchone(self):
        return (self._cur.rowcount,) if self._affected() else self._cur.fetchone()

    def fetchall(self):
        return [(self._cur.rowcount,)] if self._affected() else self._cur.fetchall()

    def df(self):
        import pandas as pd
        if self._backend == 'duckdb':
            return self._cur.df()
        return pd.DataFrame(self._cur.fetchall(), columns=[d[0] for d in self._cur.description])


class Db:
    """A connection with the same calls on both backends (see the top of the file)."""

    def __init__(self, backend, raw, target=''):
        self.backend, self.raw, self.target = backend, raw, target
        self._in_tx = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _sql(self, sql, params):
        if isinstance(params, dict):
            names = set(_NAMED.findall(sql))
            params = {k: _value(v) for k, v in params.items() if k in names}
            if self.backend == 'postgres':
                sql = _NAMED.sub(r'%(\1)s', sql.replace('%', '%%'))
            else:
                sql = _NAMED.sub(r'$\1', sql)
            return sql, params
        params = [_value(v) for v in (params or [])]
        if self.backend == 'postgres' and params:
            sql = sql.replace('%', '%%').replace('?', '%s')
        return sql, params

    def ddl(self, text):
        """Schema text written for DuckDB, in this backend's types."""
        return text.replace(' BLOB', ' BYTEA') if self.backend == 'postgres' else text

    def execute(self, sql, params=()):
        sql, params = self._sql(sql, params)
        if self.backend == 'postgres':
            cur = self.raw.cursor()
            cur.execute(sql, params or None)
            return Result(cur, 'postgres')
        return Result(self.raw.execute(sql, params), 'duckdb')

    def executemany(self, sql, seq):
        seq = [[_value(v) for v in p] for p in seq]
        if not seq:
            return
        if self.backend == 'postgres':
            self.raw.cursor().executemany(sql.replace('%', '%%').replace('?', '%s'), seq)
        else:
            self.raw.executemany(sql, seq)

    def rows(self, sql, params=()):
        return self.execute(sql, params).fetchall()

    def one(self, sql, params=()):
        row = self.execute(sql, params).fetchone()
        return row[0] if row else None

    def df(self, sql, params=()):
        return self.execute(sql, params).df()

    def read_only(self, sql, seconds=10):
        """The rows of one query a person typed, which can't change anything whatever it says. Raises Error if refused.
        The database enforces it: a read-only transaction, and only one statement, so the text can't end the
        transaction (COMMIT; ...) and carry on outside it."""
        if self.backend == 'duckdb':
            import duckdb
            found = duckdb.extract_statements(sql)
            if len(found) != 1 or found[0].type not in (duckdb.StatementType.SELECT, duckdb.StatementType.EXPLAIN):
                raise duckdb.InvalidInputException('Only one SELECT query can be run here.')
            self.execute('BEGIN TRANSACTION')
            try:
                return self.execute(sql).df()
            finally:
                self.execute('ROLLBACK')
        import psycopg
        self.execute('BEGIN TRANSACTION')
        try:
            self.execute('SET TRANSACTION READ ONLY')
            self.execute(f"SET LOCAL statement_timeout = '{int(seconds)}s'")
            cur = self.raw.cursor()
            with self.raw.pipeline():     # sent this way, Postgres refuses more than one statement
                cur.execute(sql)
            if cur.description is None:
                raise psycopg.ProgrammingError('Only a query that returns rows can be run here.')
            return Result(cur, 'postgres').df()
        except psycopg.errors.SyntaxError as e:
            if 'multiple commands' in str(e):
                raise psycopg.ProgrammingError('Only one query can be run at a time.') from None
            raise
        finally:
            self.execute('ROLLBACK')
            self.execute('DISCARD ALL')   # nothing the query set or locked stays with a reused connection

    def script(self, path):
        """Run a .sql file of several statements (no parameters)."""
        text = Path(path).read_text()
        if self.backend == 'postgres':
            self.raw.cursor().execute(text)
        else:
            self.raw.execute(text)

    def columns(self, table):
        """A table's column names, in order."""
        return [d[0] for d in self.execute(f'SELECT * FROM {table} LIMIT 0').description]

    def has_table(self, table, schema=None):
        """Whether the table exists (in the app's schema unless another is named)."""
        return bool(self.one('SELECT count(*) FROM information_schema.tables WHERE table_name = ? AND table_schema = '
                             + ('?' if schema else 'current_schema()'), [table, schema] if schema else [table]))

    def has_column(self, table, column):
        return bool(self.one('SELECT count(*) FROM information_schema.columns WHERE table_name = ? AND column_name = ? '
                             'AND table_schema = current_schema()', [table, column]))

    def insert_frame(self, table, df):
        """Append a DataFrame's rows (its columns in the table's order). Missing values become NULL."""
        if len(df):
            marks = ', '.join('?' * len(df.columns))
            rows = df.astype(object).where(df.notna(), None).itertuples(index=False, name=None)
            self.executemany(f'INSERT INTO {table} VALUES ({marks})', rows)

    def write_frame(self, table, df):
        """Replace a table with a DataFrame: the same columns, typed from the DataFrame's dtypes."""
        import pandas as pd
        def sql_type(s):
            if pd.api.types.is_bool_dtype(s):
                return 'BOOLEAN'
            if pd.api.types.is_integer_dtype(s):
                return 'BIGINT'
            if pd.api.types.is_float_dtype(s):
                return 'DOUBLE PRECISION' if self.backend == 'postgres' else 'DOUBLE'
            if pd.api.types.is_datetime64_any_dtype(s):
                return 'TIMESTAMP'
            return 'VARCHAR'
        cols = ', '.join(f'"{c}" {sql_type(df[c])}' for c in df.columns)
        with self.transaction():
            self.execute(f'DROP TABLE IF EXISTS {table}')
            self.execute(f'CREATE TABLE {table} ({cols})')
            self.insert_frame(table, df)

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
        raw, self.raw = self.raw, None
        if raw is None:            # already closed
            return
        if self.backend == 'postgres':
            _give_back(self.target, raw)
        else:
            raw.close()


# Opening a Postgres connection takes several network round trips, which adds up on a hosted database, so closed
# ones are kept here for a short while and reused. Each is used by one caller at a time, and is reset before it is
# handed out again (DISCARD ALL: settings, temporary tables, locks), so it behaves like a new one.
_IDLE = {}                       # url -> [(raw connection, when it was given back)], newest last
_IDLE_LOCK = threading.Lock()
MAX_IDLE = 5                     # kept per database
MAX_IDLE_SECONDS = 60            # older ones are closed: a hosted database or network may have dropped them


def _give_back(url, raw):
    try:
        if not raw.closed and raw.info.transaction_status.name != 'IDLE':
            raw.rollback()       # what closing the connection would have done
        with _IDLE_LOCK:
            idle = _IDLE.setdefault(url, [])
            if not raw.closed and len(idle) < MAX_IDLE:
                idle.append((raw, time.monotonic()))
                return
    except Error:
        pass
    raw.close()


def _reuse(url):
    """A kept connection to this database, reset, or None."""
    while True:
        with _IDLE_LOCK:
            idle = _IDLE.get(url)
            if not idle:
                return None
            raw, since = idle.pop()
        try:
            if time.monotonic() - since <= MAX_IDLE_SECONDS:
                raw.execute('DISCARD ALL')
                return raw
        except Error:            # the server closed it: try the next one
            pass
        raw.close()


def connect(backend=None, url=None, duckdb_path=None, read_only=False):
    """Open the configured backend. Arguments override .env / environment (handy in tests).
    read_only only matters on DuckDB (a file has one writer); Postgres connections are always read-write."""
    cfg = settings()
    backend = (backend or cfg['DB_BACKEND']).lower()
    if backend == 'postgres':
        import psycopg
        url = url or cfg['DATABASE_URL']
        # No prepared statements: they would outlive the tables that write_frame drops and recreates.
        raw = _reuse(url) or psycopg.connect(url, autocommit=True, prepare_threshold=None,
                                             options=f'-c search_path={APP_SCHEMA},core,public')
        db = Db('postgres', raw, url)
        if url not in _SCHEMA_MADE:
            db.execute(f'CREATE SCHEMA IF NOT EXISTS {APP_SCHEMA}')
            _SCHEMA_MADE.add(url)
        return db
    if backend == 'duckdb':
        import duckdb
        path = Path(duckdb_path or cfg['DUCKDB_PATH'])
        path = path if path.is_absolute() else ROOT / path
        if path.stem == 'core':   # DuckDB names the catalog after the file, which would clash with the core schema
            raise ValueError('DUCKDB_PATH must not be named core.duckdb (clashes with the core schema)')
        return Db('duckdb', duckdb.connect(str(path), read_only=read_only), str(path))
    raise ValueError(f'unknown backend {backend!r}')


_FIRST = set()


def first_time(con, key):
    """True the first time this process asks for (database, key): table creation and upgrades run once, not on
    every connection."""
    k = (con.backend, con.target, key)
    if k in _FIRST:
        return False
    _FIRST.add(k)
    return True


def not_done(con, key):
    """The step first_time() allowed failed: let the next connection try it again."""
    _FIRST.discard((con.backend, con.target, key))


def forget_schemas():
    """Tests drop and recreate schemas: make the next connections create the tables again."""
    _SCHEMA_MADE.clear()
    _FIRST.clear()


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
