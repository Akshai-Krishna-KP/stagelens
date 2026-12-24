import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from stagelens.fastchecks import run_checks
from stagelens.gitdiff import GitError, collect_staged


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.previous = Path.cwd()
        self.root = Path(self.temporary.name)
        os.chdir(self.root)
        self.addCleanup(self.temporary.cleanup)
        self.addCleanup(os.chdir, self.previous)
        self.git("init", "-q")
        self.git("config", "user.email", "tests@example.invalid")
        self.git("config", "user.name", "Tests")

    def git(self, *args):
        return subprocess.run(["git", *args], check=True, capture_output=True)

    def stage(self, name, content):
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        self.git("add", "--", name)

    def test_empty_unborn_repository(self):
        self.assertEqual(collect_staged(), [])

    def test_only_index_is_checked(self):
        self.stage("example.py", b"answer = 42\n")
        Path("example.py").write_text("this is invalid !!!")
        files = collect_staged()
        self.assertEqual(files[0].content, b"answer = 42\n")
        self.assertEqual(run_checks(files), [])

    def test_staged_syntax_error_survives_working_tree_fix(self):
        self.stage("example.py", b"def broken(\n")
        Path("example.py").write_text("answer = 42\n")
        self.assertEqual(run_checks(collect_staged())[0].severity, "CRITICAL")

    def test_nested_directory_and_literal_paths(self):
        self.stage("nested/[a].py", b"answer = 42\n")
        os.chdir("nested")
        item = collect_staged()[0]
        self.assertEqual(item.path, "nested/[a].py")
        self.assertIn("answer = 42", item.patch)
        self.assertEqual(item.content, b"answer = 42\n")

    def test_binary_and_unusual_filename(self):
        self.stage("a\tb\nc.bin", b"\x00\xff\x00")
        item = collect_staged()[0]
        self.assertTrue(item.binary)
        self.assertEqual(item.path, "a\tb\nc.bin")

    def test_deleted_python_file(self):
        self.stage("old.py", b"answer = 42\n")
        self.git("commit", "-qm", "Initial")
        self.git("rm", "old.py")
        self.assertIsNone(collect_staged()[0].content)

    def test_non_repository_is_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            os.chdir(directory)
            with self.assertRaises(GitError):
                collect_staged()

    def test_blob_limit_is_explicit(self):
        self.stage("large.py", b"#" + b"x" * 2_000_001)
        with self.assertRaisesRegex(GitError, "limit"):
            collect_staged()

    def test_python_symlink_is_not_compiled_as_source(self):
        Path("link.py").symlink_to("missing-target.py")
        self.git("add", "link.py")
        self.assertIsNone(collect_staged()[0].content)

    def test_multiple_python_blobs_keep_literal_paths_and_staged_contents(self):
        for name in ("one/[sample].py", "two/sample.py", "other.py"):
            self.stage(name, b"answer = 42\n")
            Path(name).write_text("def broken(\n")
        files = collect_staged()
        self.assertEqual(len(files), 3)
        self.assertTrue(all(item.content == b"answer = 42\n" for item in files))
        self.assertEqual(run_checks(files), [])
