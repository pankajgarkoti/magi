#!/usr/bin/env python3
"""SQLite event storage tests, all on throwaway state dirs. No live model calls.

Proves: emit stores one row; dispatch marks it delivered; undelivered events are read once;
existing JSONL rows migrate with their fields and derived delivered state; consumers
(orch-bus tail/unread and orch's events mirror) read the DB.

  python3 test_event_db.py
"""
import importlib.machinery, importlib.util, json, os, pathlib, subprocess, sys, tempfile, threading, time, types

REPO = pathlib.Path(__file__).resolve().parents[3]
LIB, BIN = REPO / "agent/lib", REPO / "agent/bin"
ORCH_BUS, ORCH = BIN / "orch-bus", BIN / "orch"

d = pathlib.Path(tempfile.mkdtemp(prefix="orch-event-db."))
ENV = dict(os.environ, ORCH_BUS_DIR=str(d), XDG_CONFIG_HOME=str(d),
           ORCH_BUS_ALERT_CMD="/bin/true", BUS_GUARD_ML="0")
os.environ.update(ORCH_BUS_DIR=str(d), XDG_CONFIG_HOME=str(d),
                  ORCH_BUS_ALERT_CMD="/bin/true", BUS_GUARD_ML="0")
sys.path.insert(0, str(LIB))
import events_db as ed  # noqa: E402

fails = []


def check(cond, what):
    print(("  PASS " if cond else "  FAIL ") + what)
    if not cond:
        fails.append(what)


def bus(*args, stdin=None):
    r = subprocess.run([str(ORCH_BUS), *args], input=stdin, capture_output=True, text=True, env=ENV, timeout=30)
    return r.returncode, r.stdout, r.stderr


def conn():
    return ed.open_bus(d)


def nrows(c):
    return c.execute("SELECT COUNT(*) n FROM events").fetchone()["n"]


# ---------------------------------------------------------------- 1. emit
print("\n== 1. orch-bus emit stores one row in SQLite")
code, out, err = bus("emit", "test-db", "round trip", "--json")
check(code == 0, f"emit exited 0 ({err.strip()})")
c = conn()
check(nrows(c) == 1, f"one row stored (got {nrows(c)})")
row = ed.all_rows(c)[0]
ev = ed.event(row)
check(ev["source"] == "test-db" and ev["text"] == "round trip", "source and text preserved")
check(row["delivered"] == 0 and ev["delivered"] is False, "new event starts undelivered")
check(ev.get("at") and ev.get("ts") and ev.get("trust") and ev.get("risk"), "timestamp, trust and risk preserved")
check(not (d / "events.jsonl").exists(), "no JSONL file was written")
c.close()

# ---------------------------------------------------------------- 2. dispatch
print("\n== 2. dispatch delivers once and marks the row delivered")
typed = []
fake = types.ModuleType("magi_agents")
fake.deliver_to_orchestrator = lambda text, wait=30: typed.append(text) or True
sys.modules["magi_agents"] = fake
loader = importlib.machinery.SourceFileLoader("orch_bus", str(ORCH_BUS))
spec = importlib.util.spec_from_loader("orch_bus", loader)
ob = importlib.util.module_from_spec(spec)
loader.exec_module(ob)
threading.Thread(target=ob.dispatch, daemon=True).start()
for _ in range(40):
    if typed:
        break
    time.sleep(0.5)
check(len(typed) == 1, f"event typed once into the orchestrator (got {len(typed)})")
check(typed and typed[0].startswith("[event bus] ") and "round trip" in typed[0], "typed line keeps the [event bus] prefix and text")
c = conn()
check(all(r["delivered"] == 1 for r in ed.all_rows(c)), "row marked delivered after dispatch")
check(ed.undelivered(c) == [], "no undelivered rows remain")
c.close()

# ---------------------------------------------------------------- 3. undelivered read once
print("\n== 3. undelivered rows are read without being consumed, then delivered once")
bus("emit", "test-db", "second")
bus("emit", "test-db", "third")
c = conn()
first = ed.undelivered(c)
second = ed.undelivered(c)
check([e["text"] for e in first] == ["second", "third"], "both new events are undelivered, oldest first")
check(first == second, "a read does not itself consume the rows")
c.close()
for _ in range(50):
    c = conn()
    if not ed.undelivered(c):
        c.close()
        break
    c.close()
    time.sleep(0.5)
c = conn()
check(ed.undelivered(c) == [], "second dispatch consumed the batch")
check(nrows(c) == 3, "no duplicate rows created")
c.close()
check(sum(1 for t in typed if "second" in t or "third" in t) == 1, "second and third were typed in one line, not twice")
check(sum(1 for t in typed if "round trip" in t) == 1, "the first event was not redelivered")

# ---------------------------------------------------------------- 4. migration
print("\n== 4. existing events.jsonl migrates with all fields and derived delivered state")
m = pathlib.Path(tempfile.mkdtemp(prefix="orch-event-migrate."))
rows = [
    {"ts": "01:00", "at": 1000.0, "source": "old-a", "trust": "internal", "risk": "none", "text": "already delivered"},
    {"ts": "01:01", "at": 1001.0, "source": "old-b", "trust": "external", "risk": "high",
     "text": "pending event", "reasons": ["run-command"], "qid": "q-1", "urgent": True},
]
raw = [json.dumps(r).encode() + b"\n" for r in rows]
(m / "events.jsonl").write_bytes(b"".join(raw))
(m / "dispatch.offset").write_text(str(len(raw[0])))
(m / "read.offset").write_text(str(len(raw[0]) + len(raw[1])))
mc = ed.open_bus(m)
mr = ed.all_rows(mc)
check(len(mr) == 2, f"both JSONL rows migrated (got {len(mr)})")
check([r["delivered"] for r in mr] == [1, 0], "dispatch.offset marks the first row delivered, the second pending")
check([r["id"] for r in mr] == [1, 2], "ids are stable and monotonic")
check([r["at"] for r in mr] == [1000.0, 1001.0], "original timestamps preserved")
back = ed.event(mr[1])
check(back["source"] == "old-b" and back["trust"] == "external" and back["risk"] == "high"
      and back["reasons"] == ["run-command"] and back["qid"] == "q-1" and back["urgent"] is True,
      "trust, risk, reasons, qid and urgent survived migration")
check(ed.get_meta(mc, "last_read_id") == "2", "read.offset seeds the unread cursor")
mc.close()
m2 = pathlib.Path(tempfile.mkdtemp(prefix="orch-event-migrate-fallback."))
(m2 / "events.jsonl").write_bytes(b"".join(raw))
m2c = ed.open_bus(m2)
check(all(r["delivered"] == 1 for r in ed.all_rows(m2c)) and ed.get_meta(m2c, "migration_assumed_delivered") == "1",
      "with no offset files, history is marked delivered and the choice is recorded")
m2c.close()

# ---------------------------------------------------------------- 5. consumers
print("\n== 5. consumers read the SQLite DB")
code, out, err = bus("tail", "1")
check(code == 0 and "third" in out, "`orch-bus tail` prints the DB row as JSON")
code, out, err = bus("unread")
check(code == 0 and "third" in out, "`orch-bus unread` prints DB events")
code, out, err = bus("unread")
check(out.strip() == "(no new events)", "a second unread advances the cursor in the DB")
lo = importlib.machinery.SourceFileLoader("orchmod", str(ORCH))
spec = importlib.util.spec_from_loader("orchmod", lo)
orchmod = importlib.util.module_from_spec(spec)
lo.exec_module(orchmod)
orchmod.STATE = d  # live code uses ~/.local/state/orchestrator; point the test at the temp DB
mirror = orchmod.bus_events()
check(len(mirror) == 3 and any(e.get("text") == "third" for e in mirror), "orch's events mirror reads the DB")
check('events.db' in (BIN / "orch").read_text() and 'events.jsonl' in (BIN / "orch").read_text(),
      "orch keeps the JSONL path only as a migration source")

print(f"\n{'ALL PASS' if not fails else str(len(fails)) + ' FAILED: ' + '; '.join(fails)}  (state dir {d})")
sys.exit(1 if fails else 0)
