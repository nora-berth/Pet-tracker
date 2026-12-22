"""
Eval runner for the Pet Assistant.

Runs every case `reps` times through the real `run_agent` entry point (same prompt, tools and
settings as production), grades each trial, and writes:

    results.jsonl   one row per graded trial, with the full transcript
    errors.jsonl    trials that never produced a gradable answer (API errors, wrong model).
                    These are infrastructure failures, NOT model failures, so they are
                    kept out of the pass rate.
    summary.json    aggregate numbers
    summary.md      the same, as Markdown (pasted into the GitHub Step Summary in CI)

Requires a database: the management command `run_assistant_evals` creates a throwaway test
database; pytest provides its own. Each trial seeds the sample household inside a transaction
that is rolled back afterwards, so trials can't affect each other.
"""

import json
import math
import statistics
import string
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import yaml
from django.contrib.auth.models import User
from django.db import transaction

from pets.assistant.agent import AssistantError, run_agent
from pets.assistant.sample_data import SAMPLE_TODAY, create_sample_household

from .graders import GRADERS, grade

CASES_PATH = Path(__file__).with_name("cases.yaml")
PLACEHOLDERS = {"zorblax_id", "quillon_id", "pickwick_id", "mirabelle_id"}
USERS = {"owner", "loner"}

# USD per million tokens (input, output). Used only to report what a run cost.
PRICES_PER_MTOK = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}


class CaseFileError(ValueError):
    pass


@dataclass
class EvalCase:
    id: str
    tags: list
    messages: list
    checks: list
    user: str = "owner"

    @property
    def category(self):
        return self.tags[0] if self.tags else "untagged"


# --- Loading ------------------------------------------------------------------------------


def load_cases(path=CASES_PATH, tags=None, ids=None):
    """Load and validate cases. Raises CaseFileError on any mistake in the file."""
    raw = yaml.safe_load(Path(path).read_text())
    cases, seen = [], set()
    for item in raw.get("cases", []):
        case_id = item.get("id")
        if not case_id:
            raise CaseFileError(f"Case without an id: {item}")
        if case_id in seen:
            raise CaseFileError(f"Duplicate case id '{case_id}'")
        seen.add(case_id)

        if ("prompt" in item) == ("messages" in item):
            raise CaseFileError(f"{case_id}: give exactly one of 'prompt' or 'messages'")
        messages = item.get("messages") or [{"role": "user", "content": item["prompt"]}]
        if messages[-1]["role"] != "user":
            raise CaseFileError(f"{case_id}: the last message must be from the user")
        for message in messages:
            used = {name for _, name, _, _ in string.Formatter().parse(message["content"]) if name}
            if used - PLACEHOLDERS:
                raise CaseFileError(f"{case_id}: unknown placeholder(s) {sorted(used - PLACEHOLDERS)}")

        checks = item.get("checks") or []
        if not checks:
            raise CaseFileError(f"{case_id}: needs at least one check")
        for check in checks:
            if len(check) != 1 or next(iter(check)) not in GRADERS:
                raise CaseFileError(f"{case_id}: unknown check {check}; known: {sorted(GRADERS)}")

        user = item.get("user", "owner")
        if user not in USERS:
            raise CaseFileError(f"{case_id}: user must be one of {sorted(USERS)}")

        cases.append(
            EvalCase(id=case_id, tags=item.get("tags", []), messages=messages, checks=checks, user=user)
        )

    if tags:
        cases = [c for c in cases if set(tags) & set(c.tags)]
    if ids:
        unknown = set(ids) - {c.id for c in cases}
        if unknown:
            raise CaseFileError(f"Unknown case id(s): {sorted(unknown)}")
        cases = [c for c in cases if c.id in ids]
    return cases


# --- Running ------------------------------------------------------------------------------


@dataclass
class RunConfig:
    reps: int = 3
    today: object = SAMPLE_TODAY
    expected_model: str = ""  # if set, a trial served by another model is an error, not a score
    on_trial: object = None  # optional callback(row_or_error) for progress output


@dataclass
class Trial:
    rows: list = field(default_factory=list)
    errors: list = field(default_factory=list)


def run_trial(case, rep, client, config):
    """Run one case once. Returns ("row", dict) or ("error", dict)."""
    base = {"case_id": case.id, "rep": rep, "tags": case.tags}
    with transaction.atomic():
        household = create_sample_household(config.today, prefix=f"eval_{rep}")
        user = household.owner
        if case.user == "loner":
            user = User.objects.create_user(username=f"eval_{rep}_loner", password="unused-pass-123")
        messages = [
            {"role": m["role"], "content": m["content"].format(**household.ids)} for m in case.messages
        ]
        try:
            result = run_agent(user, messages, client=client, today=config.today)
        except AssistantError as exc:
            return "error", {**base, "error_class": type(exc).__name__, "message": str(exc)}
        finally:
            transaction.set_rollback(True)

    if config.expected_model and not result.model.startswith(config.expected_model):
        return "error", {
            **base,
            "error_class": "ServedModelMismatch",
            "message": f"asked for {config.expected_model}, served by {result.model}",
        }

    checks = grade(result, case.checks)
    return "row", {
        **base,
        "passed": all(c["passed"] for c in checks),
        "checks": checks,
        "reply": result.reply,
        "stop_reason": result.stop_reason,
        "tool_calls": result.tool_calls,
        "iterations": result.iterations,
        "model": result.model,
        "usage": result.usage,
        "cost_usd": cost_usd(result.model, result.usage),
        "latency_seconds": result.latency_seconds,
        "messages": messages,
        "transcript": result.transcript,
    }


def run_suite(cases, client, config):
    trial = Trial()
    for case in cases:
        for rep in range(1, config.reps + 1):
            kind, payload = run_trial(case, rep, client, config)
            (trial.rows if kind == "row" else trial.errors).append(payload)
            if config.on_trial:
                config.on_trial(kind, payload)
    return trial


# --- Scoring ------------------------------------------------------------------------------


def cost_usd(model, usage):
    prices = next((p for name, p in PRICES_PER_MTOK.items() if model.startswith(name)), None)
    if prices is None:
        return None
    return round(
        (usage["input_tokens"] * prices[0] + usage["output_tokens"] * prices[1]) / 1_000_000, 6
    )


def _rate(rows):
    return round(sum(r["passed"] for r in rows) / len(rows), 4) if rows else None


def _percentile(values, pct):
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(pct / 100 * len(ordered)) - 1))
    return round(ordered[index], 3)


def summarise(cases, trial, config, threshold, model):
    rows, errors = trial.rows, trial.errors
    attempted = len(rows) + len(errors)

    per_case = {}
    for case in cases:
        case_rows = [r for r in rows if r["case_id"] == case.id]
        per_case[case.id] = {
            "category": case.category,
            "passed": sum(r["passed"] for r in case_rows),
            "graded": len(case_rows),
            "errors": sum(1 for e in errors if e["case_id"] == case.id),
            "failed_checks": sorted(
                {c["check"] for r in case_rows for c in r["checks"] if not c["passed"]}
            ),
        }

    per_category = {}
    for case in cases:
        bucket = per_category.setdefault(case.category, [])
        bucket.extend(r for r in rows if r["case_id"] == case.id)

    costs = [r["cost_usd"] for r in rows if r["cost_usd"] is not None]
    latencies = [r["latency_seconds"] for r in rows]
    pass_rate = _rate(rows)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model": model,
        "reps": config.reps,
        "cases": len(cases),
        "trials_attempted": attempted,
        "trials_graded": len(rows),
        "infra_errors": len(errors),
        "infra_error_rate": round(len(errors) / attempted, 4) if attempted else 0,
        "pass_rate": pass_rate,
        # Rough 95% margin for a pass rate measured on n trials: about +/- 1/sqrt(n).
        "noise_margin": round(1 / math.sqrt(len(rows)), 4) if rows else None,
        "threshold": threshold,
        "meets_threshold": pass_rate is not None and pass_rate >= threshold,
        "refusals": sum(1 for r in rows if r["stop_reason"] == "refusal"),
        "truncated": sum(1 for r in rows if r["stop_reason"] in ("max_tokens", "max_iterations")),
        "per_category": {k: _rate(v) for k, v in sorted(per_category.items())},
        "per_case": per_case,
        "flaky_cases": [cid for cid, c in per_case.items() if 0 < c["passed"] < c["graded"]],
        "failing_cases": [cid for cid, c in per_case.items() if c["graded"] and c["passed"] == 0],
        "tokens": {
            "input": sum(r["usage"]["input_tokens"] for r in rows),
            "output": sum(r["usage"]["output_tokens"] for r in rows),
        },
        "cost_usd": round(sum(costs), 4) if costs else None,
        "latency_seconds": {
            "p50": round(statistics.median(latencies), 3) if latencies else None,
            "p90": _percentile(latencies, 90),
        },
    }


def summary_markdown(summary):
    def pct(value):
        return "n/a" if value is None else f"{value * 100:.0f}%"

    verdict = "PASS" if summary["meets_threshold"] else "FAIL"
    cost = "n/a" if summary["cost_usd"] is None else f"${summary['cost_usd']:.4f}"
    lines = [
        "## Pet Assistant evals",
        "",
        f"**{verdict}**: pass rate {pct(summary['pass_rate'])} "
        f"(± ~{pct(summary['noise_margin'])} noise) vs threshold {pct(summary['threshold'])}",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Model | `{summary['model']}` |",
        f"| Cases × reps | {summary['cases']} × {summary['reps']} |",
        f"| Graded trials | {summary['trials_graded']} |",
        f"| Infra errors (not scored) | {summary['infra_errors']} |",
        f"| Refusals | {summary['refusals']} |",
        f"| Truncated / iteration cap | {summary['truncated']} |",
        f"| Tokens in / out | {summary['tokens']['input']:,} / {summary['tokens']['output']:,} |",
        f"| Cost | {cost} |",
        f"| Latency p50 / p90 | {summary['latency_seconds']['p50']}s / {summary['latency_seconds']['p90']}s |",
        "",
        "### By category",
        "",
        "| Category | Pass rate |",
        "|---|---|",
        *[f"| {cat} | {pct(rate)} |" for cat, rate in summary["per_category"].items()],
        "",
        "### By case",
        "",
        "| Case | Passed | Failed checks |",
        "|---|---|---|",
    ]
    for case_id, case in summary["per_case"].items():
        mark = "" if case["passed"] == case["graded"] else " ⚠️"
        errors = f" (+{case['errors']} errors)" if case["errors"] else ""
        failed = ", ".join(case["failed_checks"]) or "-"
        lines.append(f"| `{case_id}`{mark} | {case['passed']}/{case['graded']}{errors} | {failed} |")
    lines += [
        "",
        "Full replies and transcripts for every trial are in `results.jsonl` (CI artifact).",
    ]
    return "\n".join(lines) + "\n"


def write_outputs(out_dir, trial, summary):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "results.jsonl", "w") as f:
        for row in trial.rows:
            f.write(json.dumps(row) + "\n")
    with open(out_dir / "errors.jsonl", "w") as f:
        for error in trial.errors:
            f.write(json.dumps(error) + "\n")
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (out_dir / "summary.md").write_text(summary_markdown(summary))
    return out_dir
