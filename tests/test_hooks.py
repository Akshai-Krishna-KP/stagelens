import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stagelens.cli import main
from stagelens.hooks import configure_hook


class HookTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="stagelens hooks ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.git("init", "-q")
        self.git("config", "user.email", "tests@example.invalid")
        self.git("config", "user.name", "Tests")
        self.hook = self.root / ".git/hooks/pre-commit"

    def git(self, *args, check=True):
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True,
                              check=check, timeout=30)

    def configure(self, action="install", **kwargs):
        return configure_hook(str(self.root), action, **kwargs)

    def test_install_update_and_remove(self):
        self.configure()
        self.assertTrue(os.access(self.hook, os.X_OK))
        self.assertIn("stagelens review", self.hook.read_text())
        self.configure(fast=True)
        self.assertEqual(self.hook.read_text().count("exec "), 1)
        self.assertIn("--fast", self.hook.read_text())
        self.configure("uninstall")
        self.assertFalse(self.hook.exists())
        self.assertEqual(self.configure("uninstall")["status"], "No hook installed")

    def test_foreign_hook_is_preserved(self):
        original = b"#!/bin/sh\n# another tool\nexit 0\n\xff"
        self.hook.write_bytes(original)
        for action in ("install", "uninstall"):
            with self.assertRaisesRegex(ValueError, "not managed"):
                self.configure(action)
            self.assertEqual(self.hook.read_bytes(), original)

    def test_symlink_is_preserved(self):
        self.hook.symlink_to(self.root / "missing")
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.configure()
        self.assertTrue(self.hook.is_symlink())

    def test_configured_hook_directory_from_subdirectory(self):
        self.git("config", "core.hooksPath", ".custom-hooks")
        nested = self.root / "nested"
        nested.mkdir()
        result = configure_hook(str(nested), "install", fast=True)
        target = self.root / ".custom-hooks/pre-commit"
        self.assertEqual(Path(result["path"]), target)
        self.assertTrue(target.exists())
        self.assertFalse(self.hook.exists())

    def test_linked_worktree(self):
        self.git("-c", "core.hooksPath=/dev/null", "commit", "--allow-empty", "-qm", "initial")
        worktree = self.root / "linked"
        self.git("worktree", "add", "-qb", "test-hook", str(worktree))
        result = configure_hook(str(worktree), "install", fast=True)
        self.assertEqual(Path(result["path"]), self.hook)

    def test_real_commits_check_staged_content(self):
        self.configure(fast=True)
        source = self.root / "example.py"
        source.write_text("def broken(\n")
        self.git("add", "example.py")
        source.write_text("answer = 42\n")
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root / "config")}):
            blocked = self.git("commit", "-qm", "blocked", check=False)
            self.assertNotEqual(blocked.returncode, 0, blocked.stderr)
            self.assertIn(b"CRITICAL", blocked.stdout + blocked.stderr)
            self.git("add", "example.py")
            self.git("commit", "-qm", "valid")

    def test_cli_install_does_not_require_model_config(self):
        with patch("stagelens.cli.load_settings", side_effect=AssertionError("unexpected config read")):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                code = main(["hooks", "install", "--repo", str(self.root), "--fast", "--format", "json"])
        self.assertEqual(code, 0)
        self.assertIn('"status": "Hook installed"', output.getvalue())
