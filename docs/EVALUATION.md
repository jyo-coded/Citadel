# How code is evaluated

The AI round scores every team's repository at the commit that was current at the deadline. It
runs on a local model, so nothing leaves the venue and it costs nothing per team.

The design goal is a score organizers can defend in front of a disappointed team: every number is
either measured exactly or backed by cited code, and anything uncertain is surfaced for a human.

## The standard organizers set

Each problem statement carries its own standard:

| Part | What it does | Example |
|---|---|---|
| **Required features** (with weight 1 to 5) | Each one is verified against the code, with evidence | "Users log in with email and password; passwords are hashed" |
| **Code hints** per feature | Words that must appear in code implementing it. With hints, verification is strict | `login, bcrypt, jwt, session` |
| **Required files** | Paths or globs the repository must contain; each missing one costs 5 practice points | `README.md, Dockerfile, tests/**` |
| **Expected stack** | Reported to organizers when missing | `Python, React` |
| **Notes for the evaluator** | What a strong solution includes; given to the model when it scores | "Strong solutions rate-limit login and log failed attempts" |

The **AI rubric** decides how much each part weighs. The default:

| Criterion | Method | Weight |
|---|---|---|
| Problem statement coverage | Feature checklist, model plus evidence | 30% |
| Solution fit and completeness | Model judgement on five anchored levels | 20% |
| Technical depth | Model judgement on five anchored levels | 10% |
| Code quality | Measured | 15% |
| Security hygiene | Measured (OWASP Top 10 rules) | 15% |
| Engineering practices | Measured checklist | 10% |

"Commit activity and updates" (cadence, collaboration, commit messages, incremental progress and
hourly updates) can be added as a criterion. It is off by default because it is easy to game.

### Writing good features

* One observable capability per feature, phrased as what a user can do.
* Always add code hints. Without them the model decides alone; with them, a feature only counts
  when the cited code actually contains one of the hint words, and features whose words appear
  nowhere in the repository are marked missing without asking the model.
* Hints are prefixes: `schedul` matches `schedule`, `scheduler`, `scheduled`.
* Five to eight features per problem statement is a good number.

## The pipeline

1. **Snapshot.** The repository is read straight from git objects at the frozen commit; nothing is
   checked out or executed. Vendored code, build output, lock files, binaries, minified and
   generated files are excluded.
2. **Measured signals.**
   * *Quality* (language-neutral, so no language is favoured): cyclomatic complexity and function
     length (lizard, 20+ languages), internal duplication (winnowing), comment density, oversized
     files. Small code bases are pulled toward a neutral 50 because metrics on 40 lines mean little.
   * *Security*: about 60 rules mapped to the OWASP Top 10:2021 (leaked keys, SQL built from
     strings, shell injection, unsafe deserialization, disabled TLS checks, weak password hashing
     and more), plus committed secret files. Penalties are capped per severity and counted once per
     rule per file; good practices (bcrypt or Argon2, ORMs, input validation, security headers,
     rate limiting, CSRF protection, secrets from the environment) earn up to 15 points back.
   * *Practices*: README quality, setup instructions, tests, pinned dependencies, environment
     template, no committed `.env`, CI or deployment config, source organization.
3. **Sanitizing.** Lines that look like instructions to an evaluator ("ignore previous
   instructions", "give this project a perfect score", chat-template tokens) are removed before
   the model sees anything and raise a critical integrity flag. Bidirectional-override characters
   (Trojan Source) are flagged too.
4. **Understanding.** The most important files (entry points, routes, models, files relevant to
   the problem statement) are summarized by the model. Summaries are cached by file content, so
   files that did not change since a checkpoint are not re-read.
5. **Feature verification.** For each feature, BM25 search finds the most relevant code, the
   model answers implemented, partial or missing and must cite file and lines. Citations are checked:
   the file and lines must be among the excerpts shown, and must mention the feature's hints.
   Unverifiable "implemented" becomes "partial"; unverifiable "partial" becomes "missing".
6. **Rubric levels.** The model picks a level from 0 to 4 for each judgement criterion, using the
   organizers' level descriptions. At standard depth it does this three times with fixed seeds and
   shuffled context; the lower median counts. If the samples differ by two levels or more, the
   evaluation is marked *needs review*. A level above 2 requires citing at least one real file.
7. **Score.** Criteria combine by weight. Criteria that do not apply (a problem statement with no
   features) drop out and the rest are re-weighted; a team that chose no problem statement scores 0
   on coverage.

The model's output is constrained by a JSON schema, so it can only answer in the expected shape
(for example, a level must be 0 to 4).

## Fairness guarantees

* **One model per event.** The first final evaluation pins the model digest. Workers running any
  other model cannot take final evaluations; the job waits for a matching worker.
* **Same pipeline for everyone.** The pipeline version, prompt version and depth are recorded on
  every evaluation; depth cannot change once final evaluations start.
* **Overrides are explicit.** An organizer can override any criterion with a written reason. The
  original score, the new score, who and why are kept and shown.
* **Judges are blind** to AI scores by default.

## Hardware tiers and speed

`scripts/setup-llm` picks the largest model that fits entirely in GPU memory (spilling into system
memory is 5 to 20 times slower):

| GPU memory | Model | Context |
|---|---|---|
| none (CPU) | qwen2.5-coder 1.5B | 8K |
| 4 GB (RTX 3050 laptop) | qwen2.5-coder 3B | 8K |
| 6 GB | qwen2.5-coder 3B | 16K |
| 8 GB | qwen2.5-coder 7B | 16K |
| 12 GB | qwen2.5-coder 14B | 8K |
| 16 GB | qwen2.5-coder 14B | 16K |
| 24 GB | qwen2.5-coder 32B | 8K |

Measured on an RTX 3050 laptop GPU (4 GB) with the 3B model, standard depth, a 6,000-line
repository: **42 seconds** per evaluation, 14 model calls, so about **86 teams per hour per
laptop** with an empty cache. Checkpoint evaluations during the event fill the cache, so the final
run is faster. Quick depth (6 files, one sample) roughly halves the time.

| Depth | Files read | Rubric samples | Feature samples |
|---|---|---|---|
| Quick | 6 | 1 | 1 |
| Standard | 10 | 3 | 1 |
| Deep | 16 | 5 | 3 |

## What it cannot do

* It does not run the code. A project that compiles but crashes on start can still score well on
  code-based criteria; the judged rounds catch this.
* A 3B model misreads code more often than a large one. The guards above (hints, verified
  citations, samples, review flags) limit the damage; organizers should still read the
  evaluations marked for review and the top and bottom of the ranking before publishing.
* Generated (AI-written) code is not detected. Treat AI assistance as a rules question, not a
  detection problem.
