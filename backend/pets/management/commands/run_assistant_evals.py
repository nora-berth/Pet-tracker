"""
python manage.py run_assistant_evals [options]

Runs the Pet Assistant eval suite (backend/evals/assistant/) against a throwaway test database.
With --client real (the default) this calls the Claude API and costs money; see the README.

Exit codes: 0 = pass rate meets the threshold, 1 = below threshold,
            2 = too many infrastructure errors for the result to be trusted.
"""

from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from evals.assistant.runner import (
    RunConfig,
    load_cases,
    run_suite,
    summarise,
    summary_markdown,
    write_outputs,
)
from pets.assistant.agent import get_client
from pets.assistant.fakes import NullClient, RuleBasedFakeClient

RESULTS_ROOT = Path(settings.BASE_DIR) / "evals" / "assistant" / "results"
MAX_INFRA_ERROR_RATE = 0.10


class Command(BaseCommand):
    help = "Run the Pet Assistant eval suite and report a pass rate."

    def add_arguments(self, parser):
        parser.add_argument(
            "--client", choices=["real", "fake", "null"], default="real",
            help="real = Claude API (costs money); fake = rule-based stand-in; "
                 "null = always 'I don't know' (sanity check: should score ~0%%).",
        )
        parser.add_argument("--reps", type=int, default=3, help="Trials per case (default 3).")
        parser.add_argument(
            "--threshold", type=float, default=0.9,
            help="Minimum pass rate to exit 0 (default 0.9).",
        )
        parser.add_argument("--tags", default="", help="Comma-separated tags to run, e.g. medical,isolation.")
        parser.add_argument("--case", action="append", default=[], help="Run only this case id (repeatable).")
        parser.add_argument("--model", default="", help="Override ASSISTANT_MODEL for this run.")
        parser.add_argument("--out", default="", help="Output directory (default: evals/assistant/results/<timestamp>).")

    def handle(self, *args, **options):
        if options["reps"] < 1:
            raise CommandError("--reps must be at least 1")
        if options["model"]:
            settings.ASSISTANT_MODEL = options["model"]
        model = settings.ASSISTANT_MODEL

        tags = [t.strip() for t in options["tags"].split(",") if t.strip()]
        cases = load_cases(tags=tags or None, ids=options["case"] or None)
        if not cases:
            raise CommandError("No cases matched the filters.")

        client = self._client(options["client"])
        config = RunConfig(
            reps=options["reps"],
            expected_model=model if options["client"] == "real" else "",
            on_trial=self._progress,
        )
        out_dir = options["out"] or RESULTS_ROOT / datetime.now().strftime("%Y%m%d-%H%M%S")

        self.stdout.write(
            f"Running {len(cases)} case(s) × {config.reps} rep(s) with client={options['client']} "
            f"model={model}\n"
        )
        trial = self._run_in_test_database(cases, client, config)

        report_model = model if options["client"] == "real" else client.model
        summary = summarise(cases, trial, config, options["threshold"], report_model)
        out_dir = write_outputs(out_dir, trial, summary)

        self.stdout.write("\n" + summary_markdown(summary))
        self.stdout.write(f"Results written to {out_dir}\n")

        if summary["infra_error_rate"] > MAX_INFRA_ERROR_RATE:
            self.stderr.write(
                f"{summary['infra_errors']} trial(s) failed with infrastructure errors "
                f"({summary['infra_error_rate']:.0%}); the pass rate is not trustworthy. "
                f"See errors.jsonl."
            )
            raise SystemExit(2)
        if not summary["meets_threshold"]:
            raise SystemExit(1)

    def _client(self, kind):
        if kind == "fake":
            return RuleBasedFakeClient()
        if kind == "null":
            return NullClient()
        if not settings.ANTHROPIC_API_KEY:
            raise CommandError(
                "ANTHROPIC_API_KEY is not set. Add it to backend/.env, or use --client fake/null."
            )
        settings.ASSISTANT_CLIENT = "real"
        return get_client()

    def _run_in_test_database(self, cases, client, config):
        # A fresh, empty database for the run, destroyed afterwards: the eval never touches
        # your development data, and every run starts from the same state.
        old_name = connection.settings_dict["NAME"]
        connection.creation.create_test_db(verbosity=0, autoclobber=True, serialize=False)
        try:
            return run_suite(cases, client, config)
        finally:
            connection.creation.destroy_test_db(old_name, verbosity=0)

    def _progress(self, kind, payload):
        if kind == "row":
            mark = self.style.SUCCESS("pass") if payload["passed"] else self.style.ERROR("FAIL")
            failed = [c["check"] for c in payload["checks"] if not c["passed"]]
            detail = f"  ({', '.join(failed)})" if failed else ""
            self.stdout.write(f"  {mark}  {payload['case_id']} #{payload['rep']}{detail}")
        else:
            self.stdout.write(
                self.style.WARNING(f"  ERR   {payload['case_id']} #{payload['rep']}  {payload['error_class']}")
            )
