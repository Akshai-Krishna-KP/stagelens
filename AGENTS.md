# Repository Guidelines

## Project Structure & Module Organization

Git AI Checker is a Python CLI that reviews staged Git changes with a local Ollama model.

- `checker.py`: runtime checks, command orchestration, Rich output, and exit status handling.
- `gitdiff.py`: collects staged changes using `git diff --cached`.
- `model.py`: Ollama requests, JSON review parsing, model installation, and configuration.
- `pyproject.toml`: setuptools packaging, Python requirements, and dependencies.
- `uv.lock`: dependency lockfile; keep it consistent with dependency changes.
- `README.md`: installation, usage, and optional pre-commit hook instructions.

There are currently no test or asset directories. Keep new runtime modules alongside the existing modules and register them in `pyproject.toml` when packaging requires it.

## Build, Test, and Development Commands

Use Python 3.14 or later and install Git and Ollama.

- `uv sync`: install the project and its locked dependencies.
- `python -m pip install .`: alternative installation through setuptools.
- `ollama serve`: start the local model service.
- `uv run python checker.py`: review changes staged in the current repository; first-time setup may download a model.
- `python -m compileall checker.py gitdiff.py model.py`: check Python syntax without invoking Ollama.

Stage a small change with `git add <file>` before manually exercising the review flow.

## Coding Style & Naming Conventions

Use four-space indentation, `snake_case` for functions and variables, and `UPPER_SNAKE_CASE` for constants. Keep responsibilities within the existing module boundaries. Add type hints to new interfaces where practical. Preserve the JSON review fields consumed by `checker.py`. No formatter or linter is currently configured.

## Testing Guidelines

No automated test suite, testing framework, or coverage threshold is configured. For new tests, use a `tests/` directory and `test_*.py` filenames. Mock Git subprocesses and Ollama responses so tests avoid downloads and personal configuration. Cover empty diffs, malformed responses, service failures, and critical-finding exit behavior. Document how to run any added tests.

## Commit & Pull Request Guidelines

Existing commits use short, plain descriptions such as “Added README.md”; no formal prefix convention is established. Write focused, descriptive commits. Pull requests should explain the behavior change, include verification commands and results, and link relevant issues. Update usage documentation when behavior changes.

## Configuration & Agent Instructions

Model preferences live in `~/.config/git-ai-checker/config.json`; avoid committing personal configuration or secrets. When interacting with Cloudflare, use the cf CLI unless the project has a Wrangler configuration file.
