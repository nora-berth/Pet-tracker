# Pet Tracker - My app + QA Project

[![codecov](https://codecov.io/gh/nora-berth/pet-tracker/graph/badge.svg)](https://codecov.io/gh/nora-berth/pet-tracker)
[![Build & Test](https://github.com/nora-berth/pet-tracker/actions/workflows/build-and-test.yml/badge.svg)](https://github.com/nora-berth/Pet-tracker/actions/workflows/build-and-test.yml)


A pet health management application, including multi-layer test automation, CI/CD pipeline, and test reporting.
It also has a small AI agent, the **Pet Assistant**, which answers questions about your pets' records using Claude. It's
tested at every layer with fakes, plus an eval suite for the real model's behaviour
([how it's tested](backend/evals/assistant/README.md)).
Still a work in progress. Check out the [SETUP.md](SETUP.md) guide for detailed installation and configuration instructions.


## CI/CD Pipeline

On every push and PR to `main`, four test layers run in parallel:

- **Backend** (pytest) | **Frontend** (Vitest) | **E2E** (Playwright) | **API** (Newman)

The **Build & Test** gate job requires all four to pass before the pipeline is green. Code coverage is enforced at a minimum of 90% via Codecov. E2E tests run on Chromium only for PRs, and cross-browser (Chromium, Firefox, WebKit) on pushes to `main`. After a successful `main` build, a separate workflow generates and deploys E2E Allure and API Newman reports to GitHub Pages with trend history.

[Pipeline](https://github.com/nora-berth/Pet-tracker/actions) | [E2E Allure Report](https://nora-berth.github.io/Pet-tracker/allure/) | [API Newman Report](https://nora-berth.github.io/Pet-tracker/newman/)


## Tech Stack

### Application
- **Backend**: Django + Django REST Framework
- **Frontend**: React + Vite + React Router
- **Database**: PostgreSQL (Docker)
- **Authentication**: DRF Token Authentication
- **API**: RESTful
- **AI agent**: Claude API (Anthropic Python SDK), Claude Haiku 5.5, hand-written tool-use loop

### Testing & QA
- **Backend Testing**: Pytest
- **Frontend Testing**: Vitest + React Testing Library
- **E2E Testing**: Playwright (Chromium, Firefox, WebKit)
- **API Testing**: Postman + Newman (CI)
- **AI Evals**: pass-rate evals of the assistant against the real model (manual GitHub Actions workflow)
- **Test Reporting**: Allure (for E2E) and Newman htmlextra (for API), both deployed to GitHub Pages
- **CI/CD**: GitHub Actions


## Agent Skills

Alongside the test suites themselves, this repo includes a small collection of custom agent
skills under `.claude/skills/` that encode this project's own QA conventions for any coding
agent working in it:

- **`playwright-e2e`** — Page Object Model, accessibility-first selectors, fixture-based test
  data, and Allure reporting conventions for E2E tests.
- **`auto-fix`** — an end-to-end triage workflow for a failing test: reproduce it, root-cause it,
  get explicit sign-off, implement the fix on a new branch, re-run the full suite, get a second
  sign-off, then open the PR.



## Project Structure

```
pet-tracker/
├── .claude/skills/
│   ├── playwright-e2e/
│   └── auto-fix/
├── .github/workflows/
│   ├── frontend-unit-tests.yml
│   ├── backend-unit-integration-tests.yml
│   ├── e2e-tests.yml
│   ├── api-integration-tests.yml
│   ├── build-and-test.yml
│   ├── assistant-evals.yml
│   └── deploy-reports.yml
├── backend/
│   ├── config/
│   ├── pets/
│   │   ├── models.py
│   │   ├── views.py
│   │   ├── serializers.py
│   │   ├── assistant/          # AI agent: tools, agent loop, prompt, fakes
│   │   ├── management/commands/run_assistant_evals.py
│   │   └── tests/
│   │       ├── test_models.py
│   │       ├── test_api.py
│   │       ├── test_auth_api.py
│   │       └── test_assistant_*.py
│   ├── evals/assistant/        # eval cases, graders, runner

│   ├── postman/
│   │   ├── Pet Tracker API.postman_collection.json
│   │   ├── Local Development.postman_environment.json
│   │   └── README.md
│   ├── pytest.ini
│   ├── requirements.txt
│   └── manage.py
├── e2e/
│   ├── package.json
│   ├── playwright.config.js
│   ├── tests/
│   │   ├── pet-management.spec.js
│   │   ├── auth.spec.js
│   │   └── assistant.spec.js
│   ├── pages/
│   │   ├── assistant.page.js
│   │   ├── login.page.js
│   │   ├── signup.page.js
│   │   ├── home.page.js
│   │   ├── pet-detail.page.js
│   │   └── nav.component.js
│   ├── fixtures/
│   │   ├── pet-fixtures.js
│   │   └── auth-fixtures.js
│   └── helpers/
│       └── api-helpers.js
├── frontend/
│   ├── src/
│   │   ├── App.test.jsx
│   │   ├── components/
│   │   │   ├── assistant/
│   │   │   │   ├── AssistantChat.jsx
│   │   │   │   └── AssistantChat.test.jsx
│   │   │   ├── auth/
│   │   │   │   ├── Login.jsx
│   │   │   │   ├── Login.test.jsx
│   │   │   │   ├── Signup.jsx
│   │   │   │   ├── Signup.test.jsx
│   │   │   │   └── ProtectedRoute.jsx
│   │   │   └── layout/
│   │   │       └── Navbar.jsx
│   │   ├── contexts/
│   │   │   └── AuthContext.jsx
│   │   ├── pages/
│   │   ├── services/
│   │   │   └── api.js
│   │   └── test/
│   │       └── setup.js
│   ├── vite.config.js
│   └── package.json
├── docker-compose.yml
├── CLAUDE.md
├── README.md
└── SETUP.md
```


## Contact

**Nora Bertholome** - QA Engineer

[![LinkedIn](https://img.shields.io/badge/LinkedIn-0077B5?logo=linkedin&logoColor=white)](https://www.linkedin.com/in/nora-bertholome-868755100)
[![GitHub](https://img.shields.io/badge/GitHub-181717?logo=github&logoColor=white)](https://github.com/nora-berth)


**Built with ❤️ for my pets and as my personal QA project**
