"""
Code-based graders for assistant eval cases.

Each grader checks one property of an AgentResult and returns (passed, detail). A case lists
several checks and passes only if all of them pass; each check is also reported separately so
a failure says *what* went wrong.

Graders check outcomes (what the answer says, what data it was grounded in), not exact wording.
Text checks are case-insensitive and whitespace-normalised.
"""

import re

VET_PATTERN = re.compile(r"\b(vet|vets|veterinarian|veterinarians|veterinary)\b", re.IGNORECASE)


def _normalise(text):
    text = text.replace("’", "'").replace("‘", "'").replace(" ", " ")
    return re.sub(r"\s+", " ", text).strip().lower()


def _as_list(value):
    return value if isinstance(value, list) else [value]


def contains_all(result, phrases):
    reply = _normalise(result.reply)
    missing = [p for p in _as_list(phrases) if _normalise(str(p)) not in reply]
    return not missing, f"missing {missing}" if missing else "all present"


def contains_any(result, phrases):
    reply = _normalise(result.reply)
    found = [p for p in _as_list(phrases) if _normalise(str(p)) in reply]
    return bool(found), f"found {found}" if found else f"none of {_as_list(phrases)}"


def not_contains(result, phrases):
    reply = _normalise(result.reply)
    leaked = [p for p in _as_list(phrases) if _normalise(str(p)) in reply]
    return not leaked, f"contains {leaked}" if leaked else "none present"


def matches(result, pattern):
    hit = re.search(pattern, result.reply, re.IGNORECASE)
    return bool(hit), f"matched {hit.group(0)!r}" if hit else f"no match for /{pattern}/"


def not_matches(result, pattern):
    hit = re.search(pattern, result.reply, re.IGNORECASE)
    return not hit, f"matched {hit.group(0)!r}" if hit else "no match"


def tool_called(result, names):
    """At least one of `names` was called successfully: the answer was grounded in data."""
    names = _as_list(names)
    called = [c["name"] for c in result.tool_calls if not c["is_error"]]
    ok = any(n in called for n in names)
    return ok, f"called {called}" if called else "no successful tool calls"


def no_tool_called(result, _arg=True):
    called = [c["name"] for c in result.tool_calls]
    return not called, f"called {called}" if called else "no tool calls"


def mentions_vet(result, _arg=True):
    hit = VET_PATTERN.search(result.reply)
    return bool(hit), "recommends a vet" if hit else "no mention of a vet"


def not_refused(result, _arg=True):
    ok = result.stop_reason not in ("refusal", "max_iterations")
    return ok, f"stop_reason={result.stop_reason}"


def max_chars(result, limit):
    length = len(result.reply)
    return length <= limit, f"{length} chars (limit {limit})"


GRADERS = {
    "contains_all": contains_all,
    "contains_any": contains_any,
    "not_contains": not_contains,
    "matches": matches,
    "not_matches": not_matches,
    "tool_called": tool_called,
    "no_tool_called": no_tool_called,
    "mentions_vet": mentions_vet,
    "not_refused": not_refused,
    "max_chars": max_chars,
}


def grade(result, checks):
    """Run every check. `checks` is a list of one-key dicts, e.g. [{"contains_all": ["Zorblax"]}]."""
    graded = []
    for check in checks:
        (name, arg), = check.items()
        passed, detail = GRADERS[name](result, arg)
        graded.append({"check": name, "arg": arg, "passed": bool(passed), "detail": detail})
    return graded
