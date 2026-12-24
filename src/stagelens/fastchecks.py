"""Small, explainable checks; no staged code is executed."""

import re

from .gitdiff import StagedFile
from .schemas import Finding

RULES = (
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----"),
     "CRITICAL", "Private key material added. Remove it and rotate the exposed key."),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
     "WARNING", "Possible AWS access key ID added. Verify it is a safe fixture."),
    ("github-token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{50,255})\b"),
     "CRITICAL", "Possible GitHub token added. Remove it and rotate it if real."),
    ("merge-conflict", re.compile(r"^(?:<<<<<<< |=======\s*$|>>>>>>> )"),
     "WARNING", "Possible unresolved merge-conflict marker."),
)
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def added_lines(patch: str):
    number = None
    for text in patch.splitlines():
        match = HUNK.match(text)
        if match:
            number = int(match.group(1))
        elif number is not None:
            if text.startswith("+"):
                yield number, text[1:]
                number += 1
            elif text.startswith(" "):
                number += 1


def run_checks(files: list[StagedFile]) -> list[Finding]:
    findings = []
    for item in files:
        if item.binary:
            continue
        seen = set()
        for line, text in added_lines(item.patch):
            for rule, pattern, severity, message in RULES:
                if rule not in seen and pattern.search(text):
                    findings.append(Finding(severity=severity, file=item.path,
                                            message=message, line=line))
                    seen.add(rule)
        if item.content is not None:
            try:
                compile(item.content, item.path, "exec", dont_inherit=True)
            except (SyntaxError, ValueError) as exc:
                findings.append(Finding(
                    severity="CRITICAL", file=item.path,
                    message="Staged Python file cannot be compiled by this Python version.",
                    line=getattr(exc, "lineno", None),
                ))
    return findings
