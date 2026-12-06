# Security and integrity

Citadel has two kinds of adversary: people attacking the system (accounts, data, availability) and
participants gaming the competition. Both are addressed below.

## Attacks on the system

| Threat | Defense |
|---|---|
| Password guessing | Argon2id hashing; per-account lockout with exponential backoff (6 failures, then 10, 20, 40 minutes…); generous per-IP limits (campus NAT puts hundreds of people behind one address); identical errors and timing for unknown accounts |
| Session theft | 256-bit random tokens stored only as hashes; `HttpOnly`, `SameSite=Lax` cookies (`Secure` over HTTPS); idle and absolute expiry; password change revokes other sessions |
| Cross-site request forgery | Double-submit token required on every state-changing request, plus `SameSite` cookies |
| Seeing other events or teams | Every event route resolves the caller's role in that event; non-members get "not found", not "forbidden". Judges only see assigned teams; participants only their own team |
| Privilege escalation through invites | Elevated invite links are capped (single-use for organizers); one role per person per event |
| Malicious repositories | Strict GitHub URL validation (no credentials, ports, other hosts, `ext::` or `file://` transports); bare mirrors only, never checked out; no submodules, hooks or credential prompts; partial clone skips large blobs; size and time limits; code is read, never executed |
| Prompt injection against the evaluator | Sanitized input, content-derived delimiters, schema-constrained output, citations checked against real code, critical integrity flag |
| Webhook forgery | HMAC-SHA256 signature verified in constant time |
| Browser-side attacks | Strict Content-Security-Policy (no inline scripts or styles), `X-Frame-Options: DENY`, `nosniff`, Markdown rendered without raw HTML |
| Tampering with history | `audit_log` is append-only at the database level (a trigger rejects updates and deletes); every organizer action, override and automatic transition is recorded |
| Overload | Rate limits at nginx, stateless API replicas, a bounded per-client realtime queue (slow clients resync instead of exhausting memory), database-backed job queue with leases |

## Gaming the competition

Automated checks raise **flags with evidence**; they never change scores or disqualify anyone.
Organizers decide.

| Trick | How it is caught |
|---|---|
| Bringing a finished project | Baseline snapshot when hacking starts: 150+ lines of code already present (or 40+ with commits dated before the start) raises a flag with details |
| Backdating commits | Commits dated more than an hour before the start that appear during the event |
| Rewriting history | Force-pushes detected (the old head is no longer an ancestor) |
| Dumping code in one commit | Commits adding 3000+ lines of the team's own code |
| Pushing after the deadline | Repositories are read at the deadline itself; a late read falls back to the last commit observed before the deadline and flags the difference. Mirrors keep the frozen commit even if the team force-pushes or deletes the repository |
| Copying another team | Winnowing fingerprints (the MOSS algorithm) compared across all teams after the deadline, ignoring boilerplate shared by many teams and organizer starter repositories; variable renaming and reformatting do not hide copying |
| Two teams, one repository | A repository can be linked to one team only |
| Outside help in commits | Commit authors who are not team members (when all members gave their GitHub username) |
| Prompt injection in README or comments | Stripped before evaluation, critical flag |
| Help-button spam | Per-team quota, cooldown, one open request at a time, row-locked so simultaneous clicks cannot exceed the quota |
| Grader gaming | AI scores are hidden from teams until results are published; judges are blind to AI scores |

## Hardening checklist for production

- [ ] Long random `POSTGRES_PASSWORD`; database port not exposed beyond the venue network
- [ ] Change the bootstrap admin password after first sign-in
- [ ] `CITADEL_ENV=production` (disables the interactive API docs)
- [ ] HTTPS in front of nginx when reachable from the internet, then `CITADEL_COOKIE_SECURE=true`
- [ ] `CITADEL_ALLOW_LOCAL_REPOS` unset (development only)
- [ ] GitHub token, if used, is fine-grained and read-only
- [ ] Nightly `pg_dump` and a copy of the `citadel-data` volume during the event
