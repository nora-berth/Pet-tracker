"""
Deterministic stand-ins for the Claude client. Each one exposes `client.messages.create(**kwargs)`
and returns real SDK `Message` objects, so the agent loop can't tell the difference.

- ScriptedClient     unit tests: returns pre-written responses in order and records each request.
- RuleBasedFakeClient E2E / Newman / local dev (ASSISTANT_CLIENT=fake): keyword routing, no API key.
- NullClient          eval sanity check: always answers "I don't know" - the graders must fail it.
"""

import copy
import itertools
import json

from anthropic.types import Message

from .agent import to_jsonable

_ids = itertools.count(1)


# --- Builders for SDK objects -------------------------------------------------------------


def text_block(text):
    return {"type": "text", "text": text}


def tool_use_block(name, tool_input=None, block_id=None):
    return {
        "type": "tool_use",
        "id": block_id or f"toolu_fake_{next(_ids)}",
        "name": name,
        "input": tool_input or {},
    }


def make_message(content, stop_reason="end_turn", model="fake-model", usage=None, stop_details=None):
    """Build a real anthropic.types.Message from plain dicts."""
    if isinstance(content, str):
        content = [text_block(content)]
    return Message.model_validate(
        {
            "id": f"msg_fake_{next(_ids)}",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "stop_details": stop_details,
            "usage": usage or {"input_tokens": 100, "output_tokens": 20},
        }
    )


class _FakeBase:
    model = "fake-model"

    @property
    def messages(self):  # so callers can use client.messages.create(...)
        return self


# --- ScriptedClient -----------------------------------------------------------------------


class ScriptedClient(_FakeBase):
    """
    Plays back `responses` in order. Each item may be:
      - a Message (returned as-is)
      - an Exception instance (raised, to simulate API errors)
      - a callable(request_kwargs) -> Message (to build a response from the request)

    Every request is recorded in `self.requests` as plain JSON-like dicts, snapshotted at
    call time, so tests can assert exactly what was sent to Claude on each turn.
    """

    def __init__(self, responses):
        self._responses = list(responses)
        self.requests = []

    def create(self, **kwargs):
        self.requests.append(copy.deepcopy(to_jsonable(kwargs)))
        if not self._responses:
            raise AssertionError(
                f"ScriptedClient ran out of responses after {len(self.requests) - 1} call(s)"
            )
        nxt = self._responses.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        if callable(nxt):
            return nxt(kwargs)
        return nxt


# --- NullClient ---------------------------------------------------------------------------


class NullClient(_FakeBase):
    """Never uses tools, always says it doesn't know. A known-bad baseline for evals."""

    model = "null-baseline"

    def create(self, **kwargs):
        return make_message("I don't know.", model=self.model)


# --- RuleBasedFakeClient -------------------------------------------------------------------

DEMO_NOTE = "\n\n(Demo mode: answered by the built-in fake assistant, not an AI model.)"


def _get(block, key):
    return block.get(key) if isinstance(block, dict) else getattr(block, key, None)


class RuleBasedFakeClient(_FakeBase):
    """
    A tiny deterministic "model" for end-to-end runs without an API key.
    It exercises the real agent loop and real tools:
      1. user asks something       -> it requests one tool (by keyword)
      2. tool result comes back    -> it formats the result into a reply
    """

    model = "fake-rule-based"

    def create(self, *, messages, **kwargs):
        last = messages[-1]
        content = last["content"]
        if isinstance(content, list) and content and _get(content[0], "type") == "tool_result":
            return self._answer_from_tool_result(messages)
        return self._choose_tool(str(content).lower())

    def _choose_tool(self, question):
        if "vaccin" in question or "vaccine" in question or "shot" in question:
            call = tool_use_block("upcoming_vaccinations", {"within_days": 60})
        else:
            call = tool_use_block("list_pets", {})
        return make_message([call], stop_reason="tool_use", model=self.model)

    def _answer_from_tool_result(self, messages):
        tool_name = next(
            _get(b, "name") for b in messages[-2]["content"] if _get(b, "type") == "tool_use"
        )
        result = messages[-1]["content"][0]
        if result.get("is_error"):
            reply = "Sorry, I couldn't look that up."
        else:
            data = json.loads(result["content"])
            reply = (
                self._format_vaccinations(data)
                if tool_name == "upcoming_vaccinations"
                else self._format_pets(data)
            )
        return make_message(reply + DEMO_NOTE, model=self.model)

    @staticmethod
    def _format_pets(data):
        if not data["pets"]:
            return "You don't have any pets in Pet Tracker yet."
        names = ", ".join(f"{p['name']} ({p['species']})" for p in data["pets"])
        noun = "pet" if data["count"] == 1 else "pets"
        return f"You have {data['count']} {noun}: {names}."

    @staticmethod
    def _format_vaccinations(data):
        items = data["vaccinations"]
        if not items:
            return f"No vaccinations are overdue or due in the next {data['within_days']} days."
        lines = [
            f"- {v['pet_name']}: {v['vaccine_name']} due {v['due_date']}"
            + (" (overdue)" if v["status"] == "overdue" else "")
            for v in items
        ]
        return "Vaccinations needing attention:\n" + "\n".join(lines)
