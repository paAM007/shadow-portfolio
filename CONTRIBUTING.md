# Contributing

Everyone taking part is expected to follow the [code of conduct](CODE_OF_CONDUCT.md). To report a security problem, see [SECURITY.md](SECURITY.md) and do not open a public issue.

Thank you for helping. Shadow Portfolio is used to judge real people's careers, so correctness comes first. Every change to the engine needs a test that would have failed without it.

## Layout

```
backend/    Python: domain engine (pure, no I/O), database, services, API, CLI, data adapters
  src/shadowpf/domain/      ledger, costs, rules, flows, NAV, analytics: no database, no network
  src/shadowpf/rulepacks/   SEBI and house limits as YAML
  migrations/               Alembic; row-level security and append-only triggers live here
frontend/   React + TypeScript web app
deploy/     Docker Compose, Postgres init, Keycloak realm
docs/       Operator and methodology documentation
```

## Backend

You need Python 3.12+, [uv](https://docs.astral.sh/uv/) and PostgreSQL 16+.

```sh
cd backend
uv sync
uv run pytest                      # domain tests; database tests are skipped without the variables below
```

The database tests need two roles and an empty database:

```sh
psql -U postgres -c "CREATE ROLE shadowpf_owner LOGIN PASSWORD 'owner'" \
                 -c "CREATE ROLE shadowpf_app LOGIN PASSWORD 'app' NOBYPASSRLS" \
                 -c "CREATE DATABASE shadowpf_test OWNER shadowpf_owner"
psql -U postgres -d shadowpf_test -c "ALTER SCHEMA public OWNER TO shadowpf_owner"
export SHADOWPF_TEST_OWNER_URL=postgresql+psycopg://shadowpf_owner:owner@localhost:5432/shadowpf_test
export SHADOWPF_TEST_APP_URL=postgresql+psycopg://shadowpf_app:app@localhost:5432/shadowpf_test
uv run pytest
```

Before opening a pull request:

```sh
uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy src
```

To run the API with the demo data, use a database `shadowpf` created the same way:

```sh
# Local development only: without SHADOWPF_VAULT_ADDR the app reads secrets from the environment.
export SHADOWPF_AUTH_MODE=dev SHADOWPF_DEV_SECRET=$(openssl rand -hex 32)
uv run shadowpf migrate && uv run shadowpf seed-demo && uv run shadowpf serve --port 8000
```

## Frontend

```sh
cd frontend
npm ci
npm run dev        # http://localhost:5173, proxies /api to :8000
npm test && npm run build
```

Design rules (from the approved design):

- Blue is the participant, orange is the real fund, and grey dashed is the benchmark.
- Numbers use tabular figures, rupees use Indian grouping (₹1,23,456), and large amounts are shown in crore.
- Every chart has a text alternative.
- Every control works from the keyboard.

## Rules and regulation

A change to a rule pack must cite its source (regulation, circular, date) in the rule's `citation`. Do not change what a shipped limit means silently. Add a new pack version and say what changed.

## Commits and pull requests

- Keep each pull request to one change, with a clear description of what changed and why.
- CI must pass: lint, types, tests against PostgreSQL, the web build, and CodeQL.
- By contributing, you agree that your contribution is licensed under Apache 2.0.
