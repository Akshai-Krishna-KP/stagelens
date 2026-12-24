"""Command-line entry point for reviews, configuration, and model discovery."""

import argparse
import json
import sys

from pydantic import ValidationError
from rich.console import Console

from .config import Settings, config_path, load_settings, save_settings
from .fastchecks import run_checks
from .gitdiff import GitError, collect_staged
from .hardware import GIB, check_model
from .model import ModelError, review_code
from .schemas import Review


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Review staged Git changes with local checks and Ollama.")
    root.add_argument("--version", action="version", version="stagelens 0.1.0")
    commands = root.add_subparsers(dest="command", required=True)
    review = commands.add_parser("review", help="Review the index; never prompts or downloads models")
    review.add_argument("--fast", action="store_true", help="Only regex and staged Python syntax checks; no AI")
    review.add_argument("--fail-on", choices=("critical", "warning", "never"), default="critical")
    review.add_argument("--max-diff-bytes", type=int, default=4000, help="AI input limit (default: 4000)")
    review.add_argument("--skip-hardware-check", action="store_true", help="Bypass the estimated fit preflight")
    configure = commands.add_parser("config", help="Show settings, or update the supplied values")
    doctor = commands.add_parser("doctor", help="Estimate whether the selected model fits this device")
    models = commands.add_parser("models", help="Search Ollama's live catalog in an interactive TUI")
    models.add_argument("--query", default="", help="Initial model search text")
    models.set_defaults(format="text", model=None, timeout=None, context=None)
    for command in (review, configure, doctor):
        command.add_argument("--model", help="Ollama model tag (overrides saved model)")
        command.add_argument("--timeout", type=float, help="Ollama HTTP timeout in seconds (default: 120)")
        command.add_argument("--context", type=int, help="Context tokens (default: 8192)")
        command.add_argument("--format", choices=("text", "json"), default="text")
    return root


def emit(payload: dict, output: str) -> None:
    if output == "json":
        print(json.dumps(payload, ensure_ascii=True))
        return
    console = Console(markup=False, highlight=False)
    if "error" in payload and "summary" not in payload:
        console.print(f"Error: {payload['error']}")
    elif "rating" in payload:
        required = payload["estimated_required_bytes"]
        memory = "unknown" if required is None else f"{required / GIB:.1f} GiB"
        console.print(f"{payload['model']}: {payload['rating']} (estimate)")
        console.print(f"Required: {memory}; available RAM: {payload['device']['available_ram'] / GIB:.1f} GiB")
        console.print(f"GPU: {payload['device']['gpu_name']}; source: {payload['source']}")
        for note in payload["notes"]:
            console.print(f"- {note}")
    elif "summary" in payload:
        console.print(payload["summary"])
        for item in payload["findings"]:
            location = item["file"] + (f":{item['line']}" if item.get("line") else "")
            console.print(f"[{item['severity']}] {location}: {item['message']}")
        console.print(f"AI review: {payload['ai_status']}")
        if payload.get("hardware"):
            console.print(f"Model/device fit: {payload['hardware']['rating']} (estimate)")
        for path in payload.get("skipped_files", []):
            console.print(f"Skipped binary file: {path}")
        if payload.get("error"):
            console.print(f"Error: {payload['error']}")
    else:
        console.print(json.dumps(payload, indent=2))


def review(args, settings: Settings) -> tuple[dict, int]:
    if args.max_diff_bytes <= 0:
        raise ValueError("--max-diff-bytes must be greater than zero.")
    files = collect_staged()
    findings = run_checks(files)
    report = Review(has_critical_issues=any(f.severity == "CRITICAL" for f in findings),
                    summary="Local checks completed.", findings=findings).model_dump()
    report.update(ai_status="not requested", skipped_files=[f.path for f in files if f.binary],
                  model=settings.model, hardware=None)
    if not files:
        report.update(summary="No staged changes to review.", ai_status="not needed")
        return report, 0
    if args.fast:
        report["ai_status"] = "skipped (--fast); AI review was not performed"
    elif report["has_critical_issues"]:
        report["ai_status"] = "skipped: fix critical local findings before requesting AI review"
    else:
        diff = "\n".join(f.patch for f in files if not f.binary)
        if not diff:
            report["ai_status"] = "skipped: only binary changes; content was not reviewed"
        else:
            try:
                if settings.model is None:
                    raise ModelError("No model selected. Run stagelens models, or pass --model NAME:TAG.")
                if len(diff.encode()) > args.max_diff_bytes:
                    raise ModelError("Diff exceeds --max-diff-bytes; stage fewer changes or increase the limit and --context.")
                if not args.skip_hardware_check:
                    report["hardware"] = check_model(settings.model, settings.context, settings.timeout)
                    if report["hardware"]["rating"] == "cannot run this model":
                        raise ModelError("Model is estimated not to fit available memory. Run doctor, "
                                         "choose a smaller model, or override with --skip-hardware-check.")
                ai = review_code(diff, settings.model, timeout=settings.timeout, context=settings.context)
                paths = {f.path for f in files if not f.binary}
                if any(f.file not in paths for f in ai.findings):
                    raise ModelError("Model returned a finding for a file outside the staged diff.")
                merged = findings + ai.findings
                report.update(Review(
                    has_critical_issues=any(f.severity == "CRITICAL" for f in merged),
                    summary=ai.summary, findings=merged,
                ).model_dump())
                report["ai_status"] = "completed"
            except (ModelError, ValueError) as exc:
                report.update(ai_status="failed", error=str(exc))
                return report, 2
    blocked = (args.fail_on == "critical" and report["has_critical_issues"]) or (
        args.fail_on == "warning" and any(f["severity"] in ("CRITICAL", "WARNING") for f in report["findings"])
    )
    return report, int(blocked)


def main(argv: list[str] | None = None) -> int:
    values = list(sys.argv[1:] if argv is None else argv)
    if not values:
        values = ["review"]
    args = parser().parse_args(values)
    try:
        saved = load_settings()
        overrides = {key: getattr(args, key) for key in ("model", "timeout", "context")
                     if getattr(args, key) is not None}
        settings = Settings.model_validate({**saved.model_dump(), **overrides})
        if args.command == "config":
            if overrides:
                save_settings(settings)
            payload, code = {"path": str(config_path()), **settings.model_dump()}, 0
        elif args.command == "models":
            if not sys.stdin.isatty() or not sys.stdout.isatty():
                raise ValueError("Model search needs an interactive terminal. "
                                 "Use stagelens config --model NAME:TAG in scripts.")
            from .tui import browse_models

            selected = browse_models(args.query)
            if selected is not None:
                settings = Settings.model_validate({**settings.model_dump(), "model": selected})
                save_settings(settings)
                payload = {"model": selected, "path": str(config_path()),
                           "next_step": f"Install if needed: ollama pull {selected}"}
            else:
                payload = {"status": "Model selection cancelled; configuration unchanged."}
            code = 0
        elif args.command == "doctor":
            if settings.model is None:
                raise ValueError("No model selected. Run stagelens models, or pass --model NAME:TAG.")
            payload = check_model(settings.model, settings.context, settings.timeout)
            code = 1 if payload["rating"] == "cannot run this model" else 2 if payload["rating"] == "unknown" else 0
        else:
            payload, code = review(args, settings)
    except ValidationError:
        payload, code = {"error": "Invalid settings: use a nonempty model tag, timeout 0–3600 (exclusive of 0), "
                        "and context 4096–131072."}, 2
    except (GitError, ModelError, ValueError, OSError) as exc:
        payload, code = {"error": str(exc)}, 2
    except KeyboardInterrupt:
        payload, code = {"error": "Interrupted."}, 130
    emit(payload, args.format)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
