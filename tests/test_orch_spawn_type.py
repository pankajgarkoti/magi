#!/usr/bin/env python3
"""Tests for orch spawn's default worker type (ORCH_DEFAULT_TYPE fallback).

Loads orch with an isolated HOME and stubs the launch path: no tmux server,
ledger or live agent is touched.
Run: python3 -m unittest discover -s tests -p 'test_orch_spawn_type.py'
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import pathlib
import sys
import tempfile
import types
import unittest

BASE = pathlib.Path(__file__).resolve().parent.parent
ORCH = BASE / "agent" / "bin" / "orch"


class FakeConn:
    def execute(self, *a, **k):
        return self

    def commit(self):
        pass


class SpawnType(unittest.TestCase):
    KEYS = ("HOME", "ORCH_NOTES", "XDG_DATA_HOME", "XDG_STATE_HOME",
            "XDG_CONFIG_HOME", "ORCH_DEFAULT_TYPE")

    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="magi-spawn-type-")
        self.tmp = pathlib.Path(self.td.name)
        self.old = {k: os.environ.get(k) for k in self.KEYS}
        os.environ.update({"HOME": str(self.tmp), "ORCH_NOTES": str(self.tmp / "notes"),
                           "XDG_DATA_HOME": str(self.tmp / "data"),
                           "XDG_STATE_HOME": str(self.tmp / "state"),
                           "XDG_CONFIG_HOME": str(self.tmp / "config")})
        os.environ.pop("ORCH_DEFAULT_TYPE", None)
        loader = importlib.machinery.SourceFileLoader(f"orch_spawn_{id(self)}", str(ORCH))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        self.mod = importlib.util.module_from_spec(spec)
        loader.exec_module(self.mod)
        self.mod.panes = lambda: {}
        self.mod.refresh_bindings = lambda *a, **k: None
        self.mod.db = lambda: FakeConn()
        self.calls = []
        self.mod.subprocess = types.SimpleNamespace(
            run=lambda cmd, **kw: self.fake_run(cmd, kw))
        self.old_tmux = self.mod.orch_acl.tmux_panes
        self.mod.orch_acl.tmux_panes = lambda *a, **k: []

    def fake_run(self, cmd, kw):
        self.calls.append(cmd)
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    def tearDown(self):
        self.mod.orch_acl.tmux_panes = self.old_tmux
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.td.cleanup()

    def spawn(self, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            return self.mod.spawn(["magi-iam-fix", str(self.tmp / "code"), "do work", *args])

    def test_default_is_opencode(self):
        self.assertEqual(self.mod.spawn_type([]), "opencode")
        self.assertEqual(self.mod.spawn_type(["--type", "opencode"]), "opencode")

    def test_env_override_and_flag_win(self):
        os.environ["ORCH_DEFAULT_TYPE"] = "ash"
        self.assertEqual(self.mod.spawn_type([]), "ash")
        self.assertEqual(self.mod.spawn_type(["--type", "opencode"]), "opencode")

    def test_invalid_type_denies(self):
        with self.assertRaises(SystemExit):
            self.mod.spawn_type(["--type", "codex"])

    def test_spawn_passes_opencode_by_default(self):
        self.assertEqual(self.spawn(), 0)
        cmd = self.calls[0]
        self.assertEqual(cmd[cmd.index("--agent") + 1], "opencode")

    def test_spawn_honours_explicit_agent(self):
        self.assertEqual(self.spawn("--agent", "claude"), 0)
        cmd = self.calls[0]
        self.assertEqual(cmd[cmd.index("--agent") + 1], "claude")

    def test_spawn_type_flag_wins(self):
        os.environ["ORCH_DEFAULT_TYPE"] = "ash"
        self.assertEqual(self.spawn("--type", "opencode"), 0)
        cmd = self.calls[0]
        self.assertEqual(cmd[cmd.index("--agent") + 1], "opencode")

    def test_spawn_ash_has_no_magi_adapter(self):
        with self.assertRaises(SystemExit):
            self.spawn("--type", "ash")


if __name__ == "__main__":
    unittest.main(verbosity=2)
