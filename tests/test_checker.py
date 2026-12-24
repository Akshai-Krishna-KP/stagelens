import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stagelens import cli as checker
from stagelens.config import Settings, load_settings, save_settings
from stagelens.gitdiff import GitError, StagedFile
from stagelens.model import ModelError
from stagelens.schemas import Finding, Review


class CLITests(unittest.TestCase):
    def setUp(self):
        self.settings_patch = patch("stagelens.cli.load_settings", return_value=Settings(model="fixture:tag"))
        self.settings_patch.start()
        self.addCleanup(self.settings_patch.stop)
        self.files_patch = patch("stagelens.cli.collect_staged", return_value=[])
        self.files = self.files_patch.start()
        self.addCleanup(self.files_patch.stop)
        self.ai_patch = patch("stagelens.cli.review_code", return_value=Review(
            has_critical_issues=False, summary="AI completed", findings=[]))
        self.ai = self.ai_patch.start()
        self.addCleanup(self.ai_patch.stop)
        self.hardware_patch = patch("stagelens.cli.check_model", return_value={"rating": "can run, but not optimal"})
        self.hardware = self.hardware_patch.start()
        self.addCleanup(self.hardware_patch.stop)
        self.client_patch = patch("stagelens.cli.OllamaClient")
        self.api = self.client_patch.start().return_value.__enter__.return_value
        self.addCleanup(self.client_patch.stop)

    def invoke(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            status = checker.main([*args, "--format", "json"])
        return status, json.loads(output.getvalue())

    def stage(self, content=b"value = 42\n"):
        self.files.return_value = [StagedFile("example.py", "@@ -0,0 +1 @@\n+value = 42\n", content)]

    def test_empty_diff_avoids_ollama_and_hardware(self):
        code, report = self.invoke("review")
        self.assertEqual(code, 0)
        self.assertEqual(report["ai_status"], "not needed")
        self.ai.assert_not_called()
        self.hardware.assert_not_called()

    def test_fast_mode_avoids_ollama(self):
        self.stage()
        code, report = self.invoke("review", "--fast")
        self.assertEqual(code, 0)
        self.assertIn("--fast", report["ai_status"])
        self.ai.assert_not_called()
        self.hardware.assert_not_called()

    def test_local_critical_short_circuits_inference(self):
        self.stage(b"def broken(\n")
        code, report = self.invoke("review")
        self.assertEqual(code, 1)
        self.assertTrue(report["has_critical_issues"])
        self.ai.assert_not_called()

    def test_cli_model_and_settings_are_passed_to_review(self):
        self.stage()
        code, report = self.invoke("review", "--model", "selected:tag", "--timeout", "15", "--context", "16384")
        self.assertEqual(code, 0)
        self.assertEqual(self.ai.call_args.args[1], "selected:tag")
        self.assertEqual(self.ai.call_args.kwargs, {"timeout": 15.0, "context": 16384, "api": self.api})
        self.assertEqual(report["ai_status"], "completed")

    def test_ai_critical_and_never_threshold(self):
        self.stage()
        self.ai.return_value = Review(has_critical_issues=True, summary="Bug", findings=[
            Finding(severity="CRITICAL", file="example.py", message="Major bug")])
        self.assertEqual(self.invoke("review")[0], 1)
        self.assertEqual(self.invoke("review", "--fail-on", "never")[0], 0)

    def test_warning_threshold(self):
        self.stage()
        self.ai.return_value = Review(has_critical_issues=False, summary="Warning", findings=[
            Finding(severity="WARNING", file="example.py", message="Potential bug")])
        self.assertEqual(self.invoke("review")[0], 0)
        self.assertEqual(self.invoke("review", "--fail-on", "warning")[0], 1)

    def test_failed_ai_never_becomes_clean_even_with_never_threshold(self):
        self.stage()
        self.ai.side_effect = ModelError("offline")
        code, report = self.invoke("review", "--fail-on", "never")
        self.assertEqual(code, 2)
        self.assertEqual(report["ai_status"], "failed")

    def test_unknown_file_from_model_rejected(self):
        self.stage()
        self.ai.return_value = Review(has_critical_issues=False, summary="Warning", findings=[
            Finding(severity="WARNING", file="unstaged.py", message="Invented")])
        self.assertEqual(self.invoke("review")[0], 2)

    def test_oversize_diff_is_not_silently_truncated(self):
        self.stage()
        code, report = self.invoke("review", "--max-diff-bytes", "1")
        self.assertEqual(code, 2)
        self.assertIn("exceeds", report["error"])
        self.ai.assert_not_called()

    def test_git_errors_are_distinct_from_empty_diff(self):
        self.files.side_effect = GitError("not a Git repository")
        code, report = self.invoke("review")
        self.assertEqual(code, 2)
        self.assertIn("repository", report["error"])

    def test_fit_preflight_can_be_overridden(self):
        self.stage()
        self.hardware.return_value = {"rating": "cannot run this model"}
        self.assertEqual(self.invoke("review")[0], 2)
        self.ai.assert_not_called()
        self.assertEqual(self.invoke("review", "--skip-hardware-check")[0], 0)

    def test_binary_files_are_explicitly_skipped(self):
        self.files.return_value = [StagedFile("asset.bin", "binary", None, True)]
        code, report = self.invoke("review")
        self.assertEqual(code, 0)
        self.assertEqual(report["skipped_files"], ["asset.bin"])
        self.ai.assert_not_called()

    def test_invalid_settings_and_limits(self):
        for args in (("--timeout", "0"), ("--context", "1"), ("--max-diff-bytes", "0")):
            with self.subTest(args=args):
                self.assertEqual(self.invoke("review", *args)[0], 2)

    def test_missing_model_keeps_fast_mode_usable(self):
        self.settings_patch.stop()
        with patch("stagelens.cli.load_settings", return_value=Settings()):
            self.stage()
            self.assertEqual(self.invoke("review", "--fast")[0], 0)
            code, report = self.invoke("review")
            self.assertEqual(code, 2)
            self.assertIn("stagelens models", report["error"])
            self.assertEqual(self.invoke("doctor")[0], 2)

    def test_browser_selection_preserves_other_settings(self):
        with contextlib.redirect_stdout(io.StringIO()), \
                patch("sys.stdin.isatty", return_value=True), patch("sys.stdout.isatty", return_value=True), \
                patch("stagelens.tui.browse_models", return_value="new-model:tag"), \
                patch("stagelens.cli.save_settings") as save:
            self.assertEqual(checker.main(["models", "--query", "new-model"]), 0)
        self.assertEqual(save.call_args.args[0].model, "new-model:tag")
        self.assertEqual(save.call_args.args[0].timeout, 120.0)

    def test_browser_cancellation_does_not_write_config(self):
        with contextlib.redirect_stdout(io.StringIO()), \
                patch("sys.stdin.isatty", return_value=True), patch("sys.stdout.isatty", return_value=True), \
                patch("stagelens.tui.browse_models", return_value=None), \
                patch("stagelens.cli.save_settings") as save:
            self.assertEqual(checker.main(["models"]), 0)
        save.assert_not_called()

    def test_browser_noninteractive_error_is_actionable(self):
        with patch("sys.stdin.isatty", return_value=False), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(checker.main(["models"]), 2)
        self.assertIn("interactive terminal", output.getvalue())


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "config.json"
        self.legacy = Path(self.directory.name) / "legacy" / "config.json"
        self.patch = patch("stagelens.config.config_path", side_effect=lambda project="stagelens":
                           self.path if project == "stagelens" else self.legacy)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_missing_config_has_defaults_without_writing(self):
        self.assertEqual(load_settings(), Settings())
        self.assertFalse(self.path.exists())

    def test_legacy_model_setting_is_preserved(self):
        self.path.write_text('{"model":"legacy:3b"}')
        self.assertEqual(load_settings().model, "legacy:3b")

    def test_atomic_save_roundtrip(self):
        settings = Settings(model="custom:tag", timeout=15.0)
        save_settings(settings)
        self.assertEqual(load_settings(), settings)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_renamed_project_reads_legacy_configuration(self):
        self.legacy.parent.mkdir()
        self.legacy.write_text('{"model":"previous:tag"}')
        self.assertEqual(load_settings().model, "previous:tag")
        self.assertFalse(self.path.exists())

    def test_current_configuration_takes_precedence(self):
        self.legacy.parent.mkdir()
        self.legacy.write_text('{"model":"previous:tag"}')
        save_settings(Settings(model="current:tag"))
        self.assertEqual(load_settings().model, "current:tag")

    def test_malformed_config_is_an_error(self):
        for content in ("not JSON", '{"model":42}', '{"timeout":-1}', '{"model":""}'):
            with self.subTest(content=content):
                self.path.write_text(content)
                with self.assertRaises(ValueError):
                    load_settings()
