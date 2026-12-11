#!/usr/bin/env python3
"""Two concurrent orch-bus dispatchers must deliver one nudge exactly once.

No live model calls and no services: each worker is a subprocess that imports the real
orch-bus, replaces only magi_agents.deliver_to_orchestrator with a file-appending fake,
and calls the locked dispatch claim once. The unlocked control proves the test would catch
the original duplicate-delivery bug.

  python3 test_dispatch_lock.py
"""
import importlib.machinery, importlib.util, json, os, pathlib, subprocess, sys, tempfile

REPO = pathlib.Path(__file__).resolve().parents[3]
BIN = REPO / "agent/bin"
LIB = REPO / "agent/lib"
sys.path.insert(0, str(LIB))
import bus_store  # noqa: E402
import events_db  # noqa: E402

fails = []


def check(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        fails.append(what)


WORKER = r'''
import importlib.machinery, importlib.util, os, pathlib, sys, time, types
d = pathlib.Path(os.environ["ORCH_BUS_DIR"])
log = d / "delivered.log"

fake = types.ModuleType("magi_agents")
def deliver(msg, wait=30):
    with log.open("a") as f:
        f.write(msg + "\n")
    time.sleep(0.3)          # widen the window inside the claimed section
    return True
fake.deliver_to_orchestrator = deliver
sys.modules["magi_agents"] = fake

loader = importlib.machinery.SourceFileLoader("orch_bus", sys.argv[1])
ob = importlib.util.module_from_spec(importlib.util.spec_from_loader("orch_bus", loader))
loader.exec_module(ob)
c = ob.events_db.open_bus(d)
fn = ob.dispatch_pass_locked if sys.argv[2] == "locked" else ob.dispatch_pass
fn(c, deliver)
c.close()
'''


def run_pair(state_dir, mode):
    """Emit one nudge, then race two dispatch processes using `mode`."""
    c = events_db.open_bus(state_dir)
    bus_store.Bus(state_dir).emit("nudge", "one nudge, two dispatchers")
    c.close()
    env = dict(os.environ, ORCH_BUS_DIR=str(state_dir), XDG_CONFIG_HOME=str(state_dir),
               ORCH_BUS_ALERT_CMD="/bin/true", BUS_GUARD_ML="0")
    worker = state_dir / "worker.py"
    worker.write_text(WORKER)
    procs = [subprocess.Popen([sys.executable, str(worker), str(BIN / "orch-bus"), mode],
                              env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
             for _ in range(2)]
    errs = []
    for p in procs:
        _out, err = p.communicate(timeout=40)
        if p.returncode != 0:
            errs.append(err.decode(errors="replace"))
    log = state_dir / "delivered.log"
    lines = log.read_text().splitlines() if log.exists() else []
    c = events_db.open_bus(state_dir)
    rows = events_db.all_rows(c)
    delivered = sum(r["delivered"] for r in rows)
    c.close()
    return lines, len(rows), delivered, errs


print("== control: no lock, two dispatchers deliver the same batch twice")
a = pathlib.Path(tempfile.mkdtemp(prefix="orch-lock-ctrl."))
lines, nrows, delivered, errs = run_pair(a, "unlocked")
check(not errs, f"control workers ran clean ({errs})")
check(len(lines) == 2, f"unlocked control reproduces the duplicate (got {len(lines)} deliveries)")
check(nrows == 1 and delivered == 1, "one nudge is still one row")

print("\n== fix: exclusive flock on dispatch.lock, two dispatchers claim the batch once")
b = pathlib.Path(tempfile.mkdtemp(prefix="orch-lock-fix."))
lines, nrows, delivered, errs = run_pair(b, "locked")
check(not errs, f"locked workers ran clean ({errs})")
check(len(lines) == 1, f"exactly one delivery for one nudge (got {len(lines)})")
check("one nudge, two dispatchers" in lines[0] if lines else False,
      "the delivered line is the nudge")
check(nrows == 1 and delivered == 1, "one row, marked delivered exactly once")
check((b / "dispatch.lock").exists(), "the exclusive claim file is on disk")

print("\n" + ("ALL PASS" if not fails else f"{len(fails)} FAILED: " + ", ".join(fails)))
sys.exit(1 if fails else 0)
