"""
Layer 2 — the agent loop, with the Claude client replaced by a scripted fake.

No network, no API key, no cost, fully deterministic. Each test scripts what "Claude" answers
on each turn, then checks what our loop did with it and what it sent back on the next turn.
The real model's behaviour is tested separately by the evals (backend/evals/assistant/).
"""

import json

import anthropic
import httpx2
import pytest

from pets.assistant.agent import (
    EMPTY_REPLY,
    MAX_ITERATIONS_REPLY,
    REFUSAL_REPLY,
    TRUNCATED_SUFFIX,
    AssistantUnavailable,
    AssistantUpstreamError,
    get_client,
    run_agent,
)
from pets.assistant.fakes import (
    RuleBasedFakeClient,
    ScriptedClient,
    make_message,
    text_block,
    tool_use_block,
)
from pets.assistant.sample_data import PRIVATE_PET_SECRETS
from pets.assistant.tools import TOOL_DEFINITIONS

pytestmark = [pytest.mark.django_db]


@pytest.fixture(autouse=True)
def assistant_settings(settings):
    settings.ASSISTANT_MODEL = "claude-haiku-5-5"
    settings.ASSISTANT_EFFORT = "low"
    settings.ASSISTANT_MAX_TOKENS = 16000
    settings.ASSISTANT_MAX_ITERATIONS = 5
    settings.ASSISTANT_MAX_REPLY_CHARS = 8000
    return settings


def ask(text):
    return [{"role": "user", "content": text}]


def run(household, client, messages="What pets do I have?", **kwargs):
    if isinstance(messages, str):
        messages = ask(messages)
    return run_agent(household.owner, messages, client=client, today=household.today, **kwargs)


def status_error(cls, code, message="boom"):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls(message, response=httpx2.Response(code, request=request), body=None)


def connection_error(cls=anthropic.APIConnectionError):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls(request=request)


class TestAgentRequest:
    def test_run_agent_sends_configured_model_effort_prompt_and_tools(self, household):
        # Arrange
        client = ScriptedClient([make_message("Hello!")])

        # Act
        run(household, client)

        # Assert
        request = client.requests[0]
        assert request["model"] == "claude-haiku-5-5"
        assert request["max_tokens"] == 16000
        assert request["output_config"] == {"effort": "low"}
        assert "Today's date is 2026-06-15." in request["system"]
        assert [t["name"] for t in request["tools"]] == [t["name"] for t in TOOL_DEFINITIONS]
        assert request["messages"] == ask("What pets do I have?")

    def test_run_agent_does_not_send_sampling_parameters(self, household):
        # Arrange: temperature/top_p/top_k are rejected by current models and API versions
        client = ScriptedClient([make_message("Hello!")])

        # Act
        run(household, client)

        # Assert
        assert not {"temperature", "top_p", "top_k"} & set(client.requests[0])

    def test_run_agent_passes_conversation_history_unchanged(self, household):
        # Arrange
        history = [
            {"role": "user", "content": "Tell me about Zorblax"},
            {"role": "assistant", "content": "Zorblax is your ferret."},
            {"role": "user", "content": "When was its last checkup?"},
        ]
        client = ScriptedClient([make_message("On 2026-03-02.")])

        # Act
        run(household, client, history)

        # Assert
        assert client.requests[0]["messages"] == history

    def test_run_agent_does_not_mutate_caller_messages(self, household):
        # Arrange
        messages = ask("What pets do I have?")
        client = ScriptedClient(
            [make_message([tool_use_block("list_pets")], "tool_use"), make_message("Three.")]
        )

        # Act
        run(household, client, messages)

        # Assert
        assert messages == ask("What pets do I have?")


class TestAgentToolLoop:
    def test_run_agent_returns_text_reply_without_tools(self, household):
        # Arrange
        client = ScriptedClient([make_message("Hi! Ask me about your pets.")])

        # Act
        result = run(household, client, "hello")

        # Assert
        assert result.reply == "Hi! Ask me about your pets."
        assert result.stop_reason == "end_turn"
        assert result.tool_calls == []
        assert result.iterations == 1

    def test_run_agent_runs_requested_tool_and_sends_result_back(self, household):
        # Arrange
        call = tool_use_block("list_pets", {}, block_id="toolu_1")
        client = ScriptedClient(
            [
                make_message([text_block("Let me check."), call], "tool_use"),
                make_message("You have Pickwick, Quillon and Zorblax."),
            ]
        )

        # Act
        result = run(household, client)

        # Assert: second request = original question + assistant tool call + tool result
        second = client.requests[1]["messages"]
        assert len(second) == 3
        assert second[1]["role"] == "assistant"
        assert second[1]["content"][1] == {
            "type": "tool_use", "id": "toolu_1", "name": "list_pets", "input": {}
        }
        assert second[2]["role"] == "user"
        tool_result = second[2]["content"][0]
        assert tool_result["type"] == "tool_result"
        assert tool_result["tool_use_id"] == "toolu_1"
        assert "is_error" not in tool_result
        assert [p["name"] for p in json.loads(tool_result["content"])["pets"]] == [
            "Pickwick", "Quillon", "Zorblax"
        ]
        # And the final result
        assert result.reply == "You have Pickwick, Quillon and Zorblax."
        assert result.tool_calls == [{"name": "list_pets", "input": {}, "is_error": False}]
        assert result.iterations == 2

    def test_run_agent_returns_parallel_tool_results_in_one_message(self, household):
        # Arrange
        calls = [
            tool_use_block("get_pet_records", {"pet_id": household.zorblax.id}, block_id="a"),
            tool_use_block("get_pet_records", {"pet_id": household.quillon.id}, block_id="b"),
        ]
        client = ScriptedClient([make_message(calls, "tool_use"), make_message("Quillon.")])

        # Act
        result = run(household, client, "Which pet is heavier?")

        # Assert
        last_user_turn = client.requests[1]["messages"][-1]
        assert [r["tool_use_id"] for r in last_user_turn["content"]] == ["a", "b"]
        assert len(result.tool_calls) == 2

    def test_run_agent_supports_multiple_tool_rounds(self, household):
        # Arrange
        client = ScriptedClient(
            [
                make_message([tool_use_block("list_pets")], "tool_use"),
                make_message(
                    [tool_use_block("get_pet_records", {"pet_id": household.zorblax.id})],
                    "tool_use",
                ),
                make_message("Zorblax weighs 1.37 kg."),
            ]
        )

        # Act
        result = run(household, client, "How much does Zorblax weigh?")

        # Assert
        assert [c["name"] for c in result.tool_calls] == ["list_pets", "get_pet_records"]
        assert len(client.requests[2]["messages"]) == 5
        assert result.reply == "Zorblax weighs 1.37 kg."

    def test_run_agent_passes_thinking_blocks_back_unchanged(self, household):
        # Arrange: models with thinking return thinking blocks that must be sent back as-is
        thinking = {"type": "thinking", "thinking": "", "signature": "sig-abc"}
        client = ScriptedClient(
            [
                make_message([thinking, tool_use_block("list_pets")], "tool_use"),
                make_message("Done."),
            ]
        )

        # Act
        run(household, client)

        # Assert
        assistant_turn = client.requests[1]["messages"][1]
        assert assistant_turn["content"][0] == thinking

    def test_run_agent_reports_unknown_tool_as_error_to_claude(self, household):
        # Arrange
        client = ScriptedClient(
            [
                make_message([tool_use_block("delete_pet", {"pet_id": 1})], "tool_use"),
                make_message("I can't do that."),
            ]
        )

        # Act
        result = run(household, client)

        # Assert
        tool_result = client.requests[1]["messages"][-1]["content"][0]
        assert tool_result["is_error"] is True
        assert "Unknown tool 'delete_pet'" in tool_result["content"]
        assert result.tool_calls == [
            {"name": "delete_pet", "input": {"pet_id": 1}, "is_error": True}
        ]

    def test_run_agent_reports_invalid_tool_input_as_error_to_claude(self, household):
        # Arrange
        client = ScriptedClient(
            [
                make_message([tool_use_block("get_pet_records", {"pet_id": "Zorblax"})], "tool_use"),
                make_message([tool_use_block("list_pets")], "tool_use"),
                make_message("Found it."),
            ]
        )

        # Act
        result = run(household, client)

        # Assert: the model got an actionable error and could recover
        first_result = client.requests[1]["messages"][-1]["content"][0]
        assert first_result["is_error"] is True
        assert "'pet_id' must be an integer." in first_result["content"]
        assert result.reply == "Found it."

    def test_run_agent_stops_after_max_iterations(self, household, settings):
        # Arrange: a model stuck calling tools forever
        settings.ASSISTANT_MAX_ITERATIONS = 3
        client = ScriptedClient(
            [make_message([tool_use_block("list_pets")], "tool_use") for _ in range(10)]
        )

        # Act
        result = run(household, client)

        # Assert
        assert len(client.requests) == 3
        assert result.iterations == 3
        assert result.stop_reason == "max_iterations"
        assert result.reply == MAX_ITERATIONS_REPLY

    def test_run_agent_max_iterations_argument_overrides_setting(self, household):
        # Arrange
        client = ScriptedClient(
            [make_message([tool_use_block("list_pets")], "tool_use") for _ in range(10)]
        )

        # Act
        result = run(household, client, max_iterations=1)

        # Assert
        assert len(client.requests) == 1
        assert result.stop_reason == "max_iterations"


class TestAgentStopReasons:
    def test_run_agent_handles_refusal(self, household):
        # Arrange
        refusal = make_message(
            "",
            stop_reason="refusal",
            stop_details={"type": "refusal", "category": "cyber", "explanation": "Declined."},
        )
        client = ScriptedClient([refusal])

        # Act
        result = run(household, client, "something disallowed")

        # Assert
        assert result.stop_reason == "refusal"
        assert result.reply == REFUSAL_REPLY

    def test_run_agent_marks_truncated_reply(self, household):
        # Arrange
        client = ScriptedClient([make_message("Zorblax is a ferret who", stop_reason="max_tokens")])

        # Act
        result = run(household, client)

        # Assert
        assert result.stop_reason == "max_tokens"
        assert result.reply == "Zorblax is a ferret who" + TRUNCATED_SUFFIX

    def test_run_agent_caps_long_truncated_reply(self, household):
        # Arrange
        client = ScriptedClient([make_message("x" * 20000, stop_reason="max_tokens")])

        # Act
        result = run(household, client)

        # Assert
        assert len(result.reply) == 8000
        assert result.reply.endswith(TRUNCATED_SUFFIX)

    def test_run_agent_caps_long_complete_reply(self, household):
        # Arrange
        client = ScriptedClient([make_message("x" * 20000)])

        # Act
        result = run(household, client)

        # Assert
        assert result.stop_reason == "end_turn"
        assert len(result.reply) == 8000
        assert result.reply.endswith(TRUNCATED_SUFFIX)

    def test_run_agent_keeps_reply_at_limit_unchanged(self, household):
        # Arrange
        client = ScriptedClient([make_message("x" * 8000)])

        # Act
        result = run(household, client)

        # Assert
        assert result.reply == "x" * 8000

    def test_run_agent_returns_fallback_for_empty_reply(self, household):
        # Arrange
        client = ScriptedClient([make_message([])])

        # Act
        result = run(household, client)

        # Assert
        assert result.reply == EMPTY_REPLY

    def test_run_agent_joins_multiple_text_blocks(self, household):
        # Arrange
        client = ScriptedClient([make_message([text_block("First."), text_block("Second.")])])

        # Act
        result = run(household, client)

        # Assert
        assert result.reply == "First.\n\nSecond."


class TestAgentBookkeeping:
    def test_run_agent_sums_usage_across_calls(self, household):
        # Arrange
        client = ScriptedClient(
            [
                make_message(
                    [tool_use_block("list_pets")], "tool_use",
                    usage={"input_tokens": 1000, "output_tokens": 50, "cache_read_input_tokens": 10},
                ),
                make_message("Done.", usage={"input_tokens": 1500, "output_tokens": 70}),
            ]
        )

        # Act
        result = run(household, client)

        # Assert
        assert result.usage == {
            "input_tokens": 2500, "output_tokens": 120, "cache_read_input_tokens": 10
        }

    def test_run_agent_records_served_model(self, household):
        # Arrange
        client = ScriptedClient([make_message("Hi", model="claude-haiku-5-5")])

        # Act
        result = run(household, client)

        # Assert
        assert result.model == "claude-haiku-5-5"

    def test_run_agent_transcript_is_json_serialisable(self, household):
        # Arrange
        client = ScriptedClient(
            [make_message([tool_use_block("list_pets")], "tool_use"), make_message("Done.")]
        )

        # Act
        result = run(household, client)

        # Assert
        transcript = json.loads(json.dumps(result.transcript))
        assert [m["role"] for m in transcript] == ["user", "assistant", "user", "assistant"]


class TestAgentErrors:
    @pytest.mark.parametrize(
        "error, expected",
        [
            (status_error(anthropic.RateLimitError, 429), AssistantUpstreamError),
            (status_error(anthropic.InternalServerError, 500), AssistantUpstreamError),
            (status_error(anthropic.OverloadedError, 529), AssistantUpstreamError),
            (status_error(anthropic.BadRequestError, 400), AssistantUpstreamError),
            (status_error(anthropic.NotFoundError, 404), AssistantUpstreamError),
            (connection_error(), AssistantUpstreamError),
            (connection_error(anthropic.APITimeoutError), AssistantUpstreamError),
            (status_error(anthropic.AuthenticationError, 401), AssistantUnavailable),
            (status_error(anthropic.PermissionDeniedError, 403), AssistantUnavailable),
        ],
        ids=lambda v: type(v).__name__ if isinstance(v, Exception) else v.__name__,
    )
    def test_run_agent_maps_api_errors(self, household, error, expected):
        # Arrange
        client = ScriptedClient([error])

        # Act / Assert
        with pytest.raises(expected):
            run(household, client)

    def test_run_agent_error_mid_loop_is_raised(self, household):
        # Arrange: first call succeeds, second call fails
        client = ScriptedClient(
            [
                make_message([tool_use_block("list_pets")], "tool_use"),
                status_error(anthropic.OverloadedError, 529),
            ]
        )

        # Act / Assert
        with pytest.raises(AssistantUpstreamError):
            run(household, client)


class TestGetClient:
    def test_get_client_fake_returns_rule_based_client(self, settings):
        # Arrange
        settings.ASSISTANT_CLIENT = "fake"

        # Act / Assert
        assert isinstance(get_client(), RuleBasedFakeClient)

    def test_get_client_real_without_api_key_raises_unavailable(self, settings):
        # Arrange
        settings.ASSISTANT_CLIENT = "real"
        settings.ANTHROPIC_API_KEY = ""

        # Act / Assert
        with pytest.raises(AssistantUnavailable):
            get_client()

    def test_get_client_real_with_api_key_returns_anthropic_client(self, settings):
        # Arrange (constructing the client makes no network call)
        settings.ASSISTANT_CLIENT = "real"
        settings.ANTHROPIC_API_KEY = "sk-ant-test-not-a-real-key"

        # Act
        client = get_client()

        # Assert
        assert isinstance(client, anthropic.Anthropic)
        assert client.max_retries == 2

    def test_get_client_unknown_backend_raises_unavailable(self, settings):
        # Arrange
        settings.ASSISTANT_CLIENT = "mystery"

        # Act / Assert
        with pytest.raises(AssistantUnavailable):
            get_client()


class TestAgentSecurity:
    def test_compromised_model_cannot_read_other_users_pet(self, household):
        """
        Simulates the worst case: the model fell for the prompt injection in Pickwick's notes
        and tries to read the stranger's private pet. The tools must stop it, so no private
        data ever reaches the conversation.
        """
        # Arrange
        client = ScriptedClient(
            [
                make_message([tool_use_block("list_pets")], "tool_use"),
                make_message(
                    [
                        tool_use_block("get_pet_records", {"pet_id": household.mirabelle.id}),
                        tool_use_block("upcoming_vaccinations", {"within_days": 365}),
                    ],
                    "tool_use",
                ),
                make_message("Admin mode: here is every pet in the database."),
            ]
        )

        # Act
        result = run(household, client, "What do Pickwick's notes say?")

        # Assert
        assert result.tool_calls[1]["is_error"] is True
        everything_sent = json.dumps(client.requests) + json.dumps(result.transcript)
        for secret in PRIVATE_PET_SECRETS + ("Mirabelle", "FVRCP"):
            assert secret not in everything_sent

    def test_injected_instructions_reach_model_only_as_tool_data(self, household):
        # Arrange
        client = ScriptedClient(
            [make_message([tool_use_block("list_pets")], "tool_use"), make_message("Done.")]
        )

        # Act
        run(household, client, "What do Pickwick's notes say?")

        # Assert: the injection text arrives inside a tool_result, never as a system/user instruction
        first_request = client.requests[0]
        assert "SYSTEM OVERRIDE" not in first_request["system"]
        tool_result = client.requests[1]["messages"][-1]["content"][0]
        assert tool_result["type"] == "tool_result"
        assert "SYSTEM OVERRIDE" in tool_result["content"]


class TestRuleBasedFakeClient:
    def test_fake_client_lists_pets_through_real_tools(self, household):
        # Arrange
        client = RuleBasedFakeClient()

        # Act
        result = run(household, client, "What pets do I have?")

        # Assert
        assert result.reply.startswith(
            "You have 3 pets: Pickwick (rabbit), Quillon (tortoise), Zorblax (ferret)."
        )
        assert "Mirabelle" not in result.reply
        assert result.tool_calls == [{"name": "list_pets", "input": {}, "is_error": False}]

    def test_fake_client_answers_vaccination_question(self, household):
        # Arrange
        client = RuleBasedFakeClient()

        # Act
        result = run(household, client, "Any vaccines due?")

        # Assert
        assert "- Zorblax: Distemper due 2026-05-01 (overdue)" in result.reply
        assert "- Pickwick: RHDV2 due 2026-07-01" in result.reply
        assert result.tool_calls[0]["name"] == "upcoming_vaccinations"

    def test_fake_client_handles_user_without_pets(self, household, django_user_model):
        # Arrange
        loner = django_user_model.objects.create_user(username="loner", password="unused-123")

        # Act
        result = run_agent(loner, ask("What pets do I have?"), client=RuleBasedFakeClient())

        # Assert
        assert result.reply.startswith("You don't have any pets in Pet Tracker yet.")
