"""The encrypted store for clinic secrets (phase 3): GHL tokens now, practice-system keys later.

Every value is encrypted with VAULT_KEY (Fernet: AES + a check that nothing was changed) before it leaves this
program, so the database only ever holds unreadable bytes. Nothing here prints or logs a value.

    DATABASE_URL   the Supabase connection string, "Session pooler" (port 5432, host ...pooler.supabase.com):
                   Render can't reach Supabase's direct address (IPv6 only)            (on the server)
    VAULT_KEY      the encryption key (make one: see make_key())      (on the server; keep a copy somewhere safe:
                                                                        without it the stored values can't be read)
    VAULT_SQLITE   a file path: use a local SQLite file instead of Postgres (local testing only)

    put(clinic, name, value)      value: text or a dict (stored as JSON)
    get(clinic, name)             the value, or None
    update(clinic, name, fn)      read, change and save in ONE locked step (fn(old) -> new): used for token refresh,
                                  where two copies of the sync must never both use the same single-use token
    delete(clinic, name), names(clinic), configured()
"""
import base64
import json
import os
import sqlite3
import threading
import time

TABLE = "vault"
SCHEMA = "connector"
_LOCK = threading.Lock()
_READY = {}                   # tables already checked by this program


class VaultError(RuntimeError):
    pass


def make_key():
    """A new random VAULT_KEY (run once, put it on the server, keep a copy safe)."""
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


def configured():
    """True when the store can be used (a database and a key are set)."""
    return bool(os.environ.get("VAULT_KEY", "").strip()) and bool(_url() or os.environ.get("VAULT_SQLITE"))


def _url():
    u = os.environ.get("DATABASE_URL", "").strip()
    return u if u.startswith(("postgres://", "postgresql://")) else ""


def _fernet():
    from cryptography.fernet import Fernet
    key = os.environ.get("VAULT_KEY", "").strip()
    if not key:
        raise VaultError("VAULT_KEY isn't set on the server")
    try:
        return Fernet(key.encode())
    except Exception:
        raise VaultError("VAULT_KEY isn't a valid key (make one with: python -c \"import vault;print(vault.make_key())\")")


def _seal(value):
    return _fernet().encrypt(json.dumps(value).encode())


def _open(blob):
    from cryptography.fernet import InvalidToken
    try:
        return json.loads(_fernet().decrypt(bytes(blob)).decode())
    except InvalidToken:
        raise VaultError("a stored value can't be read with this VAULT_KEY (was the key changed?)")


class _DB:
    """One connection per call; Postgres on the server, SQLite for local tests."""

    def __init__(self):
        self.pg = bool(_url())
        if self.pg:
            import psycopg
            # prepare_threshold=None: no prepared statements, so Supabase's pooler works in either mode
            self.conn = psycopg.connect(_url(), connect_timeout=15, prepare_threshold=None)
        elif os.environ.get("VAULT_SQLITE"):
            self.conn = sqlite3.connect(os.environ["VAULT_SQLITE"], timeout=30, isolation_level=None)
        else:
            raise VaultError("no database: set DATABASE_URL (the Supabase session pooler connection string)")
        self.t = f"{SCHEMA}.{TABLE}" if self.pg else TABLE
        if not _READY.get(self.t):
            self._setup()
            _READY[self.t] = True

    def _setup(self):
        """Makes the table the first time (once per program start). Never alters an existing table: an ALTER would
        lock it and stall a copy that's in the middle of a token refresh."""
        if self.pg:
            if self.run("SELECT to_regclass(%s)", (self.t,)).fetchone()[0]:
                self.conn.commit()
                return
            try:
                # its own schema, NOT "public": Supabase's web API only offers the public schema, so this table can
                # never be reached through it; row level security on top, with no policy = no API access at all
                self.run(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
                self.run(f"CREATE TABLE IF NOT EXISTS {self.t} (clinic TEXT NOT NULL, name TEXT NOT NULL, "
                         f"value BYTEA NOT NULL, updated_at DOUBLE PRECISION NOT NULL, PRIMARY KEY (clinic, name))")
                self.run(f"ALTER TABLE {self.t} ENABLE ROW LEVEL SECURITY")
                self.conn.commit()
            except Exception:
                self.conn.rollback()        # another copy made it at the same moment: fine if it exists now
                if not self.run("SELECT to_regclass(%s)", (self.t,)).fetchone()[0]:
                    raise
                self.conn.commit()
        else:
            self.run(f"CREATE TABLE IF NOT EXISTS {self.t} (clinic TEXT NOT NULL, name TEXT NOT NULL, "
                     f"value BLOB NOT NULL, updated_at DOUBLE PRECISION NOT NULL, PRIMARY KEY (clinic, name))")

    def run(self, sql, args=()):
        if not self.pg:
            sql = sql.replace("%s", "?")
        cur = self.conn.cursor()
        cur.execute(sql, args)
        return cur

    def begin(self):
        if not self.pg:
            self.run("BEGIN IMMEDIATE")          # SQLite: one writer at a time from here on

    def commit(self):
        if self.pg:
            self.conn.commit()
        else:
            self.run("COMMIT")

    def rollback(self):
        try:
            if self.pg:
                self.conn.rollback()
            else:
                self.run("ROLLBACK")
        except Exception:
            pass

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass


def _row(db, clinic, name, lock=False):
    r = db.run(f"SELECT value FROM {db.t} WHERE clinic=%s AND name=%s" + (" FOR UPDATE" if lock and db.pg else ""),
               (clinic, name)).fetchone()
    return None if r is None else _open(r[0])


def _write(db, clinic, name, value):
    # changed IN PLACE (never delete + insert): a copy waiting on this row's lock then reads the new value,
    # instead of finding the row gone
    db.run(f"INSERT INTO {db.t} (clinic, name, value, updated_at) VALUES (%s, %s, %s, %s) "
           f"ON CONFLICT (clinic, name) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
           (clinic, name, _seal(value), time.time()))


def _page_reads():
    """(Dec 17) The values already read while building this dashboard page / answering this request, or None outside
    one. On the server each read opens its own database connection, and one Setup page read the same values dozens
    of times: now each is read once per page (a write in between reads it again). Background work, the clinics' own
    jobs and token refreshes (update) always go to the database."""
    try:
        from flask import g, has_request_context
    except Exception:
        return None
    if not has_request_context():
        return None
    reads = getattr(g, "_vault_reads", None)
    if reads is None:
        reads = g._vault_reads = {}
    return reads


def _forget(clinic, name):
    reads = _page_reads()
    if reads is not None:
        reads.pop((clinic, name), None)


def get(clinic, name):
    reads = _page_reads()
    if reads is not None and (clinic, name) in reads:
        return json.loads(reads[(clinic, name)])          # a copy: the caller may change what it gets
    db = _DB()
    try:
        v = _row(db, clinic, name)
        if db.pg:
            db.conn.commit()
    finally:
        db.close()
    if reads is not None:
        reads[(clinic, name)] = json.dumps(v)
    return v


def put(clinic, name, value):
    """Saves (or replaces) a value. Works even when the old one can't be read any more (e.g. a changed VAULT_KEY):
    the old one isn't opened."""
    update(clinic, name, lambda old: value, read=False)


def update(clinic, name, fn, read=True):
    """fn(old value or None) -> new value (None deletes it). Locked against every other copy of the program until
    it's saved, so a single-use token is never used twice. Returns the new value."""
    _forget(clinic, name)
    try:
        return _update(clinic, name, fn, read)
    finally:
        _forget(clinic, name)


def _update(clinic, name, fn, read=True):
    with _LOCK:
        db = _DB()
        try:
            db.begin()
            if read:
                old = _row(db, clinic, name, lock=True)
            else:
                old = None
                if db.pg:   # still lock the row, so a put never lands in the middle of someone's refresh
                    db.run(f"SELECT 1 FROM {db.t} WHERE clinic=%s AND name=%s FOR UPDATE", (clinic, name))
            new = fn(old)
            if new is None:
                db.run(f"DELETE FROM {db.t} WHERE clinic=%s AND name=%s", (clinic, name))
            else:
                _write(db, clinic, name, new)
            db.commit()
            return new
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()


def delete(clinic, name):
    update(clinic, name, lambda old: None, read=False)


def names(clinic):
    """[(name, updated_at), ...] for a clinic: what is stored, never the values."""
    db = _DB()
    try:
        rows = db.run(f"SELECT name, updated_at FROM {db.t} WHERE clinic=%s ORDER BY name", (clinic,)).fetchall()
        if db.pg:
            db.conn.commit()
        return [(r[0], r[1]) for r in rows]
    finally:
        db.close()
