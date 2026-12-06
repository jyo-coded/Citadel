# Citadel

A hackathon command center for organizers, judges and participants, with an offline AI evaluator
that grades every repository against a standard the organizers define. Built for OWASP ×
CyberShield'26; designed for any hackathon of 20 to 1000+ teams.

| Who | What they get |
|---|---|
| Organizers | Live floor board of every desk, help-desk queue, targeted messages with acknowledgements, problem statements and rubrics, judged rounds with automatic judge assignment, AI evaluation with evidence and audited overrides, integrity flags, standings and one-click publication |
| Judges | Their schedule, the team's context, and a rubric-anchored scoring form |
| Participants | Teams with join codes, problem statement choice, repo linking, hourly progress timeline, a quota-limited call-for-help button, messages, leaderboard and feedback |

Documentation:

* [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how it is built and why
* [docs/OPERATIONS.md](docs/OPERATIONS.md): event-day runbook (before, during, after)
* [docs/EVALUATION.md](docs/EVALUATION.md): how code is scored, writing a good standard, hardware tiers
* [docs/SECURITY.md](docs/SECURITY.md): threat model, anti-cheating measures, hardening checklist

## Quick start (production, one machine)

Requirements: Docker with Compose, and [Ollama](https://ollama.com/download) on the machine with
the GPU.

```bash
cp .env.example .env                        # set POSTGRES_PASSWORD, admin email/password, public URL
./scripts/setup-llm.sh                      # Windows: .\scripts\setup-llm.ps1  (picks the model for your GPU)
docker compose up -d --build
```

Open `CITADEL_PUBLIC_URL`, sign in with the bootstrap admin, create the event, and follow
[docs/OPERATIONS.md](docs/OPERATIONS.md).

Adding a second evaluator laptop: install Ollama with the **same model tier**, then run only a
worker that points at the main database (`CITADEL_WORKER_CAPABILITIES=llm`,
`CITADEL_DATABASE_URL=postgresql+asyncpg://…@<main-host>:5432/citadel`). It joins the pool
automatically and shows up under Workers and jobs.

## Development

```bash
# backend (Python 3.12+), PostgreSQL 16 running locally
cd backend
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
cp ../.env.example .env                    # set CITADEL_DATABASE_URL to your local database
alembic upgrade head
uvicorn app.main:app --port 8017            # API
python -m app.worker.main                   # worker: jobs, scheduler, evaluation
pytest                                      # needs a citadel_test database (see tests/conftest.py)

# frontend (Node 22)
cd frontend
npm install
npm run dev                                 # http://localhost:5173, proxies /api to :8017
```

On Windows create the environment with `python -m venv .venv` and
`.venv\Scripts\pip install -e ".[dev]"`; then `scripts\dev-api.cmd` and `scripts\dev-worker.cmd`
start the API and the worker. Run PostgreSQL in WSL or Docker. For load testing, run the API on
Linux (WSL or Docker): the Windows event loop is much slower with hundreds of open connections.

Demo data: with `CITADEL_ALLOW_LOCAL_REPOS=true` (development only) and the API on port 8017,
`python scripts/seed_demo.py --repos /tmp/demo-repos` builds a live event with 10 teams, real git
repositories of varying quality (a leaked secret, a prompt-injection attempt, copied code, pre-built
code), judges, help requests and messages, all through the public API.

## Stack

| Layer | Choice |
|---|---|
| API | FastAPI, SQLAlchemy 2 (async), asyncpg, Pydantic 2 |
| Data, queue, realtime | PostgreSQL 16: tables, `SKIP LOCKED` job queue, `LISTEN/NOTIFY` fan-out, Server-Sent Events |
| Worker | asyncio job runner with leases, retries, dead letters and an advisory-locked scheduler |
| Evaluation | git (bare mirrors, partial clone), lizard, winnowing, regex security rules, BM25, Ollama with JSON-schema-constrained output |
| Assignment | OR-Tools CP-SAT with a greedy fallback, bipartite edge colouring for schedules |
| Frontend | React 19, TypeScript, Vite, TanStack Query, React Router; IBM Plex, self-hosted |
| Edge | nginx: static files, reverse proxy, SSE, rate limits, security headers |

## Tests

`backend/tests` holds 51 tests that run against a real PostgreSQL database built by the real
migrations. They cover the full event lifecycle through the HTTP API and the real worker code:
registration races, help-desk quota races, the deadline freeze, evaluation, judging, normalization,
publication, CSRF, lockout, role and event isolation, webhook signatures, the job queue's
guarantees, and regressions found while running the system against realistic data.
