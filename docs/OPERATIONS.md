# Operations runbook

What to do before, during and after the event. Times assume a 24-hour hackathon with about 200
teams; scale them to your event.

## One week before

1. **Machines.** One "main" machine runs Docker (database, API, worker, web). Any laptop with an
   NVIDIA GPU can be an evaluator; the main machine can be one too. A wired connection for the main
   machine is worth more than anything else on this list.
2. **Install.** Follow the quick start in the README. Run `scripts/setup-llm` on every evaluator
   laptop. **All evaluator laptops must end up on the same model tier** (the script prints the
   digest; compare it). If GPUs differ, pass the smallest one's size to every laptop, for example
   `-VramMB 4096`.
3. **Benchmark.** On each evaluator: `python -m app.cli llm-bench --repo <any real project>`.
   It prints teams per hour. Final evaluations for N teams take about `N / (sum of teams per hour)`
   hours; checkpoint evaluations during the event pre-fill a cache that makes the final run faster.
   If the estimate is too slow, set Evaluation depth to Quick, or add a laptop.
4. **Create the event** (platform admin) and fill **Event settings**: times, team size, help quota,
   progress update interval, visibility switches.
5. **Problem statements.** For each one, write the required features with code hints, required
   files and notes for the evaluator ([EVALUATION.md](EVALUATION.md) explains how). Set a team
   limit per problem statement if needed.
6. **Rubrics and rounds.** Review the default AI standard and the judge rubric; add judged rounds
   (for example a mid-event review at weight 10%). Weights of all rounds should add up to 100%.
7. **Registration list.** Export registrants from Unstop and import the CSV under People and
   invites → Registration list; turn on "Only registered emails can join".
8. **Judges and volunteers.** Create judge and volunteer invite links, send them individually.
   Ask judges to declare conflicts of interest in their portal, or record them yourself under
   Rounds and judging → Conflicts of interest. Assignments always respect them.
9. **Rehearse.** Create a throwaway event, join it from two phones as a team, link a repo, call for
   help, send a message, close submissions and publish. Ten minutes that catch most surprises.

## Registration opens

* Event settings → **Open registration**, then share the participant link (People and invites →
  Invite links).
* Teams form with join codes; leaders pick a problem statement and link their repository.
* Watch Command center → Needs attention for repositories that cannot be read.

## Hacking starts

1. Assign desks: Teams → **Assign desks** (number alphabetically, or type them). Desk numbers appear
   on help requests, the floor board and judge lists.
2. Command center → **Start hacking**. The preflight warns about teams that are not ready; you can
   start anyway. Teams and problem statements lock (if configured), and every repository gets a
   baseline snapshot to detect pre-built code.
3. Keep one screen on the **Command center**: amber desks are waiting for help, teal desks have
   someone on the way, red dots have open integrity flags.
4. Volunteers keep the **Help desk** open with desktop alerts enabled. Claim before walking over
   ("On my way") so two people do not go to the same desk. Unclaimed requests re-alert after the
   escalation time.

## During the event

| Task | Where |
|---|---|
| Call a team to the review desk | Messages → template "Call for review" → select the team → require acknowledgement |
| Who has not acknowledged | Messages → click the message |
| Teams that stopped pushing | Command center floor (time since last push on each desk) or Teams → sort |
| Missing hourly updates | Teams → Updates column |
| Help a locked-out participant | People and invites → key icon → hand them the single-use reset link |
| Mid-event judged round | Rounds and judging → round → Setup (slot length, start time) → Generate assignments → Open round |
| Is evaluation keeping up | Workers and jobs; AI evaluation for checkpoint scores |

## Deadline

* Submissions close **automatically** at the deadline plus the grace period (or press
  **Close submissions now**). Every repository is read at that instant; pushes after it are not
  evaluated. Repositories that could not be read are resolved by the worker, and if that happens
  late, the last commit observed before the deadline is used and the team is flagged.
* Mistake within 15 minutes? **Reopen submissions** with a reason (only before final evaluations
  finish).
* Final AI evaluations start by themselves. Watch progress on AI evaluation and Workers and jobs.

## Judging and results

1. **Integrity**: review open flags, confirm or dismiss each with a note.
2. **AI evaluation**: open evaluations marked "needs review" (models disagreed, or a prompt
   injection was found), override scores you disagree with (a reason is required), mark reviewed.
3. **AI round**: Rounds and judging → AI evaluation → Open → Close and compute → Finalize.
4. **Judged rounds**: generate assignments, open, let judges score, close and compute (leniency
   correction applied), check flagged outliers, finalize.
5. **Standings** → **Publish results**. Teams and the projector board (`/board/<event slug>`) switch
   to the published snapshot. Unpublishing is possible and audited.

## After the event

* Event settings → Archive event.
* Back up: `docker compose exec postgres pg_dump -U citadel citadel | gzip > citadel-$(date +%F).sql.gz`
  and copy the `citadel-data` volume (repository mirrors and archived bundles, which prove what
  each team submitted).

## Troubleshooting

| Symptom | Fix |
|---|---|
| "No evaluator laptop is online" | Start Ollama on the evaluator; the worker detects it within a minute |
| Final evaluations stuck "waiting for a compatible worker" | That laptop runs a different model than the pinned one. Install the pinned model, or reset the pin before any final evaluation finished (AI evaluation page) |
| A repository "cannot be read" | It is private or deleted. Ask the team to make it public or add your GitHub account (with `CITADEL_GITHUB_TOKEN` set) |
| Participants see "Reconnecting" | Realtime stream dropped; it reconnects and replays missed updates by itself |
| A job failed | Workers and jobs → Failed jobs → Retry |
| Slow pages | Add API replicas: `docker compose up -d --scale api=3` |

## Capacity

Measured with `backend/scripts/loadtest.py`. Each simulated participant signs in, keeps a realtime
stream open and refreshes the dashboard, timeline, messages and leaderboard about every 15 seconds;
five organizers poll the command center, teams and help desk. The API ran with 4 workers on Linux
(WSL2, 16 cores) with PostgreSQL 16 and the load generator on the same machine.

| Participants | Requests | Errors | Dashboard p50 / p95 | Sign-in p50 / p95 | Realtime streams |
|---|---|---|---|---|---|
| 400 | 4,763 in 142 s | 0 | 20 / 38 ms | 51 / 112 ms | 400 of 400 |
| 1,000 | 10,904 in 142 s | 0 | 26 / 152 ms | 100 / 305 ms | 1,000 of 1,000 |

Real participants refresh far less often (once a minute plus realtime nudges), so a 200-team event
of about 800 people fits on one machine with room to spare. Run the API on Linux, as the Docker image
does: on native Windows the asyncio event loop is much slower with many open connections.

Repeat the test against the rehearsal event before the real one. `--accounts` is a file with one
participant email per line, all sharing the password given in `--password`:

```
cd backend
python scripts/loadtest.py --base http://<server> --users 800 --ramp 60 --seconds 120 \
  --accounts emails.txt --password <shared password> \
  --admin-email <organizer email> --admin-password <organizer password> --event <event id>
```

## Several machines

To let evaluator laptops reach the main database, publish Postgres on the LAN with a
`docker-compose.override.yml` on the main machine:

```yaml
services:
  postgres:
    ports: ["5432:5432"]
```

Use a long `POSTGRES_PASSWORD` and keep the port closed to anything outside the venue network.
On each evaluator laptop run the worker natively (or the `worker` service alone) with
`CITADEL_DATABASE_URL` pointing at the main machine and `CITADEL_WORKER_CAPABILITIES=llm`.
Evaluator laptops fetch repositories from GitHub themselves, so they need internet access.
