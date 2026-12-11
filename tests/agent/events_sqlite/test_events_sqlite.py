#!/usr/bin/env python3
"""Storage-only checks for the orch-bus SQLite migration, on throwaway state dirs.
No live model calls and no real services are touched.

  python3 test_events_sqlite.py

Proves: emit writes one row, dispatch marks delivered, undelivered events are read
once, JSONL rows migrate with delivered derived from the old offsets, and the
orch-bus / orch consumers read the database.
"""
import importlib.machinery, importlib.util, json, os, pathlib, subprocess, sys, tempfile, types

REPO = pathlib.Path(__file__).resolve().parents[3]
BIN = REPO / "agent/bin"
ENV_BASE = dict(os.environ, ORCH_BUS_ALERT_CMD="/bin/true", BUS_GUARD_ML="0")
fails = []


def check(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


def step(title):
    print("\n== " + title)


# ---------- temp state dir and the real orch-bus module, with a fake adapter ----------
d = pathlib.Path(tempfile.mkdtemp(prefix="events-sqlite."))
ENV = dict(ENV_BASE, ORCH_BUS_DIR=str(d), XDG_CONFIG_HOME=str(d))
os.environ.update(ENV)
delivered_to_chat = []


def accept(msg, wait=30):
    delivered_to_chat.append(msg)
    return True


fake = types.ModuleType("magi_agents")
fake.deliver_to_orchestrator = accept
sys.modules["magi_agents"] = fake
loader = importlib.machinery.SourceFileLoader("orch_bus", str(BIN / "orch-bus"))
spec = importlib.util.spec_from_loader("orch_bus", loader)
ob = importlib.util.module_from_spec(spec)
loader.exec_module(ob)
ob.time.sleep = lambda _s: None      # no 3 s / 15 s waits in the test
E = ob.events_db


def run(*args, env=None):
    return subprocess.run([str(BIN / args[0]), *args[1:]], capture_output=True, text=True,
                          env=env or ENV, timeout=60)


def rows(c):
    return c.execute("SELECT * FROM events ORDER BY id").fetchall()

# ---------- 1. emit stores exactly one row ----------
step("1. emit stores one row in SQLite, nothing in events.jsonl")
c = E.open_bus(d)
ev, code = ob.bus_store.Bus(d).emit("test-bus", "one row")
row = rows(c)
check(code == 0 and len(row) == 1, f"one row after emit (got {len(row)}, code {code})")
check(row[0]["source"] == "test-bus" and row[0]["text"] == "one row", "source and text preserved")
check(row[0]["at"] and row[0]["ts"], "original timestamp (at) and display time (ts) stored")
check(row[0]["trust"] == "internal" and row[0]["risk"] == "none", "guard trust/risk preserved")
check(row[0]["delivered"] == 0, "new event starts undelivered")
check(json.loads(row[0]["raw"])["text"] == "one row", "raw keeps the complete original event")
check(not (d / "events.jsonl").exists(), "events.jsonl was not written")

# ---------- 2. dispatch marks delivered, undelivered events are read once ----------
step("2. dispatch reads undelivered once and marks delivered")
consumed, retry = ob.dispatch_pass(c, accept)
check(consumed and not retry, "first dispatch consumed the pending row")
check(len(delivered_to_chat) == 1 and "test-bus: one row" in delivered_to_chat[0],
      "event delivered in the same [event bus] line as before")
check(rows(c)[0]["delivered"] == 1, "row marked delivered")
consumed2, _ = ob.dispatch_pass(c, accept)
check(not consumed2 and len(delivered_to_chat) == 1, "second dispatch finds nothing and delivers nothing")
check(E.undelivered(c) == [], "no undelivered rows remain")

step("2b. a failed delivery keeps the event queued")
b = ob.bus_store.Bus(d)
b.emit("test-bus", "retry me")
_, retry = ob.dispatch_pass(c, lambda *_a, **_kw: False)
check(retry and len(E.undelivered(c)) == 1, "busy orchestrator: event stays undelivered")
ob.dispatch_pass(c, accept)
check(E.undelivered(c) == [], "retry after the orchestrator is idle consumes it")
c.close()

# ---------- 3. JSONL rows migrate ----------
step("3. existing events.jsonl migrates once, delivered derived from dispatch.offset")
m = pathlib.Path(tempfile.mkdtemp(prefix="events-migrate."))
lines = []
for i in range(3):
    e = {"ts": f"09:0{i}", "at": 1796960000 + i, "source": f"old-{i}", "text": f"historical {i}",
         "trust": "internal", "risk": "none", "reasons": ["r" + str(i)], "qid": None if i < 2 else "q1",
         "held": bool(i == 2), "urgent": bool(i == 1), "extra-field": "keep-me"}
    lines.append(json.dumps(e, ensure_ascii=False) + "\n")
(m / "events.jsonl").write_text("".join(lines))
ends = []
pos = 0
for line in lines:
    pos += len(line.encode())
    ends.append(pos)
(m / "dispatch.offset").write_text(str(ends[1]))   # first two already dispatched
(m / "read.offset").write_text(str(ends[0]))       # first one already read
mc = E.open_bus(m)
mr = rows(mc)
check(len(mr) == 3, f"3 JSONL rows migrated (got {len(mr)})")
check([r["source"] for r in mr] == ["old-0", "old-1", "old-2"], "order and ids are monotonic")
check([r["delivered"] for r in mr] == [1, 1, 0], "delivered derived from dispatch.offset")
check(mr[0]["at"] == 1796960000 and mr[0]["trust"] == "internal", "timestamp and guard fields preserved")
check(json.loads(mr[0]["raw"])["extra-field"] == "keep-me", "unknown fields preserved in raw")
check(E.get_meta(mc, "last_read_id") == "1", "unread marker derived from read.offset")
again = E.open_bus(m)
check(len(rows(again)) == 3, "reopening does not duplicate migrated rows")
again.close()
with (m / "events.jsonl").open("a") as fh:
    fh.write(json.dumps({"ts": "09:03", "at": 1796960010, "source": "old-3", "text": "append",
                         "trust": "internal", "risk": "none"}) + "\n")
mc2 = E.open_bus(m)
check(len(rows(mc2)) == 4, "new JSONL lines are migrated incrementally")
mc2.close()

# ---------- 4. consumers read the DB ----------
step("4. orch-bus tail / unread and the orch mirror read SQLite")
r = run("orch-bus", "tail", "2")
check(r.returncode == 0 and "retry me" in r.stdout and "one row" in r.stdout,
      "orch-bus tail prints raw JSON from the DB")
check("historical 0" not in r.stdout, "tail is limited to the last 2 rows")
r = run("orch-bus", "unread")
check(r.returncode == 0 and "test-bus:" in r.stdout, "orch-bus unread prints formatted DB rows")
r2 = run("orch-bus", "unread")
check("(no new events)" in r2.stdout, "unread advances its last_read_id marker")
notes = d / "notes-env"
notes.mkdir(exist_ok=True)
r = run("orch", "sync", env=dict(ENV, ORCH_NOTES=str(notes)))
ledger = notes / "orchestrator/orch.db"
mirrored = 0
if ledger.exists():
    import sqlite3
    lc = sqlite3.connect(f"file:{ledger}?mode=ro", uri=True)
    mirrored = lc.execute("SELECT count(*) FROM events WHERE text IN ('one row','retry me')").fetchone()[0]
    lc.close()
check(r.returncode == 0 and mirrored == 2, f"orch sync mirrors DB events into the ledger (got {mirrored})")
code = "\n".join(p.read_text(errors="replace")
                 for p in (BIN / "orch-bus", BIN / "orch", REPO / "agent/lib/bus_store.py"))
check(not any(s in code for s in ("BUS.read_text(", "BUS.read_bytes(", "BUS.open(",
                                   "self.bus.read_text(", "self.bus.open(")),
      "active bus code no longer opens events.jsonl")

print("\n" + ("ALL PASS" if not fails else f"{len(fails)} FAILED: " + ", ".join(fails)))
sys.exit(1 if fails else 0)
