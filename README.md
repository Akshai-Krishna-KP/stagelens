# StageLens

**Local code review for your next commit.**

StageLens combines fast deterministic checks with local AI review of your
staged Git changes. Catch potential credentials and Python syntax errors first,
then ask an Ollama model to inspect the patch for deeper correctness issues.

- Review the Git index, including partially staged files.
- Search Ollama's live model catalog from a terminal UI.
- Estimate model memory requirements before running a review.
- Produce terminal or JSON reports with configurable commit-blocking thresholds.
- Keep staged source code on your device with local Ollama inference.

Repository: [Akshai-Krishna-KP/stagelens](https://github.com/Akshai-Krishna-KP/stagelens).

## Installation

Requires Python 3.14+, Git, and a local Ollama installation for AI reviews.
Clone the repository and install its dependencies:

```bash
git clone https://github.com/Akshai-Krishna-KP/stagelens.git
cd stagelens
uv sync
uv run stagelens --help
```

Alternatively, `python -m pip install .` installs the `stagelens` command
into your active Python environment. Install an automatic commit check with
`stagelens hooks install` in the repository you want to review.

## Quick start

```bash
ollama serve
# In another terminal, search the live catalog and save a model tag:
uv run stagelens models
# Download your chosen tag (replace MODEL:TAG with the selection):
ollama pull MODEL:TAG

uv run stagelens doctor

git add path/to/changed_file.py
uv run stagelens review
```

`uv run python -m stagelens` also runs a review. Reviews never open the TUI,
prompt, or download a model. An empty index exits before contacting Ollama or
inspecting hardware. There is no default model: select one with `models`, save
one with `config --model NAME:TAG`, or supply `review --model NAME:TAG`.
Fast local checks work without selecting a model.

## Search models in the terminal

```bash
uv run stagelens models
uv run stagelens models --query coder
```

The browser uses red accents and black contrast colors. Its main background
uses the terminal's default background, preserving transparency when enabled
in your terminal or compositor. StageLens does not set the terminal's opacity.

The Textual TUI searches Ollama's live public catalog, including namespaced
community models returned by the site. It does not bundle a model list.
Type a query and press Enter; Tab moves to results, arrow keys navigate, and
Enter opens a model's available tags. Choose an exact tag and press Enter,
Ctrl+S, or **Use selected tag** to save it. **More results** loads the next
search page. Escape returns to model search; Ctrl+Q cancels without saving.
Cloud-only tags are excluded because review inference runs locally.

Search uses Ollama's public HTML search and tag pages, with bounded requests
and visible loading/error states. It needs internet access and an interactive
terminal, but does not need a running Ollama service. If the website changes
or cannot be reached, retry or set a known tag directly using
`stagelens config --model NAME:TAG`. Selecting a model saves configuration;
it does not download weights. Existing saved model choices remain valid.

## Commands

```bash
# Regex and Python syntax checks only; works without Ollama:
stagelens review --fast

# Select a model for this invocation:
stagelens review --model qwen3.5:9b --timeout 180

# Machine-readable results; block on warnings as well as critical findings:
stagelens review --format json --fail-on warning

# Advisory findings: review errors still return a failing status:
stagelens review --fail-on never

# Larger patches need both an input limit and sufficient model context:
stagelens review --max-diff-bytes 16000 --context 32768

# Show configuration, or save supplied settings:
stagelens config
stagelens config --model gpt-oss:20b --context 8192 --timeout 120

# Assess the configured model or another candidate without downloading it:
stagelens doctor
stagelens doctor --model gpt-oss:20b --format json
```

Configuration defaults to `~/.config/stagelens/config.json` and respects
`XDG_CONFIG_HOME`. Existing model-only configurations remain supported.
When the new configuration is absent, StageLens reads the previous project's
`~/.config/git-ai-checker/config.json`. Saving settings writes the new location.
Command flags override saved settings. Malformed configurations produce an
error; they are never silently replaced. Configuration updates are atomic.

### Exit codes

| Code | Review command | Doctor command |
| --- | --- | --- |
| `0` | No findings meet the selected failure threshold | Estimated runnable |
| `1` | Findings meet the selected failure threshold | Estimated insufficient memory |
| `2` | Git, configuration, Ollama, response, or input-limit error | Unknown size or command error |
| `130` | Interrupted | Interrupted |

Default threshold: `critical`. `--fail-on warning` includes critical findings;
`--fail-on never` makes findings advisory but does not hide failed reviews.
JSON review reports include `ai_status`, `skipped_files`, and any local findings,
even when the AI stage fails. Text output also states which checks ran.

## Fast local checks

The normal review pipeline runs these before inference:

- Compiled regex rules inspect **added lines** for private-key headers,
  GitHub token patterns, AWS access key IDs, and merge-conflict markers.
- Complete staged `.py` blobs are compiled for syntax checking with the running
  Python version. Code is never executed, and unstaged edits cannot affect the result.
- Duplicate matches of the same rule within a file are collapsed. Matched
  credential text is not included in deterministic findings.

Critical local findings short-circuit inference so you can fix them immediately.
`--fast` bypasses AI entirely; a clean fast check does not imply an AI review.
Regex matches are heuristic: fixtures can trigger them, and unknown credential
formats can be missed. AWS key IDs and conflict markers are warnings; private-key
headers, token patterns, and Python syntax errors are critical.

Binary contents are skipped and their paths reported explicitly. Text files,
including documentation and lockfiles, remain eligible for AI review. Nothing
is silently truncated: the default AI diff limit is 4,000 UTF-8 bytes, with a
separate conservative context budget reserving room for instructions and output.
Use smaller staged changes or explicitly increase the limits. Collection also
caps each Git output at 2 MB, combined patch/Python content at 4 MB, and changed
files at 200. Unresolved index entries fail before review.

## Model and device suitability

`doctor` reports one of the three estimated ratings:

- **can run smoothly**: an estimated accelerated-memory fit with 25% headroom.
- **can run, but not optimal**: estimated CPU fit or limited GPU headroom.
- **cannot run this model**: insufficient currently available memory under the
  conservative assumptions below. Freeing memory or lowering context can change it.

Unknown model sizes receive **unknown**, rather than an invented rating.
The report includes available RAM, physical CPU cores, detected GPU, context size,
estimated required memory, and the source of the estimate.

Detection uses system RAM (including common Linux cgroup limits), NVIDIA
`nvidia-smi` when available, and shared memory on Apple Silicon. It considers
one NVIDIA card rather than assuming multi-GPU pooling. Other GPUs fall back
to CPU estimates; GPU detection does not prove Ollama driver compatibility.
Already loaded target-model memory is accounted for when Ollama reports it.

Installed model sizes take precedence over live registry manifest sizes. When
an uninstalled model is checked, only its manifest is fetched from Ollama's
public registry; no weights are downloaded. There are no hardcoded model sizes.
If neither local metadata nor the registry is available, size is reported as
unknown. Installed models can still be assessed offline. The memory
budget is weights × 1.15, plus 0.5 GiB runtime overhead and estimated FP16 KV
cache. Suitable attention metadata supplies a KV approximation; otherwise the
fallback is 1 GiB per 4,096 context tokens. Hybrid architectures, quantization,
and backend implementations can differ substantially. Shared Apple memory is
never added to RAM a second time. Split CPU/GPU offload and swap are not assumed.

This is a **capacity estimate, not a speed benchmark or a guarantee**. Thermal
limits, memory bandwidth, other workloads, accelerator support, and model details
affect actual performance. CPU-only fits are conservatively rated not optimal.
Missing Ollama metadata and registry failures are disclosed. A registry size
supports a rough pre-download estimate, while installed attention metadata can
improve the context-memory estimate. Tags and artifacts can change.

Full reviews run this preflight and stop when the estimate says the model
cannot fit. `--skip-hardware-check` overrides that estimate; actual loading may
still fail. It does not bypass response validation or allow cloud models.

## AI reliability and privacy

Ollama receives a JSON schema; Pydantic validates returned types, severities,
required fields, and agreement between critical findings and the summary flag.
Findings naming files outside the staged patch are rejected. Truncated responses,
invalid JSON, missing models, and timeouts are errors rather than clean reviews.
[Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs)
provides the schema mechanism.

Local model discovery, hardware preflight, and review requests share one
connection-pooled HTTP client. Model metadata is cached only for that review,
so preflight and inference do not fetch it twice. Service responses are limited
to 2 MB; no Ollama Python SDK is required.

The client connects explicitly to `127.0.0.1:11434`, ignoring `OLLAMA_HOST` and
HTTP proxy variables. Cloud-backed model metadata and `:cloud` tags are rejected.
Use a local model; the project does not support remote Ollama inference servers.
Catalog searches send the search query to `ollama.com`; hardware checks may
send an uninstalled model's name/tag to `registry.ollama.ai`. Staged diffs are
sent only to the local inference service, never to those catalog endpoints.
Diffs are labeled untrusted data in the prompt and no tools or code execution
are offered to the model. Prompt instructions are a mitigation, not proof of
resistance to prompt injection. AI findings can be incorrect or miss bugs;
keep conventional tests, linters, and human review in your workflow.

## Optional pre-commit hook

Attach StageLens to a repository with one command:

```bash
stagelens hooks install --repo /path/to/repository
# Fast local checks only, without Ollama or a selected model:
stagelens hooks install --repo /path/to/repository --fast
# Remove the StageLens hook:
stagelens hooks uninstall --repo /path/to/repository
```

Omit `--repo` to target the current repository. Every `git commit` now reviews
the staged snapshot and blocks on critical findings or review errors. The default
hook uses your saved model settings; select and install a model first. `--fast`
uses only local checks. Reinstalling updates a StageLens hook; existing hooks
from other tools are preserved and require manual integration.

Installation respects Git worktrees and `core.hooksPath` (a shared hooks path
affects all repositories using it). The hook remembers the installing Python
environment, so keep it installed and reinstall the hook if you move it.
Git has no native post-stage hook; use `stagelens review` after `git add` for
an immediate check. Hook installation does not modify your staged files.

## Development and tests

```bash
uv sync --locked
uv run python -m unittest discover -s tests -v
uv build
```

Tests use Python's standard-library `unittest`, temporary Git repositories, and
mocked Ollama responses. They do not download models or touch personal settings.
They cover staged versus unstaged content, literal paths, deleted/binary files,
CLI thresholds, schema failures, service errors, and model memory estimates.

## Project layout

The project uses uv's build backend (`uv_build`) and a `src/` package layout:

```text
pyproject.toml             # metadata, dependencies, command entry point
uv.lock                    # reproducible dependency resolution
src/stagelens/
    __init__.py
    __main__.py            # python -m stagelens
    cli.py                 # command orchestration
    config.py              # persisted settings
    catalog.py             # live search, tags, and manifest metadata
    tui.py                 # interactive model browser
    tui.tcss               # red, terminal-transparent TUI styles
    gitdiff.py             # staged Git snapshots
    hooks.py               # automatic pre-commit integration
    fastchecks.py          # deterministic checks
    model.py               # local Ollama inference
    ollama.py              # shared HTTP transport and request-scoped metadata
    model_names.py         # shared model/tag naming rules
    schemas.py             # validated review contracts
    hardware.py            # device-fit estimates
tests/                     # unittest, HTTP fixtures, headless TUI tests
```

Run commands through `uv run` or install the package; the previous root-level
`checker.py` script has been replaced by the CLI and module entry points.
The headless TUI tests exercise keyboard search, tag selection, pagination,
back navigation, cancellation, and recovery from network errors.
