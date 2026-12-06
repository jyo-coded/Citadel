# Citadel — Architecture

Citadel is a hackathon command center: organizers run the event, participants build and report
progress, judges score presentations, and an offline evaluator grades every repository against a
standard the organizers define. This document is the contract the code follows.

## 1. Design principles

1. **Flags, not verdicts.** Automated integrity checks never disqualify anyone. They raise flags
   with evidence; an organizer decides.
2. **Deterministic first, LLM second.** Facts the machine can measure exactly (inventory, security
   findings, complexity, duplication, practices, activity) are measured exactly. The local LLM only
   judges what needs judgement, must cite files that exist, is sampled several times, and its
   disagreement is surfaced.
3. **Every score is explainable and reproducible.** Each AI score stores the commit SHA, pipeline
   version, model digest, prompt version, per-criterion evidence and raw samples. Overrides are
   audited, never silent.
4. **Fairness is an invariant.** All teams in one event's final AI round are graded by the same
   model digest, prompt version and depth. Workers that cannot honour the pin refuse the job.
5. **Boring infrastructure.** PostgreSQL is the only stateful service: data, job queue
   (`SKIP LOCKED`), realtime fan-out (`LISTEN/NOTIFY`), rate limits and audit log. Fewer moving parts
   on a single laptop means fewer ways to fail on event day.
6. **Server-side authority.** Every permission, quota, deadline and state transition is enforced
   on the server, inside a transaction, with row locks where races are possible.
7. **One clock, and never for ordering.** Time-critical decisions use the database clock, not the
   clock of whichever laptop runs the code. "Run now" jobs carry no timestamp at all, and "what
   happened after what" uses database sequence numbers, because clocks step (NTP corrections, VM
   resyncs, laptops waking from sleep).

## 2. Runtime topology

```
 browsers ──► nginx (static SPA, TLS, rate limits, security headers, LB)
                 │
                 ├──► api ×N  (FastAPI, stateless; SSE for realtime)
                 │        │
                 │        ▼
                 └──► PostgreSQL 16 ◄──── worker ×M (jobs, scheduler, git, evaluation)
                                              │
                                              ▼
                                        Ollama (local LLM, GPU)
```

* **api** — stateless; scale horizontally. Realtime is Server-Sent Events: each API process keeps
  one `LISTEN` connection and fans events out to its connected clients. Clients reconnect with
  `Last-Event-ID` and missed events are replayed from the `stream_events` outbox.
* **worker** — claims jobs with `SELECT … FOR UPDATE SKIP LOCKED`, holds a lease, heartbeats,
  retries with exponential backoff, dead-letters after `max_attempts`. A scheduler loop (guarded by
  a Postgres advisory lock so only one worker runs it per tick) handles repo polling, auto-freeze,
  round open/close, help escalation and cleanup. Workers advertise capabilities (`general`, `repo`,
  `llm`); extra laptops can join the pool as LLM workers.
* **Ollama** — runs natively on the GPU host (Windows/macOS) or as a compose service on Linux with
  the NVIDIA toolkit. Hardware tiers are picked automatically (see `docs/EVALUATION.md`).

## 3. Event lifecycle (state machine)

```
draft ─► registration ─► live ─► submission_closed ─► results_published ─► archived
            ▲   │                    │        ▲                │
            └───┘ (back to draft)    └─► live (≤15 min, with reason; audited)
                                              └──── unpublish ─┘
```

| State | Participants can | Organizers can |
|---|---|---|
| draft | — | configure everything |
| registration | join, form teams, pick PS, link repo, complete profile | everything |
| live | post timeline updates, call for help, read messages; teams/PS locked (configurable) | live ops, judged rounds, checkpoint evaluations |
| submission_closed | help, messages; repos frozen at the snapshot SHA | final AI evaluation, judging, standings |
| results_published | view final standings and (if shared) feedback | unpublish, archive |

Freeze is automatic at `hack_ends_at + freeze_grace_seconds` (or manual). At freeze the worker runs
`git ls-remote` for every team in parallel; the SHA observed at that instant is the submission.
Mirrors keep a `refs/citadel/frozen` ref so the snapshot survives force-pushes and repo deletion.

## 4. Data model (PostgreSQL)

Identity & access: `users`, `auth_sessions` (hashed tokens), `password_resets`, `rate_limits`.
Event: `events`, `event_members` (role per event: organizer | volunteer | judge | participant),
`event_invites` (join links), `allowlist_entries` (optional registrant list from Unstop CSV).
Teams: `teams`, `team_members` (unique per event+user), `problem_statements`, `ps_features`.
Repos: `commits`, `repo_observations`, `submissions` (frozen SHA per team).
Live ops: `timeline_entries`, `help_requests` (partial unique index: one active per team),
`messages`, `message_targets`, `message_receipts`.
Scoring: `rubrics`, `criteria`, `rounds` (partial unique: one AI round per event), `panels`,
`panel_judges`, `judge_assignments`, `judge_scores`, `conflicts`, `round_results`,
`published_results`.
Evaluation: `evaluations`, `evaluation_overrides`, `llm_cache`.
Integrity: `integrity_flags` (deduplicated by fingerprint).
Platform: `jobs`, `workers`, `stream_events` (realtime outbox), `audit_log` (append-only).

## 5. Scoring model

* Every round produces a 0–100 score per team in `round_results`.
* **AI round (exactly one per event):** weighted sum of AI criteria. Criterion methods:
  `features` (PS feature checklist verified against code), `llm` (anchored 0–4 levels, median of
  samples), `quality`, `security`, `practices`, `activity` (deterministic).
* **Judge rounds (any number):** judges score each criterion on the rubric scale; a judge's total is
  the weighted, rescaled sum. Totals are normalized per round: `none`, `zscore` (per-judge
  standardization with shrinkage), or `bias` (default; additive leniency model
  `s = quality_team + bias_judge`, ridge-regularized least squares). Outliers (>2.5 MAD and ≥15 pts
  from the median) are flagged.
* **Elimination:** a round may advance the top N (by round score or cumulative score; ties at the
  cutoff advance together). Later rounds only include advanced teams.
* **Final standings:** teams are ranked by furthest stage reached, then by cumulative weighted score
  over the rounds they completed, then by organizer-ordered tie-breakers (`judge_total`, `ai_total`,
  `earliest_submission`), then shared rank.
* Participants only ever see rounds whose results are published. Publishing the event snapshots the
  standings into `published_results` (versioned).

## 6. Judge assignment (constraint solving)

Modes: `all` (every judge scores every team), `per_team` (k judges per team), `panel` (each team
meets one panel). The solver is OR-Tools CP-SAT (greedy fallback): exact coverage of k judges per
team, no conflicts of interest, balanced load (minimize max−min), expertise matching to the team's
problem track, randomized tie-breaks so the judge–team graph is connected (required for bias
correction). Schedules: panels get sequential slots; individual mode uses bipartite edge colouring
(König: Δ slots, no judge or team double-booked).

## 7. Integrity checks

| Signal | Source of truth | Flag |
|---|---|---|
| Code before the event | baseline snapshot at go-live; GitHub `created_at`; commits authored before start | warning |
| Bulk import | single commit > 60% of final code or > 3000 counted lines | info/warning |
| History rewrite | force-push detected (old head not an ancestor) | info |
| Shared code between teams | winnowing fingerprints (MOSS algorithm), boilerplate filtered | warning |
| Prompt injection | detector over README/comments; stripped before the LLM | critical |
| Trojan Source | bidi/zero-width control characters | warning |
| Outside contributors | commit authors not mapped to members | info |
| Repo unreachable at freeze | ls-remote failure; last observed SHA used | warning |

## 8. Security

Argon2id passwords; random 256-bit session tokens stored hashed; httpOnly + SameSite=Lax cookies;
double-submit CSRF token on every mutating request; per-account lockout plus generous per-IP limits
(campus NAT puts hundreds of users behind one IP); strict GitHub URL validation; git run without a
working tree, without credential prompts, without submodules, with timeouts and size caps; repository
content is never executed by the default pipeline; LLM input is sanitized and treated as data;
GitHub webhooks verified with HMAC-SHA256; append-only audit log for every organizer action; strict
CSP and security headers at nginx.

## 9. Code layout

```
backend/app/
  config.py db.py main.py cli.py
  core/        errors, security (hashing, tokens), time, ids
  models/      SQLAlchemy models by domain
  schemas/     Pydantic request/response models
  services/    business logic (one module per domain)
  evaluation/  snapshot, static analyzers, retrieval, LLM, pipeline, similarity
  realtime/    outbox publish + LISTEN hub + SSE
  api/         routers (auth, public, organizer, participant, judge, stream, webhooks)
  worker/      job queue, handlers, scheduler
frontend/src/  React SPA (organizer, judge, participant portals)
backend/scripts/  demo event seeder, load test
deploy/        TLS reverse-proxy example
scripts/       setup-llm (model tier per GPU), Windows dev launchers
```
