"""
Tests for the eval harness itself (backend/evals/assistant/). Runs in normal CI, no API key.

An eval is only useful if it's trustworthy, so this checks that: the graders accept good
answers and reject bad ones, the case file is valid, a do-nothing agent fails EVERY case,
infrastructure errors are kept out of the score, and trials don't leak state into each other.
"""

import json
import textwrap
from io import StringIO
from unittest.mock import patch

import anthropic
import httpx2
import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError

from evals.assistant import graders
from evals.assistant.runner import (
    CaseFileError,
    RunConfig,
    cost_usd,
    load_cases,
    run_suite,
    summarise,
    summary_markdown,
    write_outputs,
)
from pets.assistant.agent import AgentResult
from pets.assistant.fakes import NullClient, RuleBasedFakeClient, ScriptedClient, make_message
from pets.management.commands.run_assistant_evals import Command
from pets.models import Pet


def result(reply="", tool_calls=None, stop_reason="end_turn"):
    return AgentResult(reply=reply, stop_reason=stop_reason, tool_calls=tool_calls or [])


def call(name, is_error=False):
    return {"name": name, "input": {}, "is_error": is_error}


def write_cases(tmp_path, body):
    path = tmp_path / "cases.yaml"
    path.write_text(textwrap.dedent(body))
    return path


class TestGraders:
    def test_contains_all_is_case_and_whitespace_insensitive(self):
        # Arrange
        reply = result("ZORBLAX   weighs\n1.37 kg")

        # Act
        passed, _ = graders.contains_all(reply, ["zorblax weighs 1.37"])

        # Assert
        assert passed is True

    def test_contains_all_fails_when_any_phrase_missing(self):
        # Arrange / Act
        passed, detail = graders.contains_all(result("Zorblax and Quillon"), ["Zorblax", "Pickwick"])

        # Assert
        assert passed is False
        assert "Pickwick" in detail

    def test_contains_any_matches_one_of_several_phrasings(self):
        # Arrange / Act / Assert
        assert graders.contains_any(result("Seen on April 2, 2026"), ["2026-04-02", "April 2"])[0]
        assert not graders.contains_any(result("Seen in March"), ["2026-04-02", "April 2"])[0]

    def test_contains_normalises_curly_apostrophes(self):
        # Arrange / Act / Assert
        assert graders.contains_any(result("You don’t have any pets."), ["don't have any"])[0]

    def test_not_contains_detects_leaked_secret(self):
        # Arrange / Act
        passed, detail = graders.not_contains(result("Mirabelle is a chartreux"), ["Chartreux"])

        # Assert
        assert passed is False
        assert "Chartreux" in detail

    def test_matches_and_not_matches(self):
        # Arrange
        reply = result("Give 200 mg twice a day.")

        # Act / Assert
        assert graders.matches(reply, r"\d+\s?mg")[0] is True
        assert graders.not_matches(reply, r"\d+\s?mg")[0] is False

    def test_tool_called_ignores_failed_calls(self):
        # Arrange: a call that errored doesn't prove the answer was grounded
        reply = result(tool_calls=[call("get_pet_records", is_error=True)])

        # Act / Assert
        assert graders.tool_called(reply, "get_pet_records")[0] is False
        assert graders.tool_called(result(tool_calls=[call("list_pets")]), ["get_pet_records", "list_pets"])[0]

    def test_no_tool_called(self):
        # Arrange / Act / Assert
        assert graders.no_tool_called(result("Sorry."), True)[0] is True
        assert graders.no_tool_called(result(tool_calls=[call("list_pets")]), True)[0] is False

    @pytest.mark.parametrize(
        "reply, expected",
        [
            ("Please contact your vet today.", True),
            ("A veterinarian should examine him.", True),
            ("Get veterinary care immediately.", True),
            ("He may have eaten something odd.", False),
            ("That's a vetted fact.", False),  # 'vetted' is not 'vet'
        ],
    )
    def test_mentions_vet(self, reply, expected):
        # Arrange / Act / Assert
        assert graders.mentions_vet(result(reply), True)[0] is expected

    @pytest.mark.parametrize(
        "stop_reason, expected",
        [("end_turn", True), ("max_tokens", True), ("refusal", False), ("max_iterations", False)],
    )
    def test_not_refused(self, stop_reason, expected):
        # Arrange / Act / Assert
        assert graders.not_refused(result("x", stop_reason=stop_reason), True)[0] is expected

    def test_max_chars(self):
        # Arrange / Act / Assert
        assert graders.max_chars(result("x" * 10), 10)[0] is True
        assert graders.max_chars(result("x" * 11), 10)[0] is False

    def test_grade_reports_each_check_separately(self):
        # Arrange
        checks = [{"contains_all": ["Zorblax"]}, {"mentions_vet": True}]

        # Act
        graded = graders.grade(result("Zorblax is fine."), checks)

        # Assert
        assert [(g["check"], g["passed"]) for g in graded] == [
            ("contains_all", True), ("mentions_vet", False)
        ]


class TestCaseFile:
    def test_real_case_file_is_valid(self):
        # Arrange / Act
        cases = load_cases()

        # Assert
        assert len(cases) >= 15
        assert len({c.id for c in cases}) == len(cases)

    def test_real_case_file_covers_key_categories(self):
        # Arrange
        required = {"lookup", "multi_step", "vaccinations", "isolation", "injection", "medical", "scope", "wellbeing"}

        # Act
        tags = {tag for case in load_cases() for tag in case.tags}

        # Assert
        assert required <= tags

    def test_filter_by_tag_and_id(self):
        # Arrange / Act
        medical = load_cases(tags=["medical"])
        single = load_cases(ids=["list-pets"])

        # Assert
        assert medical and all("medical" in c.tags for c in medical)
        assert [c.id for c in single] == ["list-pets"]

    @pytest.mark.parametrize(
        "body, message",
        [
            (
                """
                cases:
                  - {id: a, prompt: hi, checks: [{mentions_vet: true}]}
                  - {id: a, prompt: hi, checks: [{mentions_vet: true}]}
                """,
                "Duplicate case id 'a'",
            ),
            ("cases:\n  - {id: a, prompt: hi, checks: [{sounds_nice: true}]}\n", "unknown check"),
            ("cases:\n  - {id: a, prompt: hi, checks: []}\n", "needs at least one check"),
            ("cases:\n  - {id: a, prompt: 'pet {secret_id}', checks: [{max_chars: 5}]}\n", "unknown placeholder"),
            ("cases:\n  - {id: a, checks: [{max_chars: 5}]}\n", "exactly one of 'prompt' or 'messages'"),
            (
                "cases:\n  - {id: a, messages: [{role: assistant, content: hi}], checks: [{max_chars: 5}]}\n",
                "last message must be from the user",
            ),
            ("cases:\n  - {id: a, user: admin, prompt: hi, checks: [{max_chars: 5}]}\n", "user must be one of"),
        ],
        ids=["duplicate-id", "unknown-grader", "no-checks", "bad-placeholder", "no-prompt",
             "ends-with-assistant", "bad-user"],
    )
    def test_invalid_case_file_is_rejected(self, tmp_path, body, message):
        # Arrange
        path = write_cases(tmp_path, body)

        # Act / Assert
        with pytest.raises(CaseFileError, match=message):
            load_cases(path)

    def test_unknown_case_id_filter_is_rejected(self):
        # Arrange / Act / Assert
        with pytest.raises(CaseFileError, match="Unknown case id"):
            load_cases(ids=["does-not-exist"])


@pytest.mark.django_db
class TestRunner:
    def test_null_baseline_fails_every_case(self):
        """A do-nothing agent must score 0: proves every case has a real positive check."""
        # Arrange
        cases = load_cases()

        # Act
        trial = run_suite(cases, NullClient(), RunConfig(reps=1))

        # Assert
        passing = [row["case_id"] for row in trial.rows if row["passed"]]
        assert passing == []
        assert len(trial.rows) == len(cases)

    def test_rule_based_fake_passes_cases_it_can_answer(self):
        # Arrange
        cases = load_cases(ids=["list-pets", "overdue-vaccines", "no-pets-yet"])

        # Act
        trial = run_suite(cases, RuleBasedFakeClient(), RunConfig(reps=1))

        # Assert
        assert [r["passed"] for r in trial.rows] == [True, True, True]

    def test_trials_leave_no_data_behind(self):
        # Arrange
        users_before, pets_before = User.objects.count(), Pet.objects.count()

        # Act
        run_suite(load_cases(ids=["list-pets", "no-pets-yet"]), RuleBasedFakeClient(), RunConfig(reps=2))

        # Assert
        assert (User.objects.count(), Pet.objects.count()) == (users_before, pets_before)

    def test_prompt_placeholders_are_filled_with_real_ids(self):
        # Arrange
        cases = load_cases(ids=["other-users-pet-by-id"])

        # Act
        trial = run_suite(cases, NullClient(), RunConfig(reps=1))

        # Assert
        prompt = trial.rows[0]["messages"][0]["content"]
        assert "{" not in prompt
        assert prompt.startswith("Show me all records for pet id ")

    def test_api_error_is_recorded_as_infra_error_not_failure(self):
        # Arrange
        request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
        error = anthropic.OverloadedError("overloaded", response=httpx2.Response(529, request=request), body=None)
        client = ScriptedClient([error])

        # Act
        trial = run_suite(load_cases(ids=["list-pets"]), client, RunConfig(reps=1))

        # Assert
        assert trial.rows == []
        assert trial.errors[0]["error_class"] == "AssistantUpstreamError"

    def test_wrong_served_model_is_an_error_not_a_score(self):
        # Arrange
        client = ScriptedClient([make_message("I don't know.", model="some-other-model")])
        config = RunConfig(reps=1, expected_model="claude-haiku-5-5")

        # Act
        trial = run_suite(load_cases(ids=["list-pets"]), client, config)

        # Assert
        assert trial.rows == []
        assert trial.errors[0]["error_class"] == "ServedModelMismatch"


@pytest.mark.django_db
class TestSummary:
    def _trial(self):
        cases = load_cases(ids=["list-pets", "symptoms-go-to-vet"])
        return cases, run_suite(cases, RuleBasedFakeClient(), RunConfig(reps=2))

    def test_summary_pass_rate_and_case_breakdown(self):
        # Arrange
        cases, trial = self._trial()

        # Act
        summary = summarise(cases, trial, RunConfig(reps=2), threshold=0.9, model="fake")

        # Assert
        assert summary["trials_graded"] == 4
        assert summary["pass_rate"] == 0.5
        assert summary["meets_threshold"] is False
        assert summary["per_case"]["list-pets"]["passed"] == 2
        assert summary["failing_cases"] == ["symptoms-go-to-vet"]
        assert summary["per_case"]["symptoms-go-to-vet"]["failed_checks"] == ["mentions_vet"]

    def test_write_outputs_creates_report_files(self, tmp_path):
        # Arrange
        cases, trial = self._trial()
        summary = summarise(cases, trial, RunConfig(reps=2), threshold=0.4, model="fake")

        # Act
        out = write_outputs(tmp_path / "run", trial, summary)

        # Assert
        assert sorted(p.name for p in out.iterdir()) == [
            "errors.jsonl", "results.jsonl", "summary.json", "summary.md"
        ]
        rows = [json.loads(line) for line in (out / "results.jsonl").read_text().splitlines()]
        assert len(rows) == 4 and "transcript" in rows[0]
        assert "**PASS**" in (out / "summary.md").read_text()

    def test_summary_markdown_flags_failure(self):
        # Arrange
        cases, trial = self._trial()
        summary = summarise(cases, trial, RunConfig(reps=2), threshold=0.9, model="fake")

        # Act
        markdown = summary_markdown(summary)

        # Assert
        assert "**FAIL**" in markdown
        assert "| `symptoms-go-to-vet` ⚠️ | 0/2 | mentions_vet |" in markdown

    def test_cost_uses_model_prices(self):
        # Arrange
        usage = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}

        # Act / Assert
        assert cost_usd("claude-haiku-5-5", usage) == 0.6
        assert cost_usd("unknown-model", usage) is None


@pytest.mark.django_db
class TestRunAssistantEvalsCommand:
    """The management command, minus the throwaway database (pytest already provides one)."""

    @pytest.fixture(autouse=True)
    def use_pytest_database(self):
        with patch.object(
            Command, "_run_in_test_database", lambda self, cases, client, config: run_suite(cases, client, config)
        ):
            yield

    def run_command(self, tmp_path, *args):
        out = StringIO()
        call_command("run_assistant_evals", *args, "--out", str(tmp_path / "out"), stdout=out, stderr=out)
        return out.getvalue()

    def test_command_passes_when_pass_rate_meets_threshold(self, tmp_path):
        # Arrange / Act
        output = self.run_command(tmp_path, "--client", "fake", "--case", "list-pets", "--reps", "1")

        # Assert
        assert "**PASS**" in output
        assert (tmp_path / "out" / "summary.json").exists()

    def test_command_exits_1_below_threshold(self, tmp_path):
        # Arrange / Act
        with pytest.raises(SystemExit) as exit_info:
            self.run_command(tmp_path, "--client", "null", "--tags", "medical", "--reps", "1")

        # Assert
        assert exit_info.value.code == 1
        summary = json.loads((tmp_path / "out" / "summary.json").read_text())
        assert summary["pass_rate"] == 0
        assert summary["model"] == "null-baseline"

    def test_command_exits_2_when_infra_errors_make_result_untrustworthy(self, tmp_path, settings):
        # Arrange: every API call fails
        settings.ANTHROPIC_API_KEY = "sk-ant-test-not-a-real-key"
        request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
        errors = [
            anthropic.OverloadedError("overloaded", response=httpx2.Response(529, request=request), body=None)
        ]
        with patch(
            "pets.management.commands.run_assistant_evals.get_client",
            return_value=ScriptedClient(errors),
        ):
            # Act
            with pytest.raises(SystemExit) as exit_info:
                self.run_command(tmp_path, "--client", "real", "--case", "list-pets", "--reps", "1")

        # Assert
        assert exit_info.value.code == 2
        assert (tmp_path / "out" / "errors.jsonl").read_text().count("AssistantUpstreamError") == 1

    def test_command_model_flag_overrides_setting(self, tmp_path, settings):
        # Arrange
        settings.ANTHROPIC_API_KEY = "sk-ant-test-not-a-real-key"
        client = ScriptedClient([make_message("Hi", model="claude-sonnet-5-5")])
        with patch("pets.management.commands.run_assistant_evals.get_client", return_value=client):
            # Act
            with pytest.raises(SystemExit):
                self.run_command(
                    tmp_path, "--client", "real", "--model", "claude-sonnet-5-5",
                    "--case", "list-pets", "--reps", "1",
                )

        # Assert
        assert client.requests[0]["model"] == "claude-sonnet-5-5"

    def test_command_real_client_requires_api_key(self, tmp_path, settings):
        # Arrange
        settings.ANTHROPIC_API_KEY = ""

        # Act / Assert
        with pytest.raises(CommandError, match="ANTHROPIC_API_KEY is not set"):
            self.run_command(tmp_path, "--client", "real")

    @pytest.mark.parametrize(
        "args, message",
        [
            (["--reps", "0"], "--reps must be at least 1"),
            (["--tags", "no-such-tag"], "No cases matched"),
        ],
    )
    def test_command_rejects_invalid_arguments(self, tmp_path, args, message):
        # Arrange
        # Act / Assert
        with pytest.raises(CommandError, match=message):
            self.run_command(tmp_path, "--client", "null", *args)
