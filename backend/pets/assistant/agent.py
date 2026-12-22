"""
The agent loop.

    user question ─▶ Claude ─▶ stop_reason == "tool_use"? ─yes─▶ run tools ─▶ send results ─┐
                       ▲                     │ no                                            │
                       └─────────────────────┼───────────────────────────────────────────────┘
                                             ▼
                                        final answer

This is deliberately a hand-written loop rather than the SDK's beta Tool Runner, so every
step is visible and the Claude client can be swapped for a fake in tests (see fakes.py).
"""

import logging
import time
from dataclasses import dataclass, field
from datetime import date

import anthropic
from django.conf import settings

from .prompts import build_system_prompt
from .tools import TOOL_DEFINITIONS, execute_tool

logger = logging.getLogger(__name__)

REFUSAL_REPLY = "Sorry, I can't help with that request. Try asking about your pets' records."
MAX_ITERATIONS_REPLY = (
    "Sorry, I couldn't finish looking that up. Try asking a narrower question, "
    "for example about one pet."
)
TRUNCATED_SUFFIX = "\n\n(This answer was cut short.)"
EMPTY_REPLY = "Sorry, I don't have an answer for that."


class AssistantError(Exception):
    """Base class for errors the API view turns into an HTTP response."""

    status_code = 500
    user_message = "Pet Assistant ran into a problem. Please try again."


class AssistantUnavailable(AssistantError):
    """The assistant is not configured (no API key) or the key was rejected."""

    status_code = 503
    user_message = "Pet Assistant is not available right now."


class AssistantUpstreamError(AssistantError):
    """The Claude API failed (rate limit, overload, network, bad request)."""

    status_code = 502
    user_message = "Pet Assistant is busy or unreachable. Please try again in a moment."


@dataclass
class AgentResult:
    reply: str
    stop_reason: str  # end_turn | refusal | max_tokens | max_iterations | ...
    tool_calls: list = field(default_factory=list)  # [{name, input, is_error}]
    usage: dict = field(default_factory=dict)  # summed over every API call in the loop
    model: str = ""  # the model that actually served the last response
    iterations: int = 0  # number of Claude API calls
    latency_seconds: float = 0.0
    transcript: list = field(default_factory=list)  # full message list, JSON-serialisable


def get_client():
    """Build the Claude client selected by settings.ASSISTANT_CLIENT."""
    if settings.ASSISTANT_CLIENT == "fake":
        from .fakes import RuleBasedFakeClient

        return RuleBasedFakeClient()
    if settings.ASSISTANT_CLIENT != "real":
        raise AssistantUnavailable(f"Unknown ASSISTANT_CLIENT '{settings.ASSISTANT_CLIENT}'.")
    if not settings.ANTHROPIC_API_KEY:
        raise AssistantUnavailable("ANTHROPIC_API_KEY is not set.")
    return anthropic.Anthropic(
        api_key=settings.ANTHROPIC_API_KEY,
        timeout=settings.ASSISTANT_TIMEOUT_SECONDS,
        max_retries=2,  # SDK retries 408/409/429/5xx/connection errors with backoff
    )


def run_agent(user, messages, client=None, today=None, max_iterations=None):
    """
    Answer the latest user message in `messages` ([{role, content}], already validated).

    `client` and `today` are injectable so tests and evals are deterministic.
    """
    client = client or get_client()
    today = today or date.today()
    max_iterations = max_iterations or settings.ASSISTANT_MAX_ITERATIONS

    conversation = [{"role": m["role"], "content": m["content"]} for m in messages]
    result = AgentResult(reply="", stop_reason="", usage=_empty_usage())
    started = time.monotonic()

    for _ in range(max_iterations):
        response = _call_claude(client, conversation, today)
        result.iterations += 1
        result.model = response.model
        _add_usage(result.usage, response.usage)

        if response.stop_reason == "tool_use":
            # Send back the assistant turn unchanged (including any thinking blocks),
            # then ALL tool results in a single user message.
            conversation.append({"role": "assistant", "content": response.content})
            tool_results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                content, is_error = execute_tool(user, block.name, block.input, today=today)
                result.tool_calls.append(
                    {"name": block.name, "input": block.input, "is_error": is_error}
                )
                tool_result = {"type": "tool_result", "tool_use_id": block.id, "content": content}
                if is_error:
                    tool_result["is_error"] = True
                tool_results.append(tool_result)
            conversation.append({"role": "user", "content": tool_results})
            continue

        conversation.append({"role": "assistant", "content": response.content})
        result.stop_reason = response.stop_reason
        text = _text_of(response)
        if response.stop_reason == "refusal":
            category = getattr(response.stop_details, "category", None)
            logger.warning("Assistant refusal (category=%s) for user %s", category, user.id)
            result.reply = REFUSAL_REPLY
        elif response.stop_reason == "max_tokens":
            result.reply = _fit_reply(text or EMPTY_REPLY, truncated=True)
        else:
            result.reply = _fit_reply(text or EMPTY_REPLY)
        break
    else:
        # The model kept calling tools; stop rather than loop (and spend) forever.
        logger.warning("Assistant hit max_iterations=%s for user %s", max_iterations, user.id)
        result.stop_reason = "max_iterations"
        result.reply = MAX_ITERATIONS_REPLY

    result.latency_seconds = round(time.monotonic() - started, 3)
    result.transcript = to_jsonable(conversation)
    logger.info(
        "Assistant answered user %s: model=%s stop=%s calls=%s tools=%s tokens in/out=%s/%s",
        user.id,
        result.model,
        result.stop_reason,
        result.iterations,
        [c["name"] for c in result.tool_calls],
        result.usage["input_tokens"],
        result.usage["output_tokens"],
    )
    return result


def _fit_reply(text, truncated=False):
    """
    Cap the reply at ASSISTANT_MAX_REPLY_CHARS, suffix included, marking it as cut short when
    the model hit max_tokens or the reply had to be shortened. The client sends replies back
    in the history, and the API rejects assistant messages over that limit.
    """
    limit = settings.ASSISTANT_MAX_REPLY_CHARS
    suffix = TRUNCATED_SUFFIX if truncated else ""
    if len(text) + len(suffix) > limit:
        text = text[: limit - len(TRUNCATED_SUFFIX)].rstrip()
        suffix = TRUNCATED_SUFFIX
    return text + suffix


def _call_claude(client, conversation, today):
    try:
        return client.messages.create(
            model=settings.ASSISTANT_MODEL,
            max_tokens=settings.ASSISTANT_MAX_TOKENS,
            system=build_system_prompt(today),
            tools=TOOL_DEFINITIONS,
            messages=conversation,
            output_config={"effort": settings.ASSISTANT_EFFORT},
        )
    # Most specific first: config problems vs. transient upstream problems vs. our own bugs.
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as exc:
        logger.error("Claude API rejected the credentials: %s", exc)
        raise AssistantUnavailable(str(exc)) from exc
    except anthropic.RateLimitError as exc:
        logger.warning("Claude API rate limit: %s", exc)
        raise AssistantUpstreamError(str(exc)) from exc
    except anthropic.APIStatusError as exc:
        # 400/404 here usually means a bug in our request (e.g. bad model id) - log loudly.
        level = logging.WARNING if exc.status_code >= 500 else logging.ERROR
        logger.log(level, "Claude API error %s: %s", exc.status_code, exc)
        raise AssistantUpstreamError(str(exc)) from exc
    except anthropic.APIConnectionError as exc:  # includes timeouts
        logger.warning("Claude API connection error: %s", exc)
        raise AssistantUpstreamError(str(exc)) from exc


def _text_of(response):
    return "\n\n".join(b.text for b in response.content if b.type == "text").strip()


def _empty_usage():
    return {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0}


def _add_usage(total, usage):
    for key in total:
        total[key] += getattr(usage, key, None) or 0


def to_jsonable(value):
    """Convert SDK content blocks (pydantic models) inside the conversation to plain dicts."""
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json", exclude_none=True)
    if isinstance(value, list):
        return [to_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: to_jsonable(v) for k, v in value.items()}
    return value
