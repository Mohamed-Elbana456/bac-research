"""One storage adapter for both backends.

Production is Postgres (Supabase) because MARFA's disk is wiped on every
redeploy; a laptop run is SQLite so the same code can be tested with no cloud.
The SQL in schema.sql is written once and adjusted per backend: BLOB becomes
BYTEA, and the placeholder style is translated here, so no caller writes two
versions of a statement.
"""
import os
import sqlite3
import threading
import time

try:  # psycopg is only installed where Postgres is used
    import psycopg
    from psycopg.rows import dict_row
except Exception:  # pragma: no cover - local SQLite runs
    psycopg = None
    dict_row = None

HERE = os.path.dirname(os.path.abspath(__file__))


class Db:
    def __init__(self, url):
        self.url = url
        self.is_pg = url.startswith("postgres")
        self._lock = threading.Lock()
        if self.is_pg:
            if psycopg is None:
                raise RuntimeError("DATABASE_URL is Postgres but psycopg is not installed")
            self._conn = psycopg.connect(url, row_factory=dict_row, autocommit=True, connect_timeout=15)
        else:
            path = url.split("sqlite:///", 1)[-1] if "sqlite:///" in url else url
            if path and path != ":memory:":
                os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            self._conn = sqlite3.connect(path or ":memory:", check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
        self.migrate()

    # ---- plumbing -------------------------------------------------------
    def _sql(self, sql):
        return sql.replace("?", "%s") if self.is_pg else sql

    def migrate(self):
        with open(os.path.join(HERE, "schema.sql"), "r", encoding="utf-8") as fh:
            script = fh.read()
        if self.is_pg:
            script = script.replace("BLOB", "BYTEA")
        with self._lock:
            cur = self._conn.cursor()
            for statement in [s.strip() for s in script.split(";") if s.strip()]:
                # a table that predates a column keeps its old shape, so schema.sql carries
                # ALTER ... ADD COLUMN IF NOT EXISTS lines; SQLite has no IF NOT EXISTS there
                if not self.is_pg and statement.upper().startswith("ALTER TABLE"):
                    continue
                cur.execute(statement)
            if not self.is_pg:
                self._conn.commit()
            cur.close()

    def _rows(self, cur):
        rows = cur.fetchall() or []
        out = []
        for row in rows:
            out.append(dict(row))
        return out

    def _run(self, fn):
        """Run a statement, and if the connection was closed under us, reconnect once.

        Neon suspends an idle compute and the next statement on the old connection raises
        "the connection is closed". A student signing up at that moment used to get a 500;
        the retry belongs here, under every statement, not in the callers that remember.
        """
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            text = str(exc).lower()
            if not self.is_pg or ("closed" not in text and "ssl" not in text and "server closed" not in text):
                raise
            self.reconnect()
            return fn()

    def query(self, sql, args=()):
        def run():
            with self._lock:
                cur = self._conn.cursor()
                try:
                    cur.execute(self._sql(sql), args)
                    rows = self._rows(cur)
                    if not self.is_pg:
                        self._conn.commit()
                    return rows
                finally:
                    cur.close()
        return self._run(run)

    def one(self, sql, args=()):
        rows = self.query(sql, args)
        return rows[0] if rows else None

    def exec(self, sql, args=()):
        def run():
            with self._lock:
                cur = self._conn.cursor()
                try:
                    cur.execute(self._sql(sql), args)
                    if not self.is_pg:
                        self._conn.commit()
                    return cur.rowcount
                finally:
                    cur.close()
        return self._run(run)

    def retry(self, fn, tries=3, pause=1.0):
        """A sleeping free instance drops idle Postgres connections; one retry
        turns that into a slow request instead of a 500."""
        last = None
        for i in range(tries):
            try:
                return fn()
            except Exception as exc:  # noqa: BLE001 - driver errors are not uniform
                last = exc
                if i < tries - 1:
                    time.sleep(pause * (i + 1))
                    try:
                        self.reconnect()
                    except Exception:
                        pass
        raise last

    def reconnect(self):
        if not self.is_pg:
            return
        try:
            self._conn.close()
        except Exception:
            pass
        self._conn = psycopg.connect(self.url, row_factory=dict_row, autocommit=True, connect_timeout=15)
