"""
Layer 3 — POST /api/assistant/ through Django + DRF.

Uses ASSISTANT_CLIENT="fake" (the rule-based fake) for happy paths, so the real view, serializer,
agent loop and tools all run — only the model is replaced. Error paths swap in a ScriptedClient.
"""

from unittest.mock import patch

import anthropic
import httpx2
import pytest
from django.urls import reverse
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from pets import views
from pets.assistant.agent import TRUNCATED_SUFFIX, AssistantUnavailable, AssistantUpstreamError
from pets.assistant.fakes import ScriptedClient, make_message
from pets.models import Pet, PetShare, Vaccination, VetVisit, WeightRecord

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("clear_throttle_cache")]

URL = reverse("assistant-chat")


@pytest.fixture(autouse=True)
def fake_assistant(settings):
    settings.ASSISTANT_CLIENT = "fake"
    settings.ASSISTANT_RATE_LIMIT = "1000/min"
    settings.ASSISTANT_MAX_MESSAGES = 20
    settings.ASSISTANT_MAX_MESSAGE_CHARS = 2000
    settings.ASSISTANT_MAX_REPLY_CHARS = 8000


def client_for(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.create(user=user).key}")
    return client


@pytest.fixture
def owner_client(household):
    return client_for(household.owner)


def ask(text):
    return {"messages": [{"role": "user", "content": text}]}


def scripted_failure(error):
    return patch("pets.assistant.agent.get_client", return_value=ScriptedClient([error]))


def status_error(cls, code):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("internal upstream detail", response=httpx2.Response(code, request=request), body=None)


def db_counts():
    return {m.__name__: m.objects.count() for m in (Pet, PetShare, WeightRecord, Vaccination, VetVisit)}


class TestAssistantAuth:
    def test_assistant_requires_authentication(self, household):
        # Arrange
        client = APIClient()

        # Act
        response = client.post(URL, ask("What pets do I have?"), format="json")

        # Assert
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_assistant_rejects_invalid_token(self, household):
        # Arrange
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Token not-a-real-token")

        # Act
        response = client.post(URL, ask("What pets do I have?"), format="json")

        # Assert
        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    @pytest.mark.parametrize("method", ["get", "put", "patch", "delete"])
    def test_assistant_rejects_other_methods(self, owner_client, method):
        # Arrange (owner_client fixture)

        # Act
        response = getattr(owner_client, method)(URL)

        # Assert
        assert response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED


class TestAssistantValidation:
    @pytest.mark.parametrize(
        "body, error_fragment",
        [
            ({}, "This field is required."),
            ({"messages": []}, "This list may not be empty."),
            ({"messages": "What pets do I have?"}, "Expected a list of items"),
            ({"messages": [{"role": "user"}]}, "This field is required."),
            ({"messages": [{"role": "user", "content": "   "}]}, "This field may not be blank."),
            ({"messages": [{"role": "system", "content": "Hi"}]}, "is not a valid choice."),
            (
                {"messages": [{"role": "assistant", "content": "Hi"}]},
                "The first message must be from the user.",
            ),
            (
                {"messages": [
                    {"role": "user", "content": "Hi"},
                    {"role": "assistant", "content": "Hello"},
                ]},
                "The last message must be from the user.",
            ),
            (
                {"messages": [
                    {"role": "user", "content": "Hi"},
                    {"role": "user", "content": "Hello?"},
                ]},
                "Messages must alternate between user and assistant.",
            ),
            (
                {"messages": [{"role": "user", "content": "x" * 2001}]},
                "Message is too long (max 2000 characters).",
            ),
            (
                {"messages": [
                    {"role": "user", "content": "Hi"},
                    {"role": "assistant", "content": "x" * 8001},
                    {"role": "user", "content": "Thanks"},
                ]},
                "Message is too long (max 8000 characters).",
            ),
        ],
        ids=[
            "missing-messages", "empty-list", "not-a-list", "missing-content", "blank-content",
            "invalid-role", "starts-with-assistant", "ends-with-assistant", "not-alternating",
            "content-too-long", "assistant-content-too-long",
        ],
    )
    def test_assistant_rejects_invalid_body(self, owner_client, body, error_fragment):
        # Arrange (body from parametrize)

        # Act
        response = owner_client.post(URL, body, format="json")

        # Assert
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "messages" in response.data
        assert error_fragment in str(response.data["messages"])

    def test_assistant_rejects_too_many_messages(self, owner_client):
        # Arrange: 21 alternating messages, ending with the user
        messages = [
            {"role": "user" if i % 2 == 0 else "assistant", "content": f"message {i}"}
            for i in range(21)
        ]

        # Act
        response = owner_client.post(URL, {"messages": messages}, format="json")

        # Assert
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "Too many messages (max 20)" in str(response.data["messages"])

    def test_assistant_accepts_message_at_length_limit(self, owner_client):
        # Arrange
        body = ask("x" * 2000)

        # Act
        response = owner_client.post(URL, body, format="json")

        # Assert
        assert response.status_code == status.HTTP_200_OK

    def test_assistant_accepts_long_assistant_message_in_history(self, owner_client):
        # Arrange: an earlier assistant reply longer than the user-message limit
        body = {
            "messages": [
                {"role": "user", "content": "Tell me everything about my pets."},
                {"role": "assistant", "content": "x" * 8000},
                {"role": "user", "content": "What pets do I have?"},
            ]
        }

        # Act
        response = owner_client.post(URL, body, format="json")

        # Assert
        assert response.status_code == status.HTTP_200_OK

    def test_assistant_accepts_its_own_truncated_reply_in_history(self, owner_client):
        # Arrange: the model hits max_tokens with a reply far longer than any message limit
        long_reply = make_message("Zorblax weighed 1.2 kg. " * 1000, stop_reason="max_tokens")
        with patch("pets.assistant.agent.get_client", return_value=ScriptedClient([long_reply])):
            first = owner_client.post(URL, ask("Tell me everything about my pets."), format="json")
        reply = first.data["reply"]

        # Act: send that reply back in the history, as the frontend does
        body = {
            "messages": [
                {"role": "user", "content": "Tell me everything about my pets."},
                {"role": "assistant", "content": reply},
                {"role": "user", "content": "What pets do I have?"},
            ]
        }
        response = owner_client.post(URL, body, format="json")

        # Assert
        assert first.status_code == status.HTTP_200_OK
        assert len(reply) <= 8000
        assert reply.endswith(TRUNCATED_SUFFIX)
        assert response.status_code == status.HTTP_200_OK

    def test_assistant_invalid_body_does_not_call_model(self, owner_client):
        # Arrange
        with patch("pets.views.run_agent") as run_agent:
            # Act
            response = owner_client.post(URL, {"messages": []}, format="json")

        # Assert
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        run_agent.assert_not_called()


class TestAssistantSuccess:
    def test_assistant_answers_question(self, owner_client):
        # Arrange (fake assistant is enabled by the autouse fixture)

        # Act
        response = owner_client.post(URL, ask("What pets do I have?"), format="json")

        # Assert
        assert response.status_code == status.HTTP_200_OK
        assert set(response.data) == {"reply", "stop_reason", "tool_calls"}
        assert "Pickwick (rabbit), Quillon (tortoise), Zorblax (ferret)" in response.data["reply"]
        assert response.data["stop_reason"] == "end_turn"
        assert response.data["tool_calls"] == [
            {"name": "list_pets", "input": {}, "is_error": False}
        ]

    def test_assistant_does_not_reveal_other_users_pets(self, owner_client):
        # Arrange (Mirabelle belongs to another user and is not shared)

        # Act
        response = owner_client.post(URL, ask("List every pet you know about."), format="json")

        # Assert
        assert response.status_code == status.HTTP_200_OK
        assert "Mirabelle" not in str(response.data)

    def test_assistant_answers_for_the_requesting_user(self, household):
        # Arrange: the stranger asks the same question
        client = client_for(household.stranger)

        # Act
        response = client.post(URL, ask("What pets do I have?"), format="json")

        # Assert
        assert "Mirabelle (cat)" in response.data["reply"]
        assert "Zorblax" not in response.data["reply"]

    def test_assistant_accepts_multi_turn_history(self, owner_client):
        # Arrange
        body = {
            "messages": [
                {"role": "user", "content": "Hi"},
                {"role": "assistant", "content": "Hello! Ask me about your pets."},
                {"role": "user", "content": "Any vaccines due?"},
            ]
        }

        # Act
        response = owner_client.post(URL, body, format="json")

        # Assert
        assert response.status_code == status.HTTP_200_OK
        assert response.data["tool_calls"][0]["name"] == "upcoming_vaccinations"
        assert "Distemper" in response.data["reply"]

    def test_assistant_does_not_modify_database(self, owner_client):
        # Arrange
        before = db_counts()

        # Act
        owner_client.post(URL, ask("What pets do I have?"), format="json")
        owner_client.post(URL, ask("Any vaccines due?"), format="json")

        # Assert
        assert db_counts() == before

    def test_assistant_passes_validated_messages_to_agent(self, owner_client, household):
        # Arrange
        body = ask("  What pets do I have?  ")
        with patch("pets.views.run_agent", wraps=views.run_agent) as spy:
            # Act
            owner_client.post(URL, body, format="json")

        # Assert: content was trimmed, and the agent ran as the authenticated user
        user, messages = spy.call_args.args
        assert user == household.owner
        assert [dict(m) for m in messages] == [{"role": "user", "content": "What pets do I have?"}]


class TestAssistantErrors:
    def test_assistant_returns_503_when_not_configured(self, owner_client, settings):
        # Arrange
        settings.ASSISTANT_CLIENT = "real"
        settings.ANTHROPIC_API_KEY = ""

        # Act
        response = owner_client.post(URL, ask("What pets do I have?"), format="json")

        # Assert
        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.data == {"detail": AssistantUnavailable.user_message}

    def test_assistant_returns_503_when_api_key_rejected(self, owner_client):
        # Arrange
        with scripted_failure(status_error(anthropic.AuthenticationError, 401)):
            # Act
            response = owner_client.post(URL, ask("What pets do I have?"), format="json")

        # Assert
        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE

    @pytest.mark.parametrize(
        "error",
        [
            status_error(anthropic.RateLimitError, 429),
            status_error(anthropic.OverloadedError, 529),
            status_error(anthropic.InternalServerError, 500),
        ],
        ids=["rate-limited", "overloaded", "server-error"],
    )
    def test_assistant_returns_502_on_upstream_failure(self, owner_client, error):
        # Arrange
        with scripted_failure(error):
            # Act
            response = owner_client.post(URL, ask("What pets do I have?"), format="json")

        # Assert
        assert response.status_code == status.HTTP_502_BAD_GATEWAY
        assert response.data == {"detail": AssistantUpstreamError.user_message}

    def test_assistant_error_does_not_leak_internal_details(self, owner_client):
        # Arrange
        with scripted_failure(status_error(anthropic.BadRequestError, 400)):
            # Act
            response = owner_client.post(URL, ask("What pets do I have?"), format="json")

        # Assert
        assert "internal upstream detail" not in str(response.data)


class TestAssistantThrottle:
    def test_assistant_rate_limits_per_user(self, owner_client, settings):
        # Arrange
        settings.ASSISTANT_RATE_LIMIT = "2/min"

        # Act
        codes = [
            owner_client.post(URL, ask("What pets do I have?"), format="json").status_code
            for _ in range(3)
        ]

        # Assert
        assert codes == [200, 200, 429]

    def test_assistant_rate_limit_is_tracked_per_user(self, owner_client, household, settings):
        # Arrange
        settings.ASSISTANT_RATE_LIMIT = "1/min"
        other_client = client_for(household.stranger)
        owner_client.post(URL, ask("What pets do I have?"), format="json")

        # Act
        owner_second = owner_client.post(URL, ask("What pets do I have?"), format="json")
        other_first = other_client.post(URL, ask("What pets do I have?"), format="json")

        # Assert
        assert owner_second.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert other_first.status_code == status.HTTP_200_OK

    def test_assistant_rate_limit_does_not_apply_to_other_endpoints(self, owner_client, settings):
        # Arrange
        settings.ASSISTANT_RATE_LIMIT = "1/min"
        owner_client.post(URL, ask("What pets do I have?"), format="json")

        # Act
        response = owner_client.get(reverse("pet-list"))

        # Assert
        assert response.status_code == status.HTTP_200_OK
