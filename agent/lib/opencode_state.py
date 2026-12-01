#!/usr/bin/env python3
"""Shared read-only helpers for the agent layer (default agent: opencode).

Everything here answers one question for the orchestrator's tools: which
opencode session runs in which tmux pane, and how long has it been idle?

Two sources, in order of trust:
  - the pane's own command line: agents started by `orch spawn` carry their
    generated session id as `-s <id>`, so a resume never depends on a server;
  - the local server API (`opencode api`, auth and port handled by the CLI):
    `/api/session` (all sessions, folders, busy/idle times) filtered by
    `/api/session/active` (the ones currently running). Panes started without
    `-s` — the orchestrator itself — are matched by their folder.

Nothing here writes anything; opencode owns its own state.
"""
import json, pathlib, subprocess, time

HOME = pathlib.Path.home()
SID_FILE = HOME / ".local/state/orchestrator/orchestrator-sid"


def api(path):
    """GET <path> from the running opencode server, parsed JSON or None."""
    try:
        r = subprocess.run(["opencode", "api", "get", path], capture_output=True, text=True, timeout=10)
        return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None
    except Exception:
        return None


def sessions():
    d = api("/api/session") or {}
    data = d.get("data") if isinstance(d, dict) else d
    return data or []


def running_ids():
    d = api("/api/session/active") or {}
    data = d.get("data", {}) if isinstance(d, dict) else {}
    return {k for k, v in data.items() if isinstance(v, dict) and v.get("type") == "running"}


def running_sessions():
    """Running sessions, oldest first by update time."""
    ids = running_ids()
    out = [s for s in sessions() if s.get("id") in ids]
    out.sort(key=lambda s: ((s.get("time") or {}).get("updated") or 0))
    return out


def session_for_dir(cwd):
    """The most recently updated RUNNING session whose folder is cwd (a pane
    started without -s, e.g. the orchestrator window), or None."""
    best, best_t = None, -1
    for s in running_sessions():
        d = (s.get("location") or {}).get("directory")
        t = (s.get("time") or {}).get("updated") or 0
        if d == cwd and t > best_t:
            best, best_t = s, t
    return best


def _children():
    kids = {}
    for p in pathlib.Path("/proc").iterdir():
        if not p.name.isdigit():
            continue
        try:
            ppid = int((p / "stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        kids.setdefault(ppid, []).append(int(p.name))
    return kids


def pane_agent(pane_pid):
    """The opencode process at or below pane_pid: its -s/--session id, --auto
    flag, start time; or None if the pane runs no agent."""
    kids = _children()
    queue = [pane_pid]
    while queue:
        pid = queue.pop(0)
        try:
            comm = pathlib.Path(f"/proc/{pid}/comm").read_text().strip()
        except OSError:
            continue
        if comm == "opencode":
            try:
                argv = [a.decode(errors="replace") for a in
                        pathlib.Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if a]
            except OSError:
                argv = []
            sid, flags = None, []
            i = 1
            while i < len(argv):
                a = argv[i]
                key = a.split("=", 1)[0]
                if key in ("-s", "--session"):
                    sid = a.split("=", 1)[1] if "=" in a else (argv[i + 1] if i + 1 < len(argv) else None)
                elif key == "--auto":
                    flags.append("--auto")
                i += 1
            try:
                started = pathlib.Path(f"/proc/{pid}").stat().st_ctime
            except OSError:
                started = time.time()
            return {"pid": pid, "session_id": sid, "flags": flags, "started_at": started}
        queue += kids.get(pid, [])
    return None


def pane_session(pane_pid, pane_cwd):
    """(session_id, flags) for the agent in a pane: its own -s if it has one,
    else the running session that matches the pane's folder."""
    ag = pane_agent(pane_pid)
    if ag and ag.get("session_id"):
        return ag["session_id"], ag.get("flags") or []
    s = session_for_dir(pane_cwd)
    if s:
        return s.get("id"), (ag or {}).get("flags") or []
    return None, (ag or {}).get("flags") or []


def idle_ms(session):
    t = session.get("time") or {}
    stamp = t.get("idle") or t.get("updated") or time.time() * 1000
    return max(0.0, time.time() * 1000 - float(stamp))


def read_sid_file():
    try:
        sid = SID_FILE.read_text().strip()
        return sid if sid.startswith("ses_") else None
    except OSError:
        return None


def write_sid_file(sid):
    if sid and sid.startswith("ses_"):
        try:
            SID_FILE.parent.mkdir(parents=True, exist_ok=True)
            SID_FILE.write_text(sid + "\n")
        except OSError:
            pass
