# AGENTS.md

Pet Tracker is a full-stack Django + React app for managing pet health records (pets, weight, vaccinations, vet visits). This is a QA portfolio project — testing quality is paramount.

This is the source of truth for project conventions, for any coding agent.

## Rules

- Every new feature MUST include tests at model, API, and E2E layers
- Run `pytest` in `backend/` before committing any backend changes
- Run `npm run test` in `frontend/` before committing any frontend changes
- Never commit with failing or commented-out tests
- Never use `pytest.mark.skip` without a linked issue explaining why
- Never modify migration files directly — always use `makemigrations`
- When changing models, also update serializers and add tests in both `test_models.py` and `test_api.py`
- CI/CD pipeline must pass before merging to main
- Use conventional commit style: `feat:`, `fix:`, `test:`, `ci:`, `docs:`, `refactor:`

## Agent Skills

This repo carries a small collection of custom skills under `.claude/skills/` that encode
project-specific workflows for any coding agent working here:

- [`playwright-e2e`](.claude/skills/playwright-e2e/SKILL.md) — Page Object Model, selector,
  fixture, and Allure conventions for writing or editing E2E tests. Triggers on any task touching
  `e2e/`.
- [`auto-fix`](.claude/skills/auto-fix/SKILL.md) — the full triage → root cause → fix → PR loop
  for a failing test, with required user sign-off before code changes and before opening a PR.
  Triggers when the ask is to root-cause and fix a red test/suite, not just run one. Pass
  `--unattended` to run it without human input (self-gates replace the sign-offs).

## Commands

```bash
# Database
docker-compose up -d

# Backend (always activate venv first)
cd backend
source venv/bin/activate  # or venv\Scripts\activate on Windows
python manage.py runserver           # http://localhost:8000
python manage.py makemigrations && python manage.py migrate
pytest                               # all backend tests
pytest --cov=pets --cov-report=term  # with coverage

# Frontend
cd frontend
npm run dev       # http://localhost:5173
npm run test      # Vitest unit tests
npm run lint

# E2E (requires backend running)
cd e2e
npx playwright test
npx playwright test --headed   # with browser visible

# API tests (Newman/Postman)
newman run "backend/postman/Pet Tracker API.postman_collection.json" \
  -e "backend/postman/Local Development.postman_environment.json"

# Pet Assistant (AI agent) — run from backend/ with venv active
ASSISTANT_CLIENT=fake python manage.py runserver           # deterministic fake model (E2E, Newman)
python manage.py run_assistant_evals --client null --reps 1 # free grader sanity check (must score 0%)
python manage.py run_assistant_evals                        # real-model evals: needs ANTHROPIC_API_KEY, costs money
```

## Test Conventions

### Backend (pytest)
- Follow AAA pattern (Arrange-Act-Assert) with clear comments
- Name tests `test_<function>_<scenario>` (e.g., `test_pet_create_with_required_fields`)
- Mark all database tests with `@pytest.mark.django_db`
- Test both success and error cases (404, 400, validation errors)
- Verify database state after API calls, not just response status
- Test files: `backend/pets/tests/test_models.py`, `backend/pets/tests/test_api.py`

### Frontend Unit (Vitest)
- Mock API calls using `vi.spyOn(api.moduleAPI, 'method').mockResolvedValue()`
- Test user-visible behavior, not implementation details

### E2E (Playwright)
- Full conventions live in the `playwright-e2e` skill (see Agent Skills above) — read it before
  writing or editing any E2E test.
- Allure reports are for E2E only and deploy to GitHub Pages in CI

### Pet Assistant (AI agent)
- Never call the real Claude API from pytest, Vitest, Playwright or Newman. Use the fakes in
  `backend/pets/assistant/fakes.py`: `ScriptedClient` (unit tests: scripted responses, records
  requests), `RuleBasedFakeClient` (`ASSISTANT_CLIENT=fake`: E2E/Newman), `NullClient` (eval
  sanity baseline).
- Access control lives in the tools (`pets/assistant/tools.py`), never in the prompt. Any new
  tool needs tests proving it can't return another user's data, even when the model passes
  another user's ids.
- Tools are read-only. A tool that writes data needs a confirmation design and its own tests first.
- Real-model behaviour is tested by the eval suite in `backend/evals/assistant/` (pass rate over
  repeated trials, run manually or via the **Assistant Evals** workflow). Change the prompt, tools
  or model → run the evals. New eval cases need a positive check (see its README).

### API Tests (Postman/Newman)
- Collection: `backend/postman/Pet Tracker API.postman_collection.json`
- Environment: `backend/postman/Local Development.postman_environment.json`
- Newman htmlextra generates HTML reports in CI; results also appear in GitHub Step Summary

## Key Architecture Decisions

- Backend: single Django app (`pets/`) with DRF ViewSets + DefaultRouter, all endpoints under `/api/`
- Serializers use nested relationships (pets include weight_records, vaccinations, vet_visits)
- Foreign keys use CASCADE delete — deleting a pet removes all its records
- Related records are filterable by `?pet=<id>`
- Frontend: React 19 + Vite + React Router; all API calls go through `frontend/src/services/api.js`
- Pet Assistant: `POST /api/assistant/` runs a hand-written Claude tool-use loop
  (`backend/pets/assistant/agent.py`) over read-only tools. Chat is stateless: the client sends
  the whole history each time. Model is `claude-haiku-5-5` (setting `ASSISTANT_MODEL`).

## Pitfalls

- E2E tests require the Django dev server to be running first
- Activate venv before any `manage.py` or `pytest` command
- Model changes require serializer updates — forgetting this breaks the API silently
- E2E and Newman runs need the server started with `ASSISTANT_CLIENT=fake`; without it, the
  assistant tests get 503 (no key) or non-deterministic real-model answers
- `backend/requirements.txt` is UTF-16 LE with CRLF line endings — edit it with an
  encoding-aware tool, not `echo >>` or a plain-text edit
