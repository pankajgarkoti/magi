#!/usr/bin/env python3
"""orch's events mirror must not drop rows when a bus id collides with an old ledger line_no.

The ledger's events.line_no is UNIQUE and holds a pre-SQLite monotonic counter, so low bus ids
are already occupied. sync() must keep that counter and use bus ids only as its read cursor.

  python3 test_mirror_no_collision.py
"""
import os, pathlib, sqlite3, subprocess, sys, tempfile

REPO = pathlib.Path(__file__).resolve().parents[3]
BIN = REPO / "agent/bin"
state = pathlib.Path(tempfile.mkdtemp(prefix="orch-mirror-state."))
notes = pathlib.Path(tempfile.mkdtemp(prefix="orch-mirror-notes."))
env = dict(os.environ, ORCH_BUS_DIR=str(state), ORCH_NOTES=str(notes),
           ORCH_BUS_ALERT_CMD="/bin/true", BUS_GUARD_ML="0", XDG_CONFIG_HOME=str(state))


def run(*args):
    return subprocess.run([str(BIN / args[0]), *args[1:]], capture_output=True, text=True,
                          env=env, timeout=60)


ledger = notes / "orchestrator/orch.db"
assert run("orch", "init").returncode == 0, "orch init failed"
c = sqlite3.connect(ledger)
# A 2019-era ledger row already owns line_no 1 and 2: the two bus ids we are about to emit.
c.executemany("INSERT OR IGNORE INTO events(day,ts,source,text,line_no) VALUES(?,?,?,?,?)",
              [("2026-01-01", "00:00", "old", "old row one", 1),
               ("2026-01-01", "00:00", "old", "old row two", 2)])
c.commit(); c.close()

for text in ("mirror marker alpha", "mirror marker beta"):
    r = run("orch-bus", "emit", "test-mirror", text)
    assert r.returncode == 0, f"emit failed: {r.stderr}"
r = run("orch", "sync")
assert r.returncode == 0, f"sync failed: {r.stderr}"
c = sqlite3.connect(ledger)
rows = c.execute("SELECT text,line_no FROM events WHERE text LIKE 'mirror marker %' ORDER BY line_no").fetchall()
meta = c.execute("SELECT v FROM meta WHERE k='bus_last_id'").fetchone()
c.close()
print("mirrored:", rows, "bus_last_id:", meta)
ok = (len(rows) == 2 and {r[0] for r in rows} == {"mirror marker alpha", "mirror marker beta"}
      and all(r[1] > 2 for r in rows) and meta and int(meta[0]) == 2)
print("MIRROR NO-COLLISION:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
