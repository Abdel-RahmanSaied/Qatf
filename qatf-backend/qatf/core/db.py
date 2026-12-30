"""The only module in this project that imports sqlite3.

Keeping it here is what preserves `api -> jobs -> pipeline -> llm -> core`:
`core` may import stdlib, so `pipeline` can persist a transcript cache without
knowing anything about jobs or HTTP, and the CLI and the API share one code
path with two database locations.

Two properties are load-bearing and neither is visible from the callers:

  - **WAL.** Many readers and one writer, and readers never block. The previous
    design rewrote a whole JSON file per update with a `threading.RLock` around
    it, which protects one process and nothing else.
  - **Thread-local connections.** A sqlite3 connection object is not safe to
    share across threads and the job store is a thread pool. One handle per
    thread, created on first use.

WAL makes concurrent WRITES safe. It does NOT make `QATF_WORKERS` safe across
processes: two server processes would each pull jobs onto their own pool and run
the same job twice. Claiming a job — an atomic `UPDATE ... WHERE state='queued'`
handing exactly one worker the row — is a separate feature and is not here.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

#: Bumped whenever `_MIGRATIONS` grows. Stored in `PRAGMA user_version`.
SCHEMA_VERSION = 8

#: Milliseconds a writer waits for a competing writer before raising. Without
#: it, two threads writing at once surface as `database is locked` rather than
#: as the brief wait it actually is.
BUSY_TIMEOUT_MS = 5000

_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS jobs (
  id         TEXT PRIMARY KEY,
  state      TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  doc        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_jobs_state   ON jobs(state);
CREATE INDEX IF NOT EXISTS ix_jobs_created ON jobs(created_at DESC);

CREATE TABLE IF NOT EXISTS cancels (job_id TEXT PRIMARY KEY);

CREATE TABLE IF NOT EXISTS transcripts (
  key                  TEXT PRIMARY KEY,
  language             TEXT,
  language_probability REAL,
  device               TEXT,
  compute_type         TEXT,
  words                TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS word_edits (
  scope TEXT NOT NULL,
  idx   INTEGER NOT NULL,
  was   TEXT NOT NULL,
  text  TEXT NOT NULL,
  PRIMARY KEY (scope, idx)
);

CREATE TABLE IF NOT EXISTS detections (
  key        TEXT PRIMARY KEY,
  spans      TEXT NOT NULL,
  detections TEXT NOT NULL
);
"""

# Do not edit _SCHEMA_V1 above. A database already at version 1 replays only
# the migrations past its own version (see `_migrate`), so a change to V1's
# text would never reach an existing file — it would only affect a brand-new
# one, and the two would silently diverge. Append forward instead.
_SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS imported (
  scope TEXT NOT NULL,
  kind  TEXT NOT NULL,
  PRIMARY KEY (scope, kind)
);
"""

# Do not edit _SCHEMA_V2 either, for the same reason as _SCHEMA_V1 above.
# `imported` shipped with no way to tell "the legacy file changed since we last
# imported it" from "nothing changed" — it recorded only THAT a scope had been
# imported, never against WHAT. That is what let `edits.save` writing without
# `edits.load` first leave a scope unmarked (finding 2 of the sqlite-persistence
# review), and separately let a re-edited legacy file go on being ignored after
# the first import (finding 1) — a bare marker cannot distinguish "re-import
# me" from "stay cleared" no matter how `load`/`save` are rewritten around it.
# `ALTER TABLE ... ADD COLUMN` is the correct tool for an existing table: it
# rewrites nothing already stored, unlike dropping and recreating the table
# would.
_SCHEMA_V3 = """
ALTER TABLE imported ADD COLUMN mtime REAL;
"""

# Do not edit _SCHEMA_V3 either. `transcripts` shipped assuming every row came
# from Whisper, so it had nowhere to record that a row's word ENDS are upper
# bounds rather than measurements (a caption track gives one instant per token
# and no end at all). Without the column a cached caption transcript is
# indistinguishable from an ASR one on read, and `cuts.tail_for` would extend
# a cut 0.35s past a bound it must stop at — silently, and only on a warm
# cache, which is the worst shape a bug can take. ADD COLUMN rewrites nothing
# already stored; existing rows read back NULL and are treated as "asr", which
# is exactly what they are.
_SCHEMA_V4 = """
ALTER TABLE transcripts ADD COLUMN timing_source TEXT;
"""

# Do not edit _SCHEMA_V4 either. This is the first table here that is not
# per-job: one row per overridden server setting, written by the settings
# endpoint and read at the start of every job. An ABSENT row means "not
# overridden", and that is deliberately different from a row holding "", which
# means "explicitly blank — use the preset's default". Collapsing the two would
# make "reset to environment" and "clear this field" the same button, and they
# are not: one restores QATF_LLM_MODEL, the other asks the preset.
_SCHEMA_V5 = """
CREATE TABLE IF NOT EXISTS settings (
  key        TEXT PRIMARY KEY,
  value      TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
"""

# Do not edit _SCHEMA_V5 either. An edit now records who made it: a person
# (`hand`) or the automatic spelling pass (`spelling`). A hand correction must
# always win, and a spelling fix a person undid must stay undone, so the two
# cannot be one undifferentiated row. The column is `made_by` because BY is an
# SQL keyword. Every row written before this reads back `hand`, which is what
# it is. (The once-per-job spelling marker needs no column: it is an
# `imported` row with kind='spelling'.)
_SCHEMA_V6 = "ALTER TABLE word_edits ADD COLUMN made_by TEXT NOT NULL DEFAULT 'hand';"

# Grants are encrypted with a key kept out of this database. A receipt belongs
# to one render, even if the next render reuses the exact same MP4 name.
_SCHEMA_V7 = """
CREATE TABLE publishing_grants (
  session_hash TEXT PRIMARY KEY,
  encrypted    BLOB NOT NULL,
  expires      INTEGER NOT NULL
);
CREATE TABLE publications (
  job_id      TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  render_id   TEXT NOT NULL,
  name        TEXT NOT NULL,
  platform    TEXT NOT NULL,
  channel_id  TEXT NOT NULL,
  state       TEXT NOT NULL,
  privacy     TEXT NOT NULL,
  publish_at  TEXT,
  remote_id   TEXT,
  error       TEXT,
  PRIMARY KEY (job_id, render_id, name, platform, channel_id)
);
"""

# YouTube clears publishAt after release or cancellation. Keep the last
# requested/confirmed slot for the calendar without claiming it is still live.
_SCHEMA_V8 = """
ALTER TABLE publications ADD COLUMN calendar_at TEXT;
ALTER TABLE publications ADD COLUMN title TEXT NOT NULL DEFAULT '';
UPDATE publications SET calendar_at=publish_at;
"""

#: index -> the SQL that takes the schema from that version to the next.
_MIGRATIONS = [_SCHEMA_V1, _SCHEMA_V2, _SCHEMA_V3, _SCHEMA_V4, _SCHEMA_V5,
               _SCHEMA_V6, _SCHEMA_V7, _SCHEMA_V8]

_local = threading.local()


def _handles() -> dict[str, sqlite3.Connection]:
    if not hasattr(_local, "handles"):
        _local.handles = {}
    return _local.handles


def connect(path: Path) -> sqlite3.Connection:
    """A connection for THIS thread to this database, migrated and ready.

    Cached per (thread, path): callers ask for a connection wherever they need
    one rather than threading a handle through every signature, and the cache
    is what stops that being one `sqlite3.connect` per query."""
    key = str(Path(path).resolve())
    handles = _handles()
    existing = handles.get(key)
    if existing is not None:
        return existing

    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(key, timeout=BUSY_TIMEOUT_MS / 1000)
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        con.execute("PRAGMA foreign_keys=ON")
        _migrate(con)
    except BaseException:
        con.close()
        raise
    handles[key] = con
    return con


def _statements(script: str) -> Iterator[str]:
    """The script's statements one by one. `executescript` would commit whatever
    transaction is open before it runs, which is the one thing a step needs kept."""
    pending = ""
    for piece in re.split(r"(?<=;)", script):
        pending += piece
        if sqlite3.complete_statement(pending):
            yield pending
            pending = ""
    if pending.strip():
        yield pending


def _migrate(con: sqlite3.Connection) -> None:
    """Apply every migration the file has not seen, in one transaction each.

    The version is read again INSIDE each step's write lock. Two threads can open
    the same old file at once, and the one that waited would otherwise repeat the
    step the first has just done: `ADD COLUMN` twice is an error, and it failed the
    job. A step that fails takes all of itself back, version included.

    `PRAGMA user_version` rather than a table of our own: it costs no row, it
    cannot itself be half-written, and it is readable with any sqlite client
    when something has gone wrong.

    If `version` is AHEAD of `len(_MIGRATIONS)` — a database written by a
    newer build of qatf, opened by an older one — the loop never runs
    and this is a silent no-op: nothing is applied, nothing is
    downgraded, and the connection proceeds against whatever tables that newer
    version left behind. That is deliberate, not an oversight: the only
    alternative is refusing to open the file, which turns "downgraded qatf
    once" into a hard outage instead of a possible compatibility hiccup the
    caller may never even hit (a newer migration might have added a column
    nothing older reads). Silently rewriting the file backward would be worse
    still — that is exactly the kind of destructive guess this module refuses
    to make elsewhere (see `read_cache`/`write_cache` in `pipeline.asr`, which
    never merge a correction overlay into the cache for the same reason)."""
    def version() -> int:
        return con.execute("PRAGMA user_version").fetchone()[0]

    while version() < len(_MIGRATIONS):             # current: no lock taken at all
        con.execute("BEGIN IMMEDIATE")
        try:
            index = version()
            if index < len(_MIGRATIONS):
                for statement in _statements(_MIGRATIONS[index]):
                    con.execute(statement)
                con.execute(f"PRAGMA user_version={index + 1}")
        except BaseException:
            con.rollback()
            raise
        con.commit()


@contextmanager
def transaction(path: Path) -> Iterator[sqlite3.Connection]:
    """Run a block inside BEGIN IMMEDIATE, committing on success.

    IMMEDIATE, not the default deferred: the writer lock is taken up front, so
    two concurrent writers queue on `busy_timeout` instead of one discovering
    the conflict at COMMIT and losing its work."""
    con = connect(path)
    con.execute("BEGIN IMMEDIATE")
    try:
        yield con
    except BaseException:
        con.rollback()
        raise
    else:
        con.commit()


def close(path: Path) -> None:
    """Close and forget THIS thread's handle to `path`, if it has one.

    `connect` deliberately caches for the life of the thread — a real win for
    the shared root database, which the same thread revisits constantly. A
    per-job database (the transcript cache under `<work>/qatf.db`) is the
    opposite: opened for one read or write and then not touched again for the
    rest of that thread's life. Left cached, that handle keeps the file open
    indefinitely, and on Windows an open handle blocks `shutil.rmtree` when the
    job is later deleted — including from a thread that never touched the file
    itself, because deleting a directory does not care which thread holds the
    lock inside it. Callers that open a per-job database close it again as soon
    as they are done, rather than leaving it for `connect` to cache away. A
    no-op if this thread never opened `path`."""
    key = str(Path(path).resolve())
    con = _handles().pop(key, None)
    if con is not None:
        con.close()


def close_all() -> None:
    """Close this thread's handles. For tests and shutdown."""
    for con in _handles().values():
        con.close()
    _handles().clear()
