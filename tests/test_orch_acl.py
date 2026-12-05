#!/usr/bin/env python3
"""Focused tests for MAGI's orch ACL resolver and role table.

Synthetic kernel facts only: no tmux server, ledger or real process is touched.
Run: python3 -m unittest discover -s tests -p 'test_orch_acl.py'
"""
import pathlib, sys, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "agent" / "lib"))
import orch_acl as acl


def facts(**over):
    f = {"pid": 4242, "proc_session": 7, "tty_nr": 34816, "proc_start": 901,
         "cwd": "/home/u/proj", "pane_id": "%9", "pane_pid": 4200, "pane_tty": "/dev/pts/3",
         "pane_tty_rdev": 34816, "pane_pid_start": 800, "pane_session": 7,
         "pane_cwd": "/home/u/proj", "sid": "ses_A", "env": {}, "from_arg": None}
    f.update(over)
    return f


def binding(**over):
    b = {"name": "ashA", "pane_id": "%9", "tty_nr": 34816, "pane_tty_rdev": 34816,
         "pane_pid_start": 800, "proc_session": 7, "cwd": "/home/u/proj",
         "sid": "ses_A", "role": "agent"}
    b.update(over)
    return b


def agent(name="ashA", pane="%9", role="agent", sid="ses_A", status="running", cwd="/home/u/proj"):
    return {"name": name, "pane": pane, "role": role, "session_id": sid,
            "status": status, "cwd": cwd}


BINDINGS = {"ashA": binding()}


class Resolve(unittest.TestCase):
    def test_valid_facts_resolve(self):
        ident = acl.resolve_identity(facts(), [agent()], BINDINGS)
        self.assertIsNotNone(ident)
        self.assertEqual((ident["name"], ident["role"], ident["pane"]), ("ashA", "agent", "%9"))
        self.assertEqual(ident["source"], "kernel")

    def test_forged_env_and_from_are_ignored(self):
        forged = facts(env={"TMUX_PANE": "%99", "ORCH_ACTOR": "orchestrator", "ORCH_NOTES": "/evil"},
                       from_arg="owner")
        self.assertEqual(acl.resolve_identity(forged, [agent()], BINDINGS),
                         acl.resolve_identity(facts(), [agent()], BINDINGS))

    def test_copied_sid_in_another_pane_denies(self):
        b = {"ashA": binding(), "ashB": binding(name="ashB", pane_id="%11", sid="ses_B")}
        agents = [agent(), agent("ashB", "%11", sid="ses_B")]
        # same SID as ashA but the running pane belongs to ashB
        f = facts(pane_id="%11", sid="ses_A")
        self.assertIsNone(acl.resolve_identity(f, agents, b))

    def test_stale_binding_denies(self):
        self.assertIsNone(acl.resolve_identity(facts(pane_pid_start=801), [agent()], BINDINGS))

    def test_other_pane_denies(self):
        self.assertIsNone(acl.resolve_identity(facts(pane_id="%10"), [agent()], BINDINGS))

    def test_wrong_tty_or_session_denies(self):
        self.assertIsNone(acl.resolve_identity(facts(tty_nr=99), [agent()], BINDINGS))
        self.assertIsNone(acl.resolve_identity(facts(pane_session=8), [agent()], BINDINGS))

    def test_no_binding_and_ambiguous_binding_deny(self):
        self.assertIsNone(acl.resolve_identity(facts(), [agent()], {}))
        b = {"ashA": binding(), "ashB": binding(name="ashB")}  # identical facts, two names
        self.assertIsNone(acl.resolve_identity(facts(), [agent(), agent("ashB")], b))

    def test_unknown_role_fails_closed(self):
        self.assertIsNone(acl.resolve_identity(facts(), [agent(role="agent")],
                                               {"ashA": binding(role="superuser")}))
        self.assertIsNone(acl.resolve_identity(facts(), [agent(role="operator")], BINDINGS))  # ledger mismatch

    def test_ledger_sid_and_status_crosscheck(self):
        self.assertIsNone(acl.resolve_identity(facts(), [agent(sid="ses_other")], BINDINGS))
        self.assertIsNone(acl.resolve_identity(facts(), [agent(status="done")], BINDINGS))

    def test_unresolved_identity_denies(self):
        self.assertEqual(acl.authorize(None, "status", []), (False, "unresolved caller or unknown role"))


def service_facts(**over):
    f = {"kind": "service", "pid": 9000, "ppid": 1072, "parent_start_ticks": 12345,
         "proc_session": 9000, "tty_nr": 0, "cwd": "/home/u", "pane_id": "system", "sid": None,
         "argv": ["/usr/bin/python3", "/usr/share/magi/agent/bin/orch", "doctor", "--quiet"],
         "env": {}, "from_arg": None}
    f.update(over)
    return f


def service_binding(**over):
    b = {"kind": "service", "name": "system", "role": "system", "cwd": "/home/u",
         "parent_pid": 1072, "parent_start_ticks": 12345,
         "cmdline_regex": r"(?:^|\s)(?:/usr/bin/env\s+)?(?:\S*/)?orch\s+(?:doctor\s+--quiet|nudge-threads|voice-digest)\s*$"}
    b.update(over)
    return b


class ServiceResolve(unittest.TestCase):
    SYSTEM_ROW = {"name": "system", "pane": None, "role": "system", "status": "idle",
                  "cwd": "/home/u", "session_id": None}

    def test_service_identity(self):
        ident = acl.resolve_identity(service_facts(), [self.SYSTEM_ROW], {"system": service_binding()})
        self.assertEqual((ident["name"], ident["role"], ident["source"]), ("system", "system", "service"))

    def test_wrong_parent_or_cwd_or_cmdline_denies(self):
        b = {"system": service_binding()}
        self.assertIsNone(acl.resolve_identity(service_facts(parent_start_ticks=99), [self.SYSTEM_ROW], b))
        self.assertIsNone(acl.resolve_identity(service_facts(cwd="/tmp"), [self.SYSTEM_ROW], b))
        self.assertIsNone(acl.resolve_identity(service_facts(argv=["/usr/bin/python3", "opencode", "--auto"]),
                                               [self.SYSTEM_ROW], b))

    def test_forged_service_env_denies(self):
        f = service_facts(env={"ORCH_ACTOR": "orchestrator", "TMUX_PANE": "%9"}, from_arg="owner")
        self.assertIsNotNone(acl.resolve_identity(f, [self.SYSTEM_ROW], {"system": service_binding()}))

    def test_service_unknown_role_denies(self):
        self.assertIsNone(acl.resolve_identity(service_facts(), [self.SYSTEM_ROW],
                                               {"system": service_binding(role="wizard")}))


class Authorize(unittest.TestCase):
    ELEVATED = ("decide", "deliver", "nudge", "spawn", "kill", "model", "restart", "run",
                "focus", "key", "clear", "up", "init", "sync", "doctor", "role", "system")

    def _check(self, role, cmd, argv, allowed, name="ashA"):
        ident = {"name": name, "role": role}
        got, reason = acl.authorize(ident, cmd, argv)
        self.assertEqual(got, allowed, f"{role} {cmd} {argv}: {reason}")

    def test_agent_denied_on_elevated(self):
        for cmd in self.ELEVATED:
            self._check("agent", cmd, ["x", "operator"], False)
        self._check("agent", "watch", ["add", "w"], False)
        self._check("agent", "watch", ["end", "w"], False)
        self._check("agent", "watch", ["ok", "w"], False)
        self._check("agent", "nudge-threads", [], False)
        self._check("agent", "unknown-cmd", [], False)

    def test_agent_allowed_read_report_and_own_done(self):
        for cmd in ("agents", "unfinished", "status", "watches", "thread", "log", "note"):
            self._check("agent", cmd, [], True)
        self._check("agent", "agent", ["done", "ashA"], True)
        self._check("agent", "agent", ["done", "ashA", "--result", "ok"], True)
        self._check("agent", "tell", ["ashB", "hello", "--from", "ashA"], True)
        self._check("agent", "orch-bus emit", ["ashA", "msg"], True)
        self._check("agent", "agent", ["done", "ashB"], False)
        self._check("agent", "tell", ["ashB", "hello"], False)
        self._check("agent", "role", ["ashB", "agent"], False)

    def test_operator_grant(self):
        for cmd in ("decide", "deliver", "nudge"):
            self._check("operator", cmd, ["x"], True)
        for sub in ("add", "end", "ok"):
            self._check("operator", "watch", [sub, "w"], True)
        self._check("operator", "status", [], True)
        self._check("operator", "agent", ["done", "ashA"], True)
        for cmd in ("spawn", "kill", "model", "restart", "run", "focus", "up", "init", "role"):
            self._check("operator", cmd, ["x"], False)

    def test_full_roles(self):
        for role in ("orchestrator", "owner"):
            for cmd in self.ELEVATED:
                self._check(role, cmd, ["ashB", "operator"], True)
            self._check(role, "agent", ["done", "ashB"], True)
            self._check(role, "watch", ["add", "w"], True)
            self._check(role, "role", ["ashB", "operator"], True)

    def test_no_self_elevation(self):
        self._check("orchestrator", "role", ["orchestrator", "operator"], False, name="orchestrator")
        self._check("owner", "role", ["owner", "operator"], False, name="owner")
        self._check("agent", "role", ["ashA", "orchestrator"], False, name="ashA")

    def test_system_timer_set(self):
        for cmd in ("nudge-threads", "voice-digest", "doctor", "sync"):
            self._check("system", cmd, [], True)
        self._check("system", "watch", ["ok", "w"], True)
        self._check("system", "spawn", ["x"], False)
        self._check("system", "status", [], True)

    def test_system_may_read_threads(self):
        self.assertIn("system", acl.COMMAND_ROLES["thread"])
        self._check("system", "thread", ["scan"], True)

    def test_unknown_role_authorize_denies(self):
        self.assertEqual(acl.authorize({"name": "ashA", "role": "wizard"}, "status", []),
                         (False, "unresolved caller or unknown role"))

    def test_audit_and_target(self):
        self.assertEqual(acl.audit_line(False, None, "decide", "x"),
                         "DENY caller=? role=? cmd=decide target=x")
        self.assertEqual(acl.audit_line(True, {"name": "ashA", "role": "orchestrator"}, "spawn", "ashB"),
                         "ALLOW caller=ashA role=orchestrator cmd=spawn target=ashB")
        self.assertEqual(acl.acl_target("agent", ["done", "ashB", "--result", "x"]), "ashB")
        self.assertEqual(acl.acl_target("status", ["--brief"]), "-")

    def test_command_table_matches_brief(self):
        for cmd in ("decide", "deliver", "nudge", "spawn", "kill", "model", "restart", "run",
                    "focus", "key", "clear", "up", "init", "sync", "doctor", "role"):
            self.assertIn(cmd, acl.COMMAND_ROLES)
            self.assertFalse("agent" in acl.COMMAND_ROLES[cmd])


def harness_facts(**over):
    f = {"kind": "harness", "pid": 5000, "proc_session": 20, "tty_nr": 7, "proc_start": 700,
         "cwd": "/home/u/code", "ancestors": [{"pid": 100, "start_ticks": 5, "comm": "opencode"},
                                               {"pid": 99, "start_ticks": 4, "comm": "systemd"}],
         "sid": "ses_H", "pane_id": None, "env": {}, "from_arg": None}
    f.update(over)
    return f


def harness_binding(**over):
    b = {"kind": "harness", "name": "orchestrator-harness", "role": "orchestrator",
         "cwd": "/home/u/code", "sid": "ses_H",
         "server": [{"pid": 100, "start_ticks": 5}]}
    b.update(over)
    return b


class HarnessResolve(unittest.TestCase):
    BIND = {"orchestrator-harness": harness_binding()}

    def test_harness_by_sid_without_agents_row(self):
        ident = acl.resolve_identity(harness_facts(), [], self.BIND)
        self.assertIsNotNone(ident)
        self.assertEqual((ident["name"], ident["role"], ident["source"]),
                         ("orchestrator-harness", "orchestrator", "harness"))

    def test_harness_cwd_fallback(self):
        b = {"orchestrator-harness": harness_binding(sid=None)}
        ident = acl.resolve_identity(harness_facts(sid=None), [], b)
        self.assertIsNotNone(ident)
        self.assertEqual(ident["role"], "orchestrator")

    def test_harness_stale_server_denies(self):
        b = {"orchestrator-harness": harness_binding(server=[{"pid": 100, "start_ticks": 99}])}
        self.assertIsNone(acl.resolve_identity(harness_facts(), [], b))

    def test_harness_empty_server_denies(self):
        b = {"orchestrator-harness": harness_binding(server=[])}
        self.assertIsNone(acl.resolve_identity(harness_facts(), [], b))

    def test_orchestrator_harness_resolves_from_other_cwd(self):
        # Bound to the live opencode server tuple, not the cwd it was seeded in.
        f = harness_facts(cwd="/some/other/dir", sid="ses_other")
        ident = acl.resolve_identity(f, [], self.BIND)
        self.assertIsNotNone(ident)
        self.assertEqual((ident["name"], ident["role"], ident["source"]),
                         ("orchestrator-harness", "orchestrator", "harness"))

    def test_other_harness_still_requires_cwd(self):
        b = {"other-harness": harness_binding(name="other-harness", role="system")}
        self.assertIsNone(acl.resolve_identity(harness_facts(cwd="/evil"), [], b))
        self.assertIsNotNone(acl.resolve_identity(harness_facts(), [], b))

    def test_orchestrator_stale_server_denies_from_other_cwd(self):
        b = {"orchestrator-harness": harness_binding(server=[{"pid": 100, "start_ticks": 99}])}
        self.assertIsNone(acl.resolve_identity(harness_facts(cwd="/some/other/dir"), [], b))

    def test_harness_forged_env_and_from_ignored(self):
        forged = harness_facts(env={"ORCH_ACTOR": "orchestrator", "TMUX_PANE": "%9"},
                               from_arg="owner")
        self.assertEqual(acl.resolve_identity(forged, [], self.BIND),
                         acl.resolve_identity(harness_facts(), [], self.BIND))

    def test_harness_ledger_role_checked_when_row_exists(self):
        row = {"name": "orchestrator-harness", "pane": None, "role": "system", "status": "running",
               "cwd": "/home/u/code", "session_id": "ses_H"}
        self.assertIsNone(acl.resolve_identity(harness_facts(), [row], self.BIND))
        row["role"] = "orchestrator"
        self.assertIsNotNone(acl.resolve_identity(harness_facts(), [row], self.BIND))


class PaneFallback(unittest.TestCase):
    def test_pane_binding_without_agents_row(self):
        ident = acl.resolve_identity(facts(), [], {"ashA": binding(kind="pane")})
        self.assertIsNotNone(ident)
        self.assertEqual((ident["name"], ident["role"], ident["source"]),
                         ("ashA", "agent", "pane-binding"))

    def test_pane_binding_copied_sid_denies(self):
        self.assertIsNone(acl.resolve_identity(facts(), [],
                                               {"ashA": binding(kind="pane", sid="ses_B")}))

    def test_pane_binding_wrong_ticks_denies(self):
        self.assertIsNone(acl.resolve_identity(facts(), [],
                                               {"ashA": binding(kind="pane", pane_pid_start=999)}))

    def test_ambiguous_pane_fallback_denies(self):
        b = {"ashA": binding(kind="pane"), "ashB": binding(name="ashB", kind="pane")}
        self.assertIsNone(acl.resolve_identity(facts(), [], b))


class StaleRead(unittest.TestCase):
    BIND = {"ashA": binding(kind="pane", name="ashA", pane_id="%9", cwd="/home/u/proj",
                            sid="ses_A", role="agent")}

    def test_stale_pane_binding_keeps_agent_read_identity(self):
        f = facts(pane_id="%9", pane_pid_start=999)  # stale ticks, same pane
        self.assertIsNone(acl.resolve_identity(f, [agent()], self.BIND))
        ident = acl.stale_read_identity(f, self.BIND)
        self.assertIsNotNone(ident)
        self.assertEqual((ident["name"], ident["role"], ident["source"]),
                         ("ashA", "agent", "stale-binding"))
        for cmd in acl.STALE_READ_COMMANDS:
            argv = ["ashB", "hello", "--from", "ashA"] if cmd == "tell" else []
            self.assertTrue(acl.authorize(ident, cmd, argv)[0], cmd)
        self.assertFalse(acl.authorize(ident, "spawn", ["x"])[0])

    def test_wrong_pane_or_ambiguous_binding_denies(self):
        self.assertIsNone(acl.stale_read_identity(facts(pane_id="%11"), self.BIND))
        b = {"ashA": binding(kind="pane"), "ashB": binding(name="ashB", kind="pane")}
        self.assertIsNone(acl.stale_read_identity(facts(), b))

    def test_forged_env_and_from_are_ignored(self):
        f = facts(pane_id="%9", env={"ORCH_ACTOR": "orchestrator"}, from_arg="owner")
        self.assertEqual(acl.stale_read_identity(f, self.BIND),
                         acl.stale_read_identity(facts(pane_id="%9"), self.BIND))


class TrustedHooks(unittest.TestCase):
    def test_hook_roles_are_trusted_only(self):
        self.assertEqual(acl.COMMAND_ROLES["_startcheck"], acl.TRUSTED_HOOK_ROLES)
        self.assertEqual(acl.COMMAND_ROLES["_ash_startcheck"], acl.TRUSTED_HOOK_ROLES)
        self.assertEqual(acl.COMMAND_ROLES["_wake"], acl.TRUSTED_HOOK_ROLES)
        self.assertFalse(acl.authorize({"name": "ashA", "role": "agent"}, "_startcheck", [])[0])
        self.assertTrue(acl.authorize({"name": "orchestrator", "role": "orchestrator"},
                                      "_startcheck", ["ashA", "%9", "brief.md"])[0])

    def test_hook_role_from_kernel_facts_and_bindings(self):
        hb = {"orchestrator-harness": harness_binding()}
        self.assertEqual(acl.hook_role(harness_facts(), hb), "orchestrator")
        self.assertEqual(acl.hook_role(harness_facts(), {"o": harness_binding(name="o", role="system")}),
                         "system")
        self.assertIsNone(acl.hook_role(harness_facts(),
                                        {"a": harness_binding(name="a", role="agent")}))
        forged = harness_facts(env={"ORCH_ACTOR": "orchestrator"})
        self.assertEqual(acl.hook_role(forged, hb), acl.hook_role(harness_facts(), hb))


if __name__ == "__main__":
    unittest.main(verbosity=2)
