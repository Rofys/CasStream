"""Host-local telemetry. Never acquire a business DB connection for these operations."""
from contextlib import closing
import hashlib
import hmac
from math import ceil
import os
from pathlib import Path
import sqlite3
from threading import Lock
from time import sleep, time


class SharedWinter:
    def __init__(self, path, secret, logger):
        self.path = Path(path)
        self.secret = secret if isinstance(secret, bytes) else secret.encode()
        self.logger = logger
        self.ready = False
        self.lock = Lock()
        self.failed_until = 0

    def digest(self, key):
        return hmac.digest(self.secret, repr(key).encode(), hashlib.sha256)

    def _run(self, operation, retries=2):
        try:
            if not self.ready:
                with self.lock:
                    if not self.ready:
                        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                        with closing(sqlite3.connect(self.path, timeout=.15)) as conn:
                            conn.execute("PRAGMA journal_mode=WAL")
                            # Publish the schema in one commit across concurrently starting workers.
                            conn.execute("PRAGMA synchronous=NORMAL")
                            conn.executescript("""
                                BEGIN IMMEDIATE;
                                CREATE TABLE IF NOT EXISTS incidents (
                                  channel BLOB, code TEXT, minute INTEGER, stamp REAL, count INTEGER,
                                  PRIMARY KEY(channel,code,minute));
                                CREATE INDEX IF NOT EXISTS incident_channel ON incidents(channel,stamp);
                                CREATE INDEX IF NOT EXISTS incident_time ON incidents(stamp);
                                CREATE TABLE IF NOT EXISTS samples (
                                  id INTEGER PRIMARY KEY, channel BLOB, stamp REAL,
                                  elapsed REAL, status INTEGER, obs INTEGER);
                                CREATE INDEX IF NOT EXISTS sample_channel ON samples(channel,id);
                                CREATE TABLE IF NOT EXISTS budgets (
                                  actor BLOB PRIMARY KEY, tokens REAL, stamp REAL);
                                CREATE INDEX IF NOT EXISTS budget_stamp ON budgets(stamp);
                                COMMIT;
                            """)
                        self.ready = True
            with closing(sqlite3.connect(self.path, timeout=.025)) as conn:
                conn.execute("PRAGMA synchronous=NORMAL")
                with conn:
                    return operation(conn)
        except (OSError, sqlite3.Error) as exc:
            # Extended result codes (e.g. SQLITE_BUSY_RECOVERY) retain the primary low byte.
            code = getattr(exc, "sqlite_errorcode", 0) & 0xff
            if retries and code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                sleep(.003 if self.ready else .025)
                return self._run(operation, retries - 1)
            if self.failed_until <= time():
                self.logger.warning("Winter shared store unavailable (%s), using process fallback",
                                    getattr(exc, "sqlite_errorname", type(exc).__name__))
            self.failed_until = time() + 60
            return None

    def incident(self, slug, code, stamp):
        def write(conn):
            conn.execute("INSERT INTO incidents VALUES(?,?,?,?,1) "
                         "ON CONFLICT(channel,code,minute) DO UPDATE SET "
                         "count=count+1, stamp=max(stamp,excluded.stamp)",
                         (self.digest(slug), code, int(stamp // 60), stamp))
            if conn.execute("SELECT count(*) FROM incidents").fetchone()[0] > 8192:
                conn.execute("DELETE FROM incidents WHERE rowid IN "
                             "(SELECT rowid FROM incidents ORDER BY stamp LIMIT 128)")
            return True
        return self._run(write)

    def incident_rows(self, slug, limit):
        return self._run(lambda conn: conn.execute(
            "SELECT code,minute,stamp,count FROM incidents WHERE channel=? ORDER BY stamp DESC LIMIT ?",
            (self.digest(slug), limit)).fetchall())

    def consume(self, key, capacity, seconds):
        actor = self.digest(key)

        def update(conn):
            conn.execute("BEGIN IMMEDIATE")
            stamp = time()
            row = conn.execute("SELECT tokens,stamp FROM budgets WHERE actor=?", (actor,)).fetchone()
            tokens, previous = row or (capacity, stamp)
            tokens = min(capacity, tokens + max(0, stamp - previous) * capacity / seconds)
            retry = ceil((1 - tokens) * seconds / capacity) if tokens < 1 else 0
            conn.execute("INSERT OR REPLACE INTO budgets VALUES(?,?,?)",
                         (actor, tokens if retry else tokens - 1, stamp))
            if not row and conn.execute("SELECT COUNT(*) FROM budgets").fetchone()[0] > 8192:
                conn.execute("DELETE FROM budgets WHERE actor IN "
                             "(SELECT actor FROM budgets ORDER BY stamp LIMIT 128)")
            return retry
        return self._run(update)

    def record(self, slug, elapsed, status, obs):
        def insert(conn):
            cursor = conn.execute("INSERT INTO samples(channel,stamp,elapsed,status,obs) VALUES(?,?,?,?,?)",
                                  (self.digest(slug), time(), elapsed, status, obs))
            if cursor.lastrowid % 256 == 0:
                conn.execute("DELETE FROM samples WHERE id<=?", (cursor.lastrowid - 131072,))
            return True
        return self._run(insert)

    def read(self, slug, window, limit):
        now = time()
        return self._run(lambda conn: conn.execute(
            "SELECT stamp,elapsed,status,obs FROM samples WHERE channel=? AND stamp BETWEEN ? AND ? "
            "ORDER BY id DESC LIMIT ?", (self.digest(slug), now - window, now, limit)).fetchall())


def shared_store(app):
    path = app.config.get("WINTER_SHARED_PATH")
    if path is None and not app.testing:
        path = os.environ.get("WINTER_SHARED_PATH", str(Path(app.instance_path) / "winter-shared.sqlite3"))
    return SharedWinter(path, app.secret_key, app.logger) if path and app.secret_key else None
