"""events_db: SQLite storage for the orchestrator event bus.

The bus used to be an append-only JSONL file at ``<state>/events.jsonl``. It is now
a SQLite database at ``<state>/events.db``. The old file is kept as a migration
source only; nothing writes to it after migration.

Schema notes:
  id         stable monotonic id, replaces byte offsets for readers and dispatch
  at         the original event timestamp (epoch seconds, may be NULL in old rows)
  raw        the complete original JSON object, so no event field is ever lost
  delivered  integer boolean, 0 until dispatch consumes the event, 1 afterwards

Every reader opens the DB through ``open_bus()``, which migrates any remaining
JSONL lines exactly once (tracked by the ``migrated_bytes`` meta key). The
initial delivered state comes from ``dispatch.offset``; ``read.offset`` seeds the
``last_read_id`` marker used by ``orch-bus unread``.
"""
import json, os, pathlib, sqlite3

DB_NAME = "events.db"
JSONL_NAME = "events.jsonl"

SCHEMA = """
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at REAL,
  ts TEXT,
  source TEXT,
  text TEXT,
  trust TEXT,
  risk TEXT,
  reasons TEXT,
  qid TEXT,
  held INTEGER NOT NULL DEFAULT 0,
  breaker TEXT,
  delivered INTEGER NOT NULL DEFAULT 0,
  urgent INTEGER NOT NULL DEFAULT 0,
  raw TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_delivered ON events(delivered, id);
CREATE INDEX IF NOT EXISTS events_at ON events(at);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


def state_dir():
    """Same state dir rule as the bus: ORCH_BUS_DIR, else XDG_STATE_HOME/orchestrator."""
    d = os.environ.get("ORCH_BUS_DIR")
    if d:
        return pathlib.Path(d)
    return pathlib.Path(os.environ.get("XDG_STATE_HOME", pathlib.Path.home() / ".local/state")) / "orchestrator"


def db_path(d=None):
    return (pathlib.Path(d) if d else state_dir()) / DB_NAME


def connect(path):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(path, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=10000")
    c.executescript(SCHEMA)
    c.commit()
    return c


def get_meta(c, key, default=None):
    row = c.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
    return row["v"] if row else default


def set_meta(c, key, value, commit=True):
    c.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", (key, str(value)))
    if commit:
        c.commit()


def _as_bool(v):
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes")
    return bool(v)


def insert(c, ev, delivered=None, commit=True):
    """Insert one event dict. Returns its id. Keeps all original fields in raw."""
    d = ev.get("delivered") if delivered is None else delivered
    reasons = ev.get("reasons")
    vals = (
        ev.get("at"), ev.get("ts"), ev.get("source"), ev.get("text"),
        ev.get("trust"), ev.get("risk"),
        json.dumps(reasons, ensure_ascii=False) if reasons is not None else None,
        ev.get("qid"), int(_as_bool(ev.get("held"))), ev.get("breaker"),
        int(_as_bool(d)), int(_as_bool(ev.get("urgent"))),
        json.dumps(ev, ensure_ascii=False),
    )
    cur = c.execute(
        "INSERT INTO events(at,ts,source,text,trust,risk,reasons,qid,held,breaker,delivered,urgent,raw) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", vals)
    if commit:
        c.commit()
    return cur.lastrowid


def event(row):
    """Rebuild the event dict from raw, with the authoritative delivered flag."""
    e = json.loads(row["raw"])
    e["delivered"] = bool(row["delivered"])
    if "id" in row.keys():
        e["id"] = row["id"]
    return e


def undelivered(c, limit=None):
    q = "SELECT * FROM events WHERE delivered=0 ORDER BY id"
    if limit is not None:
        q += " LIMIT ?"
        return [event(r) for r in c.execute(q, (int(limit),)).fetchall()]
    return [event(r) for r in c.execute(q).fetchall()]


def mark_delivered(c, ids):
    ids = [int(i) for i in ids]
    if not ids:
        return 0
    c.executemany("UPDATE events SET delivered=1 WHERE id=?", [(i,) for i in ids])
    c.commit()
    return len(ids)


def rows_after(c, last_id=0, limit=None):
    q = "SELECT * FROM events WHERE id>? ORDER BY id"
    args = [int(last_id)]
    if limit is not None:
        q += " LIMIT ?"
        args.append(int(limit))
    return c.execute(q, args).fetchall()


def last_rows(c, n=20):
    return c.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (int(n),)).fetchall()[::-1]


def all_rows(c):
    return c.execute("SELECT * FROM events ORDER BY id").fetchall()


def max_id(c):
    return int((c.execute("SELECT COALESCE(MAX(id),0) m FROM events").fetchone())["m"])


def _offset(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def migrate(c, jsonl, dispatch_offset=None, read_offset=None):
    """Import JSONL rows not yet in the DB. Idempotent and incremental.

    Returns (imported, marked_delivered, left_undelivered). Existing DB rows are
    never touched, so re-running is safe.
    """
    jp = pathlib.Path(jsonl)
    if not jp.exists():
        return (0, 0, 0)
    data = jp.read_bytes()
    start = _offset(get_meta(c, "migrated_bytes", 0), 0)
    if start > len(data):      # source was trimmed or replaced
        start = 0
    chunk = data[start:]
    if not chunk:
        return (0, 0, 0)

    d_off = _offset(dispatch_offset, len(data))
    r_off = _offset(read_offset, 0)
    if dispatch_offset is None:
        # No offset file: mark all historical rows delivered and record that choice.
        set_meta(c, "migration_assumed_delivered", "1", commit=False)
    imported = n_delivered = n_undelivered = 0
    last_delivered_id = 0
    last_read_id = 0
    pos = start
    for raw in chunk.splitlines(keepends=True):
        pos += len(raw)
        try:
            ev = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            continue
        explicit = ev.get("delivered")
        delivered = _as_bool(explicit) if explicit is not None else (pos <= d_off)
        eid = insert(c, ev, delivered=delivered, commit=False)
        imported += 1
        if delivered:
            n_delivered += 1
            last_delivered_id = max(last_delivered_id, eid)
        else:
            n_undelivered += 1
        if pos <= r_off:
            last_read_id = max(last_read_id, eid)

    set_meta(c, "migrated_bytes", str(start + len(chunk)), commit=False)
    if get_meta(c, "last_read_id") is None:
        # With no read.offset, treat imported history as already read so startup never
        # replays it into the orchestrator. With an offset, use the id it maps to.
        set_meta(c, "last_read_id", str(last_read_id if read_offset is not None else max_id(c)), commit=False)
    c.commit()
    return (imported, n_delivered, n_undelivered)


def _read_offset(d, name):
    """Read a legacy byte-offset file. Returns None when it is absent or unreadable."""
    try:
        return int((pathlib.Path(d) / name).read_text().strip())
    except (OSError, ValueError):
        return None


def open_bus(d=None):
    """Open the event DB for a state dir and migrate any pending JSONL rows.

    Delivered state is derived from dispatch.offset (events at or before that byte offset were
    already typed) and the unread cursor from read.offset. If an offset file is missing, history
    is marked delivered and read, and meta records migration_assumed_delivered=1.
    """
    d = pathlib.Path(d) if d else state_dir()
    c = connect(d / DB_NAME)
    migrate(c, d / JSONL_NAME, _read_offset(d, "dispatch.offset"), _read_offset(d, "read.offset"))
    return c
