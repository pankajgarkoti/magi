"""orch_acl: kernel-bound identity and role ACL for MAGI's orch.

Authority comes only from kernel facts: /proc/<pid>/stat (session, controlling tty,
start ticks), the tmux pane list (pane id, pane pid, pane tty, cwd) and the agent's
session id read from its own process arguments or opencode's database. Text supplied
by a caller (environment, ``--from``, a brief, a bus message) is never an identity
source. ``env`` and ``from_arg`` are carried in the facts dict only so tests can
prove that forging them changes nothing.

The ledger `agents.role` column is the policy source. Bindings live in ledger meta
rows ``acl.bind.<name>`` and are written only by trusted paths (first-run init,
spawn, up, tmux-restore, and the orchestrator-only ``orch _acl-refresh``). A stale
or ambiguous binding denies.
"""
import json, os, pathlib, re, sqlite3, subprocess

HOME = pathlib.Path.home()

ROLES = frozenset(("orchestrator", "owner", "system", "operator", "agent"))
FULL = frozenset(("orchestrator", "owner"))
ALL = frozenset(ROLES)
OPERATOR = FULL | {"operator"}
SYSTEM = FULL | {"system"}

# Static command -> allowed roles table. Every command not listed here is unknown
# and therefore denied (fail closed). Subcommand-specific rules live in authorize().
COMMAND_ROLES = {
    # read and report commands: every valid role
    "agent": ALL, "agents": ALL, "thread": ALL, "watches": ALL, "status": ALL,
    "note": ALL, "unfinished": ALL, "log": ALL, "tell": ALL, "orch-bus emit": ALL,
    "help": ALL, "-h": ALL, "--help": ALL,
    # owner decisions and reporting
    "decide": OPERATOR, "deliver": OPERATOR, "nudge": OPERATOR, "watch": OPERATOR | SYSTEM,
    # narrow timer set
    "nudge-threads": SYSTEM, "voice-digest": SYSTEM,
    # orchestrator-only lifecycle, setup and internal hooks
    "spawn": FULL, "kill": FULL, "model": FULL, "restart": FULL, "run": FULL,
    "focus": FULL, "key": FULL, "clear": FULL, "up": FULL, "init": FULL,
    "sync": SYSTEM, "doctor": SYSTEM, "role": FULL, "system": FULL,
    "_acl-refresh": FULL,
}

ELEVATED = frozenset(k for k, v in COMMAND_ROLES.items() if v != ALL)
BINDING_KEYS = ("name", "pane_id", "tty_nr", "pane_tty_rdev", "pane_pid_start",
                "proc_session", "cwd", "sid", "role")
TMUX_FORMAT = "#{pane_id}\t#{pane_pid}\t#{pane_tty}\t#{pane_current_path}\t#{window_name}\t#{window_index}"


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def proc_stat(pid):
    """/proc/<pid>/stat -> ppid (4), session (6), tty_nr (7), starttime (22), or None."""
    try:
        raw = pathlib.Path(f"/proc/{int(pid)}/stat").read_text()
    except (OSError, ValueError):
        return None
    tail = raw[raw.rfind(")") + 2:].split()
    if len(tail) < 20:
        return None
    return {"ppid": _int(tail[1]), "session": _int(tail[3]),
            "tty_nr": _int(tail[4]), "start": _int(tail[19])}


def session_id(pid, cwd):
    """Agent SID from its own process arguments, else opencode's read-only DB."""
    try:
        argv = pathlib.Path(f"/proc/{int(pid)}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace").split()
    except (OSError, ValueError):
        argv = []
    for i, tok in enumerate(argv[:-1]):
        if tok in ("-s", "--session"):
            return argv[i + 1]
    db = pathlib.Path(os.environ.get("XDG_DATA_HOME", HOME / ".local/share")) / "opencode/opencode.db"
    st = proc_stat(pid)
    if not st or st["start"] is None:
        return None
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1)
        row = con.execute("select id from session where directory=? and parent_id is null "
                          "and time_created>=? order by time_created limit 1",
                          (cwd, int((st["start"] - 5) * 1000))).fetchone()
        con.close()
        return row[0] if row else None
    except (OSError, sqlite3.Error):
        return None


def tmux_panes(session, output=None):
    """List panes of a tmux session as dicts; never trusts caller-supplied text."""
    if output is None:
        try:
            r = subprocess.run(["tmux", "list-panes", "-s", "-t", f"={session}",
                                "-F", TMUX_FORMAT], capture_output=True, text=True, timeout=10)
            output = r.stdout if r.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            output = ""
    out = []
    for line in (output or "").splitlines():
        p = line.split("\t")
        if len(p) < 4 or _int(p[1]) is None:
            continue
        out.append({"pane_id": p[0], "pane_pid": int(p[1]), "pane_tty": p[2],
                    "pane_cwd": p[3], "window_name": p[4] if len(p) > 4 else "",
                    "window_index": p[5] if len(p) > 5 else ""})
    return out


def pane_facts(pane_id, pane_pid, pane_tty, pane_cwd):
    """Kernel facts of one pane (also used for trusted rebinding of a pane)."""
    cwd = os.path.realpath(os.path.expanduser(str(pane_cwd or HOME)))
    out = {"pane_id": str(pane_id), "pane_pid": int(pane_pid), "pane_tty": pane_tty,
           "pane_cwd": cwd, "pane_tty_rdev": None, "pane_pid_start": None,
           "pane_session": None, "sid": None}
    try:
        out["pane_tty_rdev"] = os.stat(pane_tty).st_rdev
    except (OSError, TypeError):
        pass
    st = proc_stat(pane_pid)
    if st:
        out["pane_pid_start"] = st["start"]
        out["pane_session"] = st["session"]
    out["sid"] = session_id(int(pane_pid), cwd)
    return out


def service_facts(pid=None, cwd=None, env=None, from_arg=None):
    """Facts for a tty-less trusted service (systemd user timer). Parentage is a kernel fact."""
    pid = int(pid or os.getpid())
    st = proc_stat(pid) or {}
    parent = proc_stat(st.get("ppid")) or {}
    try:
        argv = pathlib.Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace").split()
    except OSError:
        argv = []
    return {"kind": "service", "pid": pid, "ppid": st.get("ppid"),
            "parent_start_ticks": parent.get("start"), "proc_session": st.get("session"),
            "tty_nr": st.get("tty_nr") or 0, "cwd": os.path.realpath(os.path.expanduser(str(cwd or os.getcwd()))),
            "argv": argv, "pane_id": "system", "sid": None,
            "env": dict(env if env is not None else os.environ), "from_arg": from_arg}


def collect_facts(session="magi", pid=None, cwd=None, tmux_output=None, env=None, from_arg=None):
    """Facts for the calling process, bound to a pane only when kernel facts agree.

    A caller cannot choose its pane through env or an argument: the pane is found by
    matching its tty's st_rdev to our tty_nr and its process session to ours. Zero or
    multiple matches leaves the pane fields unset, which resolve_identity denies.
    tty-less callers take the service path and must match a trusted service binding.
    """
    pid = int(pid or os.getpid())
    cwd = os.path.realpath(os.path.expanduser(str(cwd or os.getcwd())))
    st = proc_stat(pid) or {}
    if not st.get("tty_nr"):
        return service_facts(pid, cwd, env, from_arg)
    facts = {"pid": pid, "proc_session": st.get("session"), "tty_nr": st.get("tty_nr"),
             "proc_start": st.get("start"), "cwd": cwd, "pane_id": None, "pane_pid": None,
             "pane_tty": None, "pane_tty_rdev": None, "pane_pid_start": None,
             "pane_session": None, "pane_cwd": None, "sid": None, "window_name": None,
             "env": dict(env if env is not None else os.environ), "from_arg": from_arg}
    matches = []
    for p in tmux_panes(session, tmux_output):
        pf = pane_facts(p["pane_id"], p["pane_pid"], p["pane_tty"], p["pane_cwd"])
        if pf["pane_tty_rdev"] is None or st.get("tty_nr") is None:
            continue
        if pf["pane_tty_rdev"] != st["tty_nr"] or pf["pane_session"] != st.get("session"):
            continue
        matches.append((p, pf))
    if len(matches) == 1:
        p, pf = matches[0]
        for k in ("pane_id", "pane_pid", "pane_tty", "pane_tty_rdev", "pane_pid_start",
                  "pane_session", "pane_cwd", "sid"):
            facts[k] = pf[k]
        facts["window_name"] = p["window_name"]
    return facts


def _resolve_service(facts, agents, bindings):
    """tty-less path: systemd parent, cwd and a cmdline regex anchored to orch."""
    cwd = os.path.realpath(os.path.expanduser(str(facts.get("cwd") or "")))
    ppid, start = _int(facts.get("ppid")), _int(facts.get("parent_start_ticks"))
    cmd = " ".join(str(a) for a in (facts.get("argv") or []))
    if not cwd or ppid is None or start is None or not cmd:
        return None
    candidates = []
    for name, b in (bindings or {}).items():
        if not isinstance(b, dict) or b.get("kind") != "service" or b.get("role") not in ROLES:
            continue
        if os.path.realpath(str(b.get("cwd") or "")) != cwd:
            continue
        if _int(b.get("parent_pid")) != ppid or _int(b.get("parent_start_ticks")) != start:
            continue
        pattern = b.get("cmdline_regex")
        if not pattern:
            continue
        try:
            if re.search(pattern, cmd):  # pattern is anchored to orch's path and subcommands
                candidates.append((name, b))
        except re.error:
            continue
    if len(candidates) != 1:
        return None
    name, b = candidates[0]
    role = b["role"]
    row = next((a for a in (agents or []) if str(a.get("name")) == name), None)
    if row is None or row.get("role") != role:
        return None
    if str(row.get("status") or "running") in ("done", "lost", "ended", "reaped"):
        return None
    if row.get("cwd") and os.path.realpath(str(row["cwd"])) != cwd:
        return None
    return {"name": name, "role": role, "pane": "system", "cwd": cwd, "sid": None,
            "source": "service"}


def resolve_identity(facts, agents, bindings):
    """Resolve facts to a ledger identity, or None (deny).

    ``agents`` is an iterable of dict-like ledger rows (name, pane, cwd, role, status).
    ``bindings`` maps a name to the dict written by a trusted refresh. The caller's
    env and --from are deliberately not consulted.
    """
    if not facts:
        return None
    if facts.get("kind") == "service":
        return _resolve_service(facts, agents, bindings)
    tty, rdev = _int(facts.get("tty_nr")), _int(facts.get("pane_tty_rdev"))
    psess, bsess = _int(facts.get("proc_session")), _int(facts.get("pane_session"))
    start, pane = _int(facts.get("pane_pid_start")), facts.get("pane_id")
    if None in (tty, rdev, psess, bsess, start) or tty != rdev or psess != bsess or not pane:
        return None
    cwd = os.path.realpath(os.path.expanduser(str(facts.get("cwd") or "")))
    if not cwd:
        return None
    sid = facts.get("sid") or None
    candidates = []
    for name, b in (bindings or {}).items():
        if not isinstance(b, dict):
            continue
        if (_int(b.get("tty_nr")) == tty and _int(b.get("pane_tty_rdev")) == rdev
                and _int(b.get("proc_session")) == psess and _int(b.get("pane_pid_start")) == start
                and str(b.get("pane_id")) == str(pane)
                and os.path.realpath(str(b.get("cwd") or "")) == cwd
                and (b.get("sid") or None) == sid):
            candidates.append((name, b))
    if len(candidates) != 1:  # no binding, or an ambiguous one: fail closed
        return None
    name, b = candidates[0]
    role = b.get("role")
    if role not in ROLES:  # unknown role fails closed
        return None
    row = next((a for a in (agents or []) if str(a.get("name")) == name
                and str(a.get("pane") or "") == str(pane)), None)
    if row is None or row.get("role") != role:  # ledger is the policy source
        return None
    row_sid = row.get("session_id")
    if row_sid and str(row_sid) != str(sid):  # ledger SID cross-check
        return None
    if str(row.get("status") or "running") in ("done", "lost", "ended", "reaped"):
        return None
    if row.get("cwd") and os.path.realpath(str(row["cwd"])) != cwd:
        return None
    return {"name": name, "role": role, "pane": str(pane), "cwd": cwd, "sid": sid,
            "tty_nr": tty, "pane_pid_start": start, "source": "kernel"}


def acl_target(cmd, argv):
    """Best-effort target for the ACL audit line."""
    argv = list(argv or [])
    if cmd == "agent" and len(argv) >= 2:
        return argv[1]
    if cmd == "role" and argv:
        return argv[0]
    if cmd in ("watch", "thread", "tell", "decide", "deliver", "spawn") and argv:
        return argv[0]
    return "-"


def audit_line(allow, identity, cmd, target=None):
    """Exact bus text: ALLOW/DENY caller=.. role=.. cmd=.. target=.."""
    ident = identity or {}
    return ("ALLOW " if allow else "DENY ") + "caller={} role={} cmd={} target={}".format(
        ident.get("name") or "?", ident.get("role") or "?", cmd or "?",
        target if target is not None else acl_target(cmd, []))


def is_elevated(cmd, argv=None):
    return cmd in ELEVATED


def authorize(identity, cmd, argv):
    """-> (allowed, reason). Never mutates anything; the caller audits and exits."""
    argv = list(argv or [])
    if not identity or identity.get("role") not in ROLES:
        return False, "unresolved caller or unknown role"
    role, name = identity["role"], identity.get("name")
    allowed = COMMAND_ROLES.get(cmd)
    if allowed is None:
        return False, "unknown command"
    if role not in allowed:
        return False, f"role {role} may not run {cmd}"
    if cmd == "agent" and len(argv) >= 2 and argv[0] in ("done", "lost"):
        if role not in FULL and argv[1] != name:
            return False, "agent may only finish its own name"
    elif cmd == "role" and argv and argv[0] == name:
        return False, "no self elevation"
    elif cmd == "watch" and argv and role not in OPERATOR:
        if not (role == "system" and argv[0] == "ok"):
            return False, "watch writes need operator"
    elif cmd == "tell" and role == "agent" and "--from" not in argv:
        return False, "agent tell requires --from"
    return True, "ok"
