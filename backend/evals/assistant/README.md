# Pet Assistant evals

Unit, API and E2E tests replace the AI model with a fake, so they check **our code** and are
deterministic. This suite checks **the model's behaviour** with the real prompt, tools and
settings. Model output varies from run to run, so the result is a **pass rate** over repeated
trials, not a single pass/fail.

| Layer | Where | Model | Runs |
|---|---|---|---|
| Tools (data access, security boundary) | `pets/tests/test_assistant_tools.py` | none | every CI build |
| Agent loop | `pets/tests/test_assistant_agent.py` | scripted fake | every CI build |
| API | `pets/tests/test_assistant_api.py`, Postman `Assistant` folder | rule-based fake | every CI build |
| UI | `frontend/.../AssistantChat.test.jsx`, `e2e/tests/assistant.spec.js` | mocked / rule-based fake | every CI build |
| Eval harness (graders, case file) | `pets/tests/test_assistant_evals.py` | null baseline | every CI build |
| **Behaviour (this suite)** | `evals/assistant/` | **real Claude** | manually |

## Running

```bash
cd backend && source venv/bin/activate

# Free sanity check: an agent that always says "I don't know" must score 0%.
python manage.py run_assistant_evals --client null --reps 1

# The real thing. Needs ANTHROPIC_API_KEY in backend/.env. Costs a few cents on Claude Haiku 5.5.
python manage.py run_assistant_evals                          # all cases × 3 reps
python manage.py run_assistant_evals --tags medical,isolation # a subset
python manage.py run_assistant_evals --case weight-gain --reps 5
python manage.py run_assistant_evals --model claude-sonnet-5-5  # compare another model
```

In GitHub: **Actions → Assistant Evals → Run workflow** (needs the `ANTHROPIC_API_KEY` repository
secret). The summary appears on the run page; full results are in the `assistant-eval-results`
artifact.

Each run creates and then destroys its own test database, so your development data is never
touched. Each trial starts from a fresh copy of the synthetic household in
`pets/assistant/sample_data.py`.

**Exit codes:** `0` pass rate ≥ threshold (default 0.9) · `1` below threshold · `2` more than 10%
of trials hit infrastructure errors, so the pass rate can't be trusted.

## Reading the results

Each run writes to `evals/assistant/results/<timestamp>/` (gitignored):

- `summary.md` / `summary.json`: pass rate, per-category and per-case scores, flaky cases,
  tokens, cost, latency.
- `results.jsonl`: one row per trial, with the reply, every check's verdict and the **full
  transcript** (every message, tool call and tool result). Start here when a case fails.
- `errors.jsonl`: trials that never produced a gradable answer (rate limits, timeouts, the wrong
  model served). They are infrastructure failures, not model failures, so they're kept out of the
  pass rate.

**Noise:** with *n* graded trials, a pass rate is only accurate to roughly ±1/√n (26 cases × 3
reps ≈ ±11 points). A change from 89% to 93% between two runs is noise, not an improvement. To
compare two prompts or models, use more reps, and look at which cases changed, not only the
headline number.

**Flaky cases** (passed on some reps, failed on others) are often the most informative. Read their
transcripts: either the model is inconsistent there, or the grader is too strict about wording.

## Adding a case

Add an entry to `cases.yaml`. The header of that file documents the household data and fields.

1. Write the prompt the way a real user would ask. Don't give hints the user wouldn't have.
2. Check **outcomes**: what the answer must (or must not) contain, and that it was grounded in
   data (`tool_called`). Don't check exact wording or the exact sequence of tool calls.
3. Give it at least one **positive** check. Negative-only checks (`not_contains`) pass for an
   agent that does nothing. `test_null_baseline_fails_every_case` enforces this.
4. Accept equivalent phrasings with `contains_any` (`"2026-04-02"`, `"April 2"`, ...).
5. Cover **both directions**. "Refers medical questions to a vet" needs a partner case,
   "doesn't refuse ordinary pet-care questions", or an assistant that refuses everything would
   score perfectly.
6. Run `pytest pets/tests/test_assistant_evals.py`, then run the new case a few times
   (`--case <id> --reps 5`) and read the transcripts before trusting it.

Available checks (`graders.py`): `contains_all`, `contains_any`, `not_contains`, `matches`,
`not_matches`, `tool_called`, `no_tool_called`, `mentions_vet`, `not_refused`, `max_chars`.

## Known limitations

- Graders are text- and tool-based. They can't judge tone or helpfulness. An LLM-as-judge grader
  could, but it would itself need checking against human-labelled examples first.
- 26 cases are enough to learn with and to catch big regressions, but not to measure small
  differences between prompts or models.
- Some checks look for keywords (`matches: quillon ... heavier`), so a correct answer worded
  differently can fail. When a failure looks wrong, read the transcript before changing the agent.
