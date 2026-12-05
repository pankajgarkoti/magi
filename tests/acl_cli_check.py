#!/usr/bin/env python3
"""Integration check for MAGI's orch ACL gate with an isolated HOME.

No live symlinks, units, tmux server or real ledger are touched. Each scenario
loads a fresh orch module after pointing HOME/ORCH_NOTES at a temp dir, stubs the
kernel-fact collector and the bus, then runs a real command through orch.main().
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile

BASE = pathlib.Path(__file__).resolve().parent.parent
ORCH = BASE / "agent" / "bin" / "orch"
BUS = BASE / "agent" / "bin" / "orch-bus"

results = []


def record(name, ok, detail):
    results.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")


def pane_facts(cwd, pane, sid):
    return {"pid": 4242, "proc_session": 7, "tty_nr": 34816, "proc_start": 901,
            "cwd": cwd, "pane_id": pane, "pane_pid": 4200, "pane_tty": "/dev/pts/3",
            "pane_tty_rdev": 34816, "pane_pid_start": 800, "pane_session": 7,
            "pane_cwd": cwd, "sid": sid, "env": {}, "from_arg": None}


def harness_facts(cwd, sid):
    return {"kind": "harness", "pid": 5000, "proc_session": 20, "tty_nr": 7, "proc_start": 700,
            "cwd": cwd, "ancestors": [{"pid": 100, "start_ticks": 5, "comm": "opencode"}],
            "sid": sid, "pane_id": None, "env": {}, "from_arg": None}


def run(tmp, scenario, argv, facts, setup, stub_hook=False):
    """Fresh orch import in an isolated HOME; return (rc, stdout, stderr, bus_calls)."""
    notes = tmp / "notes"
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp),
           "ORCH_NOTES": str(notes), "XDG_DATA_HOME": str(tmp / "data"),
           "XDG_STATE_HOME": str(tmp / "state"), "XDG_CONFIG_HOME": str(tmp / "config")}
    old = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    sys.path.insert(0, str(BASE / "agent" / "lib"))
    loader = importlib.machinery.SourceFileLoader(f"orch_{scenario}", str(ORCH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    bus_calls = []
    mod.bus = lambda source, text, key=None: bus_calls.append((source, text, key))
    mod.sync = lambda *a, **k: None
    mod.acl_facts = lambda: facts
    if stub_hook:
        mod.start_hook = lambda a: 0
    c = mod.db()
    setup(c)
    c.commit()
    c.close()
    out, err = io.StringIO(), io.StringIO()
    code = 0
    old_argv = sys.argv
    sys.argv = ["orch", *argv]
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            mod.main()
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 2
    sys.argv = old_argv
    for k, v in old.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    return code, out.getvalue(), err.getvalue(), bus_calls


def bind(c, name, b):
    c.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)",
              (f"acl.bind.{name}", json.dumps(b)))


def agent_row(c, name, pane, role, sid, cwd):
    c.execute("INSERT INTO agents(name,pane,cwd,role,session_id,status,started_at,updated_at) "
              "VALUES(?,?,?,?,?,'running',?,?)", (name, pane, cwd, role, sid, "2026-12-05T12:00:00+05:30",
                                                  "2026-12-05T12:00:00+05:30"))


def main():
    for label in ("orchestrator", "orch-other-cwd", "orch-stale-server", "agent", "operator",
                  "copied-sid", "forged-env", "silent-allow", "stale-agent-read",
                  "stale-agent-elevated", "system-thread", "hook-trusted", "hook-agent"):
        with tempfile.TemporaryDirectory(prefix="magi-orch-acl-") as td:
            tmp = pathlib.Path(td)
            notes = tmp / "notes"
            cwd = str(notes)

            if label == "orchestrator":
                f = harness_facts(cwd, "ses_orch")
                def setup(c):
                    bind(c, "orchestrator-harness",
                         {"kind": "harness", "name": "orchestrator-harness", "role": "orchestrator",
                          "cwd": cwd, "sid": "ses_orch", "server": [{"pid": 100, "start_ticks": 5}]})
                argv, expect = ["status"], 0
            elif label == "orch-other-cwd":
                # Same live opencode server tuple, different working directory and
                # session id: the orchestrator harness must still resolve.
                elsewhere = str(tmp / "elsewhere")
                f = harness_facts(elsewhere, "ses_elsewhere")
                def setup(c):
                    bind(c, "orchestrator-harness",
                         {"kind": "harness", "name": "orchestrator-harness", "role": "orchestrator",
                          "cwd": cwd, "sid": "ses_orch", "server": [{"pid": 100, "start_ticks": 5}]})
                argv, expect = ["status"], 0
            elif label == "orch-stale-server":
                # Changed cwd plus a stale server tuple: binding must deny.
                f = harness_facts(str(tmp / "elsewhere"), "ses_elsewhere")
                f["ancestors"][0]["start_ticks"] = 99
                def setup(c):
                    bind(c, "orchestrator-harness",
                         {"kind": "harness", "name": "orchestrator-harness", "role": "orchestrator",
                          "cwd": cwd, "sid": "ses_orch", "server": [{"pid": 100, "start_ticks": 5}]})
                argv, expect = ["status"], 2
            elif label == "agent":
                f = pane_facts(cwd, "%9", "ses_A")
                def setup(c):
                    bind(c, "ashA", {"kind": "pane", "name": "ashA", "pane_id": "%9",
                                     "tty_nr": 34816, "pane_tty_rdev": 34816, "pane_pid_start": 800,
                                     "proc_session": 7, "cwd": cwd, "sid": "ses_A", "role": "agent"})
                    agent_row(c, "ashA", "%9", "agent", "ses_A", cwd)
                argv, expect = ["status"], 0
            elif label == "operator":
                f = pane_facts(cwd, "%12", "ses_O")
                def setup(c):
                    bind(c, "op1", {"kind": "pane", "name": "op1", "pane_id": "%12",
                                    "tty_nr": 34816, "pane_tty_rdev": 34816, "pane_pid_start": 800,
                                    "proc_session": 7, "cwd": cwd, "sid": "ses_O", "role": "operator"})
                    agent_row(c, "op1", "%12", "operator", "ses_O", cwd)
                argv, expect = ["status"], 0
            elif label == "copied-sid":
                # SID of another agent copied onto pane %11: the binding's SID differs.
                f = pane_facts(cwd, "%11", "ses_A")
                def setup(c):
                    bind(c, "ashB", {"kind": "pane", "name": "ashB", "pane_id": "%11",
                                     "tty_nr": 34816, "pane_tty_rdev": 34816, "pane_pid_start": 800,
                                     "proc_session": 7, "cwd": cwd, "sid": "ses_B", "role": "agent"})
                    agent_row(c, "ashB", "%11", "agent", "ses_B", cwd)
                argv, expect = ["status"], 2
            elif label == "forged-env":
                f = pane_facts(cwd, "%9", "ses_A")
                f["env"] = {"ORCH_ACTOR": "orchestrator", "TMUX_PANE": "%12"}
                f["from_arg"] = "owner"
                def setup(c):
                    bind(c, "ashA", {"kind": "pane", "name": "ashA", "pane_id": "%9",
                                     "tty_nr": 34816, "pane_tty_rdev": 34816, "pane_pid_start": 800,
                                     "proc_session": 7, "cwd": cwd, "sid": "ses_A", "role": "agent"})
                    agent_row(c, "ashA", "%9", "agent", "ses_A", cwd)
                argv, expect = ["spawn", "x", str(tmp / "code"), "brief.md"], 2
            elif label in ("stale-agent-read", "stale-agent-elevated"):
                # Pane start ticks no longer match the trusted binding. Reads stay
                # available with the binding's name; elevated work still denies.
                f = pane_facts(cwd, "%9", "ses_A")
                f["pane_pid_start"] = 999
                def setup(c):
                    bind(c, "ashA", {"kind": "pane", "name": "ashA", "pane_id": "%9",
                                     "tty_nr": 34816, "pane_tty_rdev": 34816, "pane_pid_start": 800,
                                     "proc_session": 7, "cwd": cwd, "sid": "ses_A", "role": "agent"})
                argv = ["agents"] if label == "stale-agent-read" else ["spawn", "x", str(tmp / "code"), "brief.md"]
                expect = 0 if label == "stale-agent-read" else 2
            elif label == "system-thread":
                f = harness_facts(cwd, "ses_H")
                def setup(c):
                    bind(c, "system-harness",
                         {"kind": "harness", "name": "system-harness", "role": "system",
                          "cwd": cwd, "sid": "ses_H", "server": [{"pid": 100, "start_ticks": 5}]})
                argv, expect = ["thread", "count"], 0
            elif label == "hook-trusted":
                # Detached start-check: stale kernel server, but a trusted harness
                # binding still claims the role. It must not be denied.
                f = harness_facts(cwd, "ses_orch")
                def setup(c):
                    bind(c, "orchestrator-harness",
                         {"kind": "harness", "name": "orchestrator-harness", "role": "orchestrator",
                          "cwd": cwd, "sid": "ses_orch", "server": [{"pid": 100, "start_ticks": 99}]})
                argv, expect = ["_startcheck", "ashA", "%9", "brief.md"], 0
            elif label == "hook-agent":
                f = pane_facts(cwd, "%9", "ses_A")
                def setup(c):
                    bind(c, "ashA", {"kind": "pane", "name": "ashA", "pane_id": "%9",
                                     "tty_nr": 34816, "pane_tty_rdev": 34816, "pane_pid_start": 800,
                                     "proc_session": 7, "cwd": cwd, "sid": "ses_A", "role": "agent"})
                    agent_row(c, "ashA", "%9", "agent", "ses_A", cwd)
                argv, expect = ["_startcheck", "ashA", "%9", "brief.md"], 2
            else:  # silent-allow: an elevated command the orchestrator may run
                f = harness_facts(cwd, "ses_orch")
                def setup(c):
                    bind(c, "orchestrator-harness",
                         {"kind": "harness", "name": "orchestrator-harness", "role": "orchestrator",
                          "cwd": cwd, "sid": "ses_orch", "server": [{"pid": 100, "start_ticks": 5}]})
                argv, expect = ["system"], 0

            code, out, err, bus_calls = run(tmp, label, argv, f, setup,
                                            stub_hook=label in ("hook-trusted", "hook-agent"))
            if label in ("orchestrator", "orch-other-cwd", "agent", "operator"):
                record(f"read status as {label}", code == expect and "ORCH STATUS" in out and not err,
                       f"rc={code}, status={'ORCH STATUS' in out}, stderr={err.strip()!r}")
            elif label == "orch-stale-server":
                record("orchestrator stale server denies", code == expect and "DENY" in err,
                       f"rc={code}, stderr={err.strip()!r}")
            elif label == "stale-agent-read":
                record("stale agent read allowed", code == expect and "DENY" not in err,
                       f"rc={code}, stderr={err.strip()!r}")
            elif label == "stale-agent-elevated":
                record("stale agent elevated denies", code == expect and "DENY" in err,
                       f"rc={code}, stderr={err.strip()!r}")
            elif label == "system-thread":
                record("system may read threads", code == expect and "DENY" not in err,
                       f"rc={code}, out={out.strip()!r}, stderr={err.strip()!r}")
            elif label == "copied-sid":
                record("copied SID denies", code == expect and "DENY" in err,
                       f"rc={code}, stderr={err.strip()!r}")
            elif label == "forged-env":
                denied = code == expect and "DENY" in err
                keyed = bool(bus_calls) and all(k == t for _, t, k in bus_calls)
                record("forged env still denies", denied and keyed,
                       f"rc={code}, stderr={err.strip()!r}, bus_keyed={keyed}")
            elif label == "hook-trusted":
                record("trusted detached hook allowed", code == expect and "DENY" not in err,
                       f"rc={code}, stderr={err.strip()!r}")
            elif label == "hook-agent":
                record("untrusted hook denied", code == expect and "DENY" in err,
                       f"rc={code}, stderr={err.strip()!r}")
            else:
                allows = [t for _, t, _ in bus_calls if t.startswith("ALLOW ")]
                record("no ALLOW bus lines", code == expect and not allows,
                       f"rc={code}, allow_lines={len(allows)}, bus_calls={len(bus_calls)}")

    # Real bus dedupe: two emits with the same key must leave one event.
    with tempfile.TemporaryDirectory(prefix="magi-orch-bus-") as td:
        env = dict(os.environ, ORCH_BUS_DIR=td)
        text = "DENY caller=? role=? cmd=decide target=x"
        for _ in range(2):
            subprocess.run([sys.executable, str(BUS), "emit", "orch-acl", text, "--key", text],
                           env=env, capture_output=True, timeout=10)
        lines = [l for l in (pathlib.Path(td) / "events.jsonl").read_text().splitlines() if text in l]
        record("DENY dedupe on bus", len(lines) == 1, f"events with same denial: {len(lines)}")

    bad = [n for n, ok, _ in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} checks passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
