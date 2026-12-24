"""Read one immutable snapshot of the index, never working-tree contents."""

import os
import subprocess
import tempfile
from dataclasses import dataclass
from functools import partial


class GitError(RuntimeError):
    pass


def git(*args: str, limit: int = 2_000_000, input_data: bytes | None = None,
        cwd: str | None = None) -> bytes:
    # Spool to disk so a large staged file cannot consume unbounded RAM.
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        try:
            result = subprocess.run(
                ["git", "--literal-pathspecs", *args], input=input_data, stdout=output, stderr=errors,
                timeout=30, check=False, cwd=cwd,
            )
        except FileNotFoundError as exc:
            raise GitError("Git is not installed or is not on PATH.") from exc
        except subprocess.TimeoutExpired as exc:
            raise GitError("Git operation timed out after 30 seconds.") from exc
        if result.returncode:
            errors.seek(0)
            detail = errors.read(2000).decode("utf-8", errors="replace").strip()
            raise GitError(f"Git failed: {detail}")
        if output.tell() > limit:
            raise GitError(f"Staged content exceeds the {limit:,}-byte limit; stage a smaller change.")
        output.seek(0)
        return output.read()


@dataclass
class StagedFile:
    path: str
    patch: str
    content: bytes | None
    binary: bool = False


def collect_staged() -> list[StagedFile]:
    root = os.fsdecode(git("rev-parse", "--show-toplevel").rstrip(b"\n"))
    run = partial(git, cwd=root)
    # write-tree also catches unresolved merge entries before a review starts.
    tree = run("write-tree").decode().strip()
    try:
        base = run("rev-parse", "--verify", "HEAD^{tree}").decode().strip()
    except GitError:
        # An unborn branch is valid; other HEAD failures should remain visible.
        run("symbolic-ref", "HEAD")
        base = run("hash-object", "-t", "tree", "--stdin", input_data=b"").decode().strip()
    common = ("diff", "--no-ext-diff", "--no-textconv", "--no-renames", base, tree)
    stats = run(*common, "--numstat", "-z").split(b"\0")
    records = [record.split(b"\t", 2) for record in stats if record]
    if len(records) > 200:
        raise GitError("More than 200 staged files; stage a smaller change.")
    files = []
    total = 0
    python_paths = [os.fsdecode(path) for _, _, path in records if path.endswith(b".py")]
    blobs = {}
    if python_paths:
        for entry in run("ls-tree", "-z", tree, "--", *python_paths).split(b"\0"):
            if entry.startswith((b"100644 ", b"100755 ")):
                metadata, path = entry.split(b"\t", 1)
                blobs[os.fsdecode(path)] = metadata.split()[2].decode()
    for added, removed, raw_path in records:
        path = os.fsdecode(raw_path)
        binary = added == b"-" or removed == b"-"
        patch = run(*common, "--no-color", "--unified=3", "--", path).decode(
            "utf-8", errors="replace"
        )
        content = None
        if path in blobs and not binary:
            content = run("cat-file", "blob", blobs[path])
        total += len(patch.encode("utf-8")) + len(content or b"")
        if total > 4_000_000:
            raise GitError("Staged review exceeds 4 MB; stage a smaller change.")
        files.append(StagedFile(path, patch, content, binary))
    return files
