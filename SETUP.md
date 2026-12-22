## Setup

### Prerequisites
- Python 3.11+
- Node 20+
- Docker Desktop
- Git

### 1. Clone Repository
```bash
git clone https://github.com/nora-berth/pet-tracker.git
cd pet-tracker
```

### 2. Start Database
```bash
docker-compose up -d
```

### 3. Backend Setup
```bash
cd backend
cp .env.example .env
python -m venv venv
venv\Scripts\activate  # Windows (or source venv/bin/activate on Mac/Linux)
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver  # Runs on http://localhost:8000
```

The Pet Assistant page works without an API key: `.env.example` sets `ASSISTANT_CLIENT=fake`, a
built-in stand-in that gives fixed answers. To use the real model, add your Anthropic API key to
`backend/.env` and set `ASSISTANT_CLIENT=real`.

### 4. Frontend Setup
```bash
cd frontend
npm install
npm run dev  # Runs on http://localhost:5173
```


## Running Tests

### Backend Tests
```bash
cd backend
venv\Scripts\activate
pytest                              # Run all tests
pytest --cov=pets --cov-report=term # With coverage
pytest pets/tests/test_models.py    # Specific test file
pytest -k "test_pet_create"         # By test name
```

### Frontend Unit Tests
```bash
cd frontend
npm test           # Run tests
```

### E2E Tests
Start the backend with `ASSISTANT_CLIENT=fake` (the `.env.example` default) so the assistant tests
get deterministic answers.
```bash
cd e2e
npx playwright test                 # Run all E2E tests
npx playwright test --headed        # With browser visible
npx playwright test --debug         # Debug mode
npx playwright show-report          # View HTML report
```

### Pet Assistant Evals (real model)
```bash
cd backend
python manage.py run_assistant_evals --client null --reps 1  # free sanity check
python manage.py run_assistant_evals                         # needs ANTHROPIC_API_KEY; a few cents per run
```
See [backend/evals/assistant/README.md](backend/evals/assistant/README.md).

### View E2E Allure Report Locally
```bash
# Run E2E tests to generate results
cd e2e
npx playwright test

# Serve Allure report (requires Allure CLI)
allure serve allure-results-e2e
```
