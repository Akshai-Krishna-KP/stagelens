import unittest

from stagelens.fastchecks import added_lines, run_checks
from stagelens.gitdiff import StagedFile


class FastCheckTests(unittest.TestCase):
    def item(self, patch, content=None):
        return StagedFile("example.py", patch, content)

    def test_added_lines_and_numbers(self):
        patch = "--- a/example.py\n+++ b/example.py\n@@ -5,2 +5,3 @@\n old\n-gone\n+new\n+++literal\n"
        self.assertEqual(list(added_lines(patch)), [(6, "new"), (7, "++literal")])

    def test_removed_key_is_not_flagged(self):
        patch = "@@ -1 +0,0 @@\n------BEGIN PRIVATE KEY-----\n"
        self.assertEqual(run_checks([self.item(patch)]), [])

    def test_private_key_report_never_echoes_content(self):
        patch = "@@ -0,0 +1 @@\n+-----BEGIN OPENSSH PRIVATE KEY-----\n"
        findings = run_checks([self.item(patch)])
        self.assertEqual(findings[0].severity, "CRITICAL")
        self.assertNotIn("BEGIN", findings[0].message)

    def test_token_detection_and_deduplication(self):
        fake_token = "ghp_" + "A" * 36
        patch = "@@ -0,0 +1,2 @@\n+" + fake_token + "\n+" + fake_token
        findings = run_checks([self.item(patch)])
        self.assertEqual(len(findings), 1)
        self.assertNotIn(fake_token, findings[0].model_dump_json())

    def test_compile_does_not_execute(self):
        content = b"raise RuntimeError('must not execute')\n"
        self.assertEqual(run_checks([self.item("", content)]), [])

    def test_conflict_marker_is_warning(self):
        findings = run_checks([self.item("@@ -0,0 +1 @@\n+<<<<<<< HEAD\n")])
        self.assertEqual(findings[0].severity, "WARNING")
