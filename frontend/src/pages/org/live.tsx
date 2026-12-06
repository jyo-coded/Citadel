import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Bell, Check, CheckCircle2, ExternalLink, GitCommitHorizontal, LifeBuoy, Megaphone, RefreshCw, Search, Send } from "lucide-react";
import { useAction, useApi } from "@/api";
import { Page, apiBase, useEventCtx } from "@/components/Shell";
import {
  Badge,
  Button,
  Card,
  CardHead,
  ConfirmButton,
  Desk,
  Dialog,
  Drawer,
  Empty,
  ErrorState,
  Field,
  ICON,
  Input,
  Loading,
  Markdown,
  Notice,
  PageHead,
  Segmented,
  Select,
  Sha,
  Stat,
  Switch,
  Tabs,
  Textarea,
} from "@/components/ui";
import { CATEGORY_LABEL, STATUS_LABEL, ago, plural, score, syncClock, useNow, waited, when } from "@/lib/format";
import type { CommitInfo, EventInfo, Flag, HelpRequest, TimelineEntry } from "@/types";

export interface TeamRow {
  id: string;
  name: string;
  desk: string | null;
  status: string;
  problem_statement_id: string | null;
  problem_code: string | null;
  repo_url: string | null;
  repo_branch: string | null;
  repo_head_sha: string | null;
  repo_last_polled_at: string | null;
  repo_last_error: string | null;
  members: { id: string; full_name: string; is_leader: boolean; profile_complete: boolean }[];
  member_count: number;
  help_used: number;
  help_active: boolean;
  help_status: "open" | "claimed" | null;
  open_flags: number;
  commits: number;
  last_commit_at: string | null;
  updates_filled: number;
  updates_expected: number;
  activity: number[];
  evaluation: { kind: string; status: string; score: number | null } | null;
}

interface Overview {
  event: EventInfo;
  server_time: string;
  teams: number;
  teams_without_problem: number;
  repos_linked: number;
  repo_errors: number;
  members: Record<string, number>;
  help: Record<string, number>;
  commits_last_hour: number;
  commits_total: number;
  updates_last_hour: number;
  flags_open: Record<string, number>;
  evaluations: Record<string, number>;
  workers_online: { id: string; capabilities: string[]; info: Record<string, any>; running: number }[];
}

const byDesk = (a: TeamRow, b: TeamRow) => (a.desk ?? "~").localeCompare(b.desk ?? "~", undefined, { numeric: true }) || a.name.localeCompare(b.name);

export function useTeams() {
  const { event } = useEventCtx();
  return useApi<{ teams: TeamRow[] }>(`${apiBase(event.id)}/org/teams`, { refetchInterval: 60_000 });
}

// ------------------------------------------------------------------------------------------ phase control

const NEXT: Record<string, { to: string; label: string; body: string; reason?: boolean }[]> = {
  draft: [{ to: "registration", label: "Open registration", body: "Participants can join with the invite link, form teams, pick problem statements and link repositories." }],
  registration: [
    { to: "live", label: "Start hacking", body: "Teams and problem statements lock (as configured), progress updates and help requests open, and every linked repository gets a baseline snapshot to detect pre-built code." },
    { to: "draft", label: "Back to draft", body: "Joining stops until registration opens again." },
  ],
  live: [{ to: "submission_closed", label: "Close submissions now", body: "Every repository is snapshotted at this instant. Pushes after this moment are not evaluated. Final AI evaluations start automatically." }],
  submission_closed: [
    { to: "results_published", label: "Publish results", body: "Final standings are frozen into a published snapshot that teams and the public board can see.", reason: true },
    { to: "live", label: "Reopen submissions", body: "Only possible within 15 minutes of closing and before final evaluations finish.", reason: true },
  ],
  results_published: [
    { to: "archived", label: "Archive event", body: "Everything becomes read only." },
    { to: "submission_closed", label: "Unpublish results", body: "Teams see provisional results until you publish again.", reason: true },
  ],
};

export function PhaseControl({ event }: { event: EventInfo }) {
  const { role } = useEventCtx();
  const transition = useAction<{ to: string; reason?: string }, { notes: string[] }>("post", `${apiBase(event.id)}/org/transition`, {
    invalidate: [""],
    success: (r) => r.notes?.[0] ?? "Event updated",
  });
  if (role !== "organizer") return null;
  const options = NEXT[event.status] ?? [];
  return (
    <>
      {options.map((option, i) => (
        <ConfirmButton
          key={option.to}
          variant={i === 0 ? "primary" : "ghost"}
          title={`${option.label}?`}
          body={option.body}
          confirmLabel={option.label}
          reason={option.reason ? { label: "Reason", required: option.to !== "results_published" } : undefined}
          loading={transition.isPending}
          onConfirm={(reason) => transition.mutateAsync({ to: option.to, reason: reason || undefined })}
        >
          {option.label}
        </ConfirmButton>
      ))}
    </>
  );
}

// ------------------------------------------------------------------------------------------ overview

export function OverviewPage() {
  const { event, base, role } = useEventCtx();
  const overview = useApi<Overview>(`${apiBase(event.id)}/org/overview`, { refetchInterval: 30_000 });
  const teams = useTeams();
  const [selected, setSelected] = useState<string | null>(null);
  if (overview.data?.server_time) syncClock(overview.data.server_time);
  if (overview.isLoading) return <Loading />;
  if (overview.error || !overview.data) return <Page><ErrorState error={overview.error} /></Page>;
  const o = overview.data;
  const openHelp = o.help.open ?? 0;
  const claimed = o.help.claimed ?? 0;
  const flags = Object.values(o.flags_open).reduce((a, b) => a + b, 0);
  const finals = Object.entries(o.evaluations).filter(([k]) => k.startsWith("final."));
  const finalsDone = finals.filter(([k]) => k.endsWith("succeeded") || k.endsWith("needs_review")).reduce((a, [, v]) => a + v, 0);
  const finalsTotal = finals.filter(([k]) => !k.endsWith("superseded")).reduce((a, [, v]) => a + v, 0);
  const llmWorkers = o.workers_online.filter((w) => w.capabilities.includes("llm"));
  return (
    <Page>
      <PageHead title="Command center" sub={`${STATUS_LABEL[o.event.status]}${o.event.venue ? ` · ${o.event.venue}` : ""}`}>
        <PhaseControl event={o.event} />
      </PageHead>
      <div className="grid cols-4 keep" style={{ marginBottom: 16 }}>
        <Stat label="Teams" value={o.teams} delta={`${o.repos_linked} repositories linked${o.teams_without_problem ? ` · ${o.teams_without_problem} without a problem` : ""}`} />
        <Stat label="Waiting for help" value={openHelp} tone={openHelp ? "warn" : undefined} delta={`${claimed} being handled`} />
        <Stat label="Commits in the last hour" value={o.commits_last_hour} delta={`${o.commits_total.toLocaleString()} total · ${o.updates_last_hour} updates`} />
        {finalsTotal ? (
          <Stat label="Final evaluations" value={`${finalsDone}/${finalsTotal}`} tone={finalsDone === finalsTotal ? "accent" : undefined} delta={`${llmWorkers.length} evaluator${llmWorkers.length === 1 ? "" : "s"} online`} />
        ) : (
          <Stat label="Evaluators online" value={llmWorkers.length} delta={llmWorkers[0]?.info?.model ? `${llmWorkers[0].info.model}${llmWorkers[0].info.gpu ? ` on ${llmWorkers[0].info.gpu}` : ""}` : "no model detected"} />
        )}
      </div>
      <div className="split">
        <Card>
          <CardHead title="Floor" meta={teams.data ? plural(teams.data.teams.length, "desk") : undefined}>
            <div className="legend">
              <span><i className="help" /> help requested</span>
              <span><i className="claimed" /> organizer on the way</span>
              <span><i className="flag" /> integrity flag</span>
            </div>
          </CardHead>
          <div className="card-body">
            {teams.isLoading ? <Loading /> : teams.data?.teams.length ? <FloorBoard teams={teams.data.teams} onSelect={setSelected} /> : <Empty title="No teams yet">Teams appear here as participants create them</Empty>}
          </div>
        </Card>
        <div className="stack gap-16">
          <HelpQueueCard compact />
          <Card>
            <CardHead title="Needs attention" />
            <div className="list">
              {flags ? (
                <Link to={`${base}/org/integrity`} className="list-item clickable" style={{ color: "inherit", textDecoration: "none" }}>
                  <Badge tone={o.flags_open.critical ? "danger" : "warn"}>{flags}</Badge>
                  <span className="grow">Open integrity flags</span>
                </Link>
              ) : null}
              {o.repo_errors ? (
                <Link to={`${base}/org/teams`} className="list-item clickable" style={{ color: "inherit", textDecoration: "none" }}>
                  <Badge tone="warn">{o.repo_errors}</Badge>
                  <span className="grow">Repositories that cannot be read</span>
                </Link>
              ) : null}
              {o.evaluations["final.needs_review"] ? (
                <Link to={`${base}/org/evaluations`} className="list-item clickable" style={{ color: "inherit", textDecoration: "none" }}>
                  <Badge tone="warn">{o.evaluations["final.needs_review"]}</Badge>
                  <span className="grow">Evaluations waiting for review</span>
                </Link>
              ) : null}
              {o.evaluations["final.failed"] ? (
                <Link to={`${base}/org/system`} className="list-item clickable" style={{ color: "inherit", textDecoration: "none" }}>
                  <Badge tone="danger">{o.evaluations["final.failed"]}</Badge>
                  <span className="grow">Evaluations that failed</span>
                </Link>
              ) : null}
              {role === "organizer" && llmWorkers.length === 0 ? (
                <Link to={`${base}/org/system`} className="list-item clickable" style={{ color: "inherit", textDecoration: "none" }}>
                  <Badge tone="warn">0</Badge>
                  <span className="grow">No evaluator laptop is online</span>
                </Link>
              ) : null}
              {!flags && !o.repo_errors && !o.evaluations["final.needs_review"] && !o.evaluations["final.failed"] && llmWorkers.length ? (
                <div className="list-item"><CheckCircle2 {...ICON} style={{ color: "var(--ok)" }} /><span className="secondary">Nothing needs you right now</span></div>
              ) : null}
            </div>
          </Card>
        </div>
      </div>
      {selected ? <TeamDrawer teamId={selected} onClose={() => setSelected(null)} /> : null}
    </Page>
  );
}

function FloorBoard({ teams, onSelect }: { teams: TeamRow[]; onSelect: (id: string) => void }) {
  const now = useNow(30_000);
  const sorted = useMemo(() => [...teams].filter((t) => t.status === "active").sort(byDesk), [teams]);
  return (
    <div className="floor">
      {sorted.map((t) => {
        const quiet = !t.last_commit_at || now - Date.parse(t.last_commit_at) > 2 * 3600_000;
        const state = t.help_status === "open" ? "help" : t.help_status === "claimed" ? "claimed" : "";
        const peak = Math.max(1, ...t.activity);
        return (
          <button key={t.id} className={`floor-tile ${state} ${t.open_flags ? "flagged" : ""} ${quiet && !state ? "quiet" : ""}`} onClick={() => onSelect(t.id)} title={`${t.name}${t.problem_code ? ` · ${t.problem_code}` : ""}`}>
            <Desk value={t.desk} />
            <span className="name">{t.name}</span>
            <div className="meta">
              <div className="pulse-bar" aria-label="Commits per hour, last 6 hours">
                {t.activity.map((n, i) => (
                  <span key={i} className={n ? "on" : ""} style={{ height: n ? 4 + Math.round((n / peak) * 10) : 3 }} />
                ))}
              </div>
              <span>{state === "help" ? "help" : state === "claimed" ? "on it" : t.last_commit_at ? ago(t.last_commit_at, now).replace(" ago", "") : "no push"}</span>
            </div>
          </button>
        );
      })}
    </div>
  );
}

// ------------------------------------------------------------------------------------------ help desk

export function HelpQueueCard({ compact }: { compact?: boolean }) {
  const { event, base } = useEventCtx();
  const now = useNow(15_000);
  const { data, isLoading } = useApi<{ requests: HelpRequest[] }>(`${apiBase(event.id)}/org/help?scope=active`, { refetchInterval: 30_000 });
  const claim = useAction<{ id: string }>("post", (b) => `${apiBase(event.id)}/org/help/${b.id}/claim`, { invalidate: ["/org/help", "/org/overview", "/org/teams"] });
  const [resolving, setResolving] = useState<HelpRequest | null>(null);
  const requests = [...(data?.requests ?? [])].sort((a, b) => (a.status === b.status ? Date.parse(a.created_at) - Date.parse(b.created_at) : a.status === "open" ? -1 : 1));
  return (
    <Card>
      <CardHead title="Help queue" meta={requests.length ? `${requests.filter((r) => r.status === "open").length} waiting` : undefined}>
        {compact ? <Link to={`${base}/org/help`} className="btn btn-ghost btn-sm">Open desk</Link> : null}
      </CardHead>
      {isLoading ? <Loading /> : requests.length ? (
        <div className="list">
          {requests.slice(0, compact ? 6 : 100).map((r) => {
            const minutes = (now - Date.parse(r.created_at)) / 60000;
            return (
              <div key={r.id} className="list-item" style={{ alignItems: "flex-start" }}>
                <Desk value={r.desk} />
                <div className="grow stack tight">
                  <span className="row wrap">
                    <span style={{ fontWeight: 500 }}>{r.team_name}</span>
                    <span className="small muted">{CATEGORY_LABEL[r.category] ?? r.category}</span>
                  </span>
                  {r.message ? <span className="small secondary">{r.message}</span> : null}
                  <span className="small" style={{ color: r.status === "open" && minutes >= 5 ? "var(--warn)" : "var(--text-3)" }}>
                    {r.status === "claimed" ? `${r.claimed_by_name ?? "Someone"} is on it · ` : ""}waiting {waited(r.created_at, now)}
                  </span>
                </div>
                <div className="row gap-4">
                  {r.status === "open" ? (
                    <Button size="sm" variant="primary" loading={claim.isPending && claim.variables?.id === r.id} onClick={() => claim.mutate({ id: r.id })}>On my way</Button>
                  ) : null}
                  <Button size="sm" variant="secondary" onClick={() => setResolving(r)}>Resolve</Button>
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <Empty icon={<LifeBuoy size={20} strokeWidth={1.5} />} title="No one is waiting" />
      )}
      {resolving ? <ResolveDialog request={resolving} onClose={() => setResolving(null)} /> : null}
    </Card>
  );
}

function ResolveDialog({ request, onClose }: { request: HelpRequest; onClose: () => void }) {
  const { event } = useEventCtx();
  const [note, setNote] = useState("");
  const [refund, setRefund] = useState(false);
  const resolve = useAction<{ note: string; refund: boolean }>("post", `${apiBase(event.id)}/org/help/${request.id}/resolve`, { invalidate: ["/org/help", "/org/overview", "/org/teams"], success: "Request resolved" });
  return (
    <Dialog
      open
      onClose={onClose}
      title={`Resolve: ${request.team_name}`}
      sub={request.message ?? CATEGORY_LABEL[request.category]}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" loading={resolve.isPending} onClick={() => resolve.mutate({ note, refund }, { onSuccess: onClose })}>Resolve</Button>
        </>
      }
    >
      <Field label="What was done" hint="Visible to organizers">
        <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} maxLength={500} />
      </Field>
      <Switch checked={refund} onChange={setRefund} label="Refund this request to the team's quota (venue or organizer problem)" />
    </Dialog>
  );
}

export function HelpDeskPage() {
  const { event } = useEventCtx();
  const [scope, setScope] = useState<"active" | "all">("active");
  const history = useApi<{ requests: HelpRequest[] }>(scope === "all" ? `${apiBase(event.id)}/org/help?scope=all` : null);
  const [permission, setPermission] = useState(typeof Notification !== "undefined" ? Notification.permission : "denied");
  return (
    <Page>
      <PageHead title="Help desk" sub="Claim a request before walking over, so nobody else goes too">
        {permission === "default" ? (
          <Button variant="secondary" icon={<Bell {...ICON} />} onClick={() => Notification.requestPermission().then(setPermission)}>Desktop alerts</Button>
        ) : null}
        <Segmented value={scope} onChange={setScope} options={[{ value: "active", label: "Waiting" }, { value: "all", label: "History" }]} />
      </PageHead>
      {scope === "active" ? (
        <HelpQueueCard />
      ) : (
        <Card>
          {history.isLoading ? <Loading /> : (
            <div className="table-wrap">
              <table className="table">
                <thead><tr><th>Desk</th><th>Team</th><th>Category</th><th>Status</th><th>Handled by</th><th>Raised</th><th>Note</th></tr></thead>
                <tbody>
                  {(history.data?.requests ?? []).map((r) => (
                    <tr key={r.id}>
                      <td><Desk value={r.desk} /></td>
                      <td>{r.team_name}</td>
                      <td className="dim">{CATEGORY_LABEL[r.category]}</td>
                      <td><Badge tone={r.status === "resolved" ? "ok" : r.status === "open" ? "warn" : undefined}>{r.status}</Badge>{!r.counts_against_quota ? <span className="small muted"> refunded</span> : null}</td>
                      <td className="dim">{r.claimed_by_name ?? "—"}</td>
                      <td className="dim nowrap">{when(r.created_at)}</td>
                      <td className="dim truncate" style={{ maxWidth: 280 }}>{r.resolution ?? r.message ?? ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}
    </Page>
  );
}

// ------------------------------------------------------------------------------------------ teams

export function TeamsPage() {
  const { data, error, isLoading } = useTeams();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<"all" | "attention">("all");
  const [selected, setSelected] = useState<string | null>(null);
  const [desksOpen, setDesksOpen] = useState(false);
  if (isLoading) return <Loading />;
  if (error) return <Page><ErrorState error={error} /></Page>;
  const q = query.trim().toLowerCase();
  const rows = (data?.teams ?? [])
    .filter((t) => !q || t.name.toLowerCase().includes(q) || (t.desk ?? "").toLowerCase().includes(q) || t.members.some((m) => m.full_name.toLowerCase().includes(q)))
    .filter((t) => filter === "all" || !t.repo_url || t.repo_last_error || t.open_flags || !t.problem_code || t.members.some((m) => !m.profile_complete))
    .sort(byDesk);
  return (
    <Page>
      <PageHead title="Teams" sub={plural(data?.teams.length ?? 0, "team")}>
        <div className="row" style={{ position: "relative" }}>
          <Search {...ICON} className="muted" style={{ position: "absolute", left: 10 }} />
          <Input style={{ paddingLeft: 32, width: 240 }} placeholder="Search" value={query} onChange={(e) => setQuery(e.target.value)} />
        </div>
        <Segmented value={filter} onChange={setFilter} options={[{ value: "all", label: "All" }, { value: "attention", label: "Needs attention" }]} />
        <Button variant="secondary" onClick={() => setDesksOpen(true)}>Assign desks</Button>
      </PageHead>
      <Card>
        {rows.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Desk</th>
                  <th>Team</th>
                  <th>Problem</th>
                  <th>Repository</th>
                  <th className="num">Commits</th>
                  <th className="num">Updates</th>
                  <th className="num">Help</th>
                  <th className="num">AI score</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((t) => (
                  <tr key={t.id} className="clickable" onClick={() => setSelected(t.id)}>
                    <td><Desk value={t.desk} /></td>
                    <td>
                      <div className="stack tight" style={{ padding: "6px 0" }}>
                        <span className="row">
                          <span style={{ fontWeight: 500 }}>{t.name}</span>
                          {t.status !== "active" ? <Badge tone="danger">{t.status}</Badge> : null}
                          {t.open_flags ? <Badge tone="danger">{plural(t.open_flags, "flag")}</Badge> : null}
                          {t.help_status ? <Badge tone="warn">help</Badge> : null}
                        </span>
                        <span className="small muted truncate" style={{ maxWidth: 360 }}>
                          {t.members.map((m) => m.full_name).join(", ")}
                          {t.members.some((m) => !m.profile_complete) ? " · profile incomplete" : ""}
                        </span>
                      </div>
                    </td>
                    <td>{t.problem_code ? <span className="desk">{t.problem_code}</span> : <span className="small muted">none</span>}</td>
                    <td>
                      {t.repo_url ? (
                        <span className="stack tight">
                          <span className="row small"><Sha value={t.repo_head_sha} /><span className="muted">{t.last_commit_at ? ago(t.last_commit_at) : "no commits"}</span></span>
                          {t.repo_last_error ? <span className="small" style={{ color: "var(--danger)" }}>cannot read</span> : null}
                        </span>
                      ) : <span className="small muted">not linked</span>}
                    </td>
                    <td className="num mono">{t.commits}</td>
                    <td className="num mono">{t.updates_expected ? `${t.updates_filled}/${t.updates_expected}` : t.updates_filled}</td>
                    <td className="num mono">{t.help_used}</td>
                    <td className="num mono">{score(t.evaluation?.score ?? null)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <Empty title={q ? "No teams match" : "No teams yet"} />}
      </Card>
      {selected ? <TeamDrawer teamId={selected} onClose={() => setSelected(null)} /> : null}
      {desksOpen && data ? <DesksDialog teams={data.teams} onClose={() => setDesksOpen(false)} /> : null}
    </Page>
  );
}

function DesksDialog({ teams, onClose }: { teams: TeamRow[]; onClose: () => void }) {
  const { event } = useEventCtx();
  const [desks, setDesks] = useState<Record<string, string>>(() => Object.fromEntries(teams.map((t) => [t.id, t.desk ?? ""])));
  const [prefix, setPrefix] = useState("A-");
  const save = useAction<{ desks: Record<string, string | null> }>("post", `${apiBase(event.id)}/org/desks`, { invalidate: ["/org/teams", "/org/help"], success: "Desks saved" });
  const sorted = [...teams].sort((a, b) => a.name.localeCompare(b.name));
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title="Assign desks"
      sub="Desk numbers appear on help requests, the floor board and judge lists"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" loading={save.isPending} onClick={() => save.mutate({ desks: Object.fromEntries(Object.entries(desks).map(([k, v]) => [k, v.trim() || null])) }, { onSuccess: onClose })}>Save desks</Button>
        </>
      }
    >
      <div className="row">
        <Input style={{ width: 120 }} value={prefix} onChange={(e) => setPrefix(e.target.value)} />
        <Button variant="secondary" onClick={() => setDesks(Object.fromEntries(sorted.map((t, i) => [t.id, `${prefix}${String(i + 1).padStart(2, "0")}`])))}>Number alphabetically</Button>
      </div>
      <div className="grid cols-2" style={{ gap: 8 }}>
        {sorted.map((t) => (
          <div key={t.id} className="row">
            <span className="grow truncate">{t.name}</span>
            <Input className="mono input-sm" style={{ width: 96 }} value={desks[t.id] ?? ""} onChange={(e) => setDesks({ ...desks, [t.id]: e.target.value })} />
          </div>
        ))}
      </div>
    </Dialog>
  );
}

interface TeamDetail {
  team: TeamRow & { join_code: string; status_reason: string | null; repo_health: any };
  problem: { id: string; code: string; title: string } | null;
  readiness: { ready: boolean; missing: string[] };
  members: { id: string; full_name: string; email: string; phone: string | null; institution: string | null; github_username: string | null; profile_missing: string[]; is_leader: boolean }[];
  timeline: TimelineEntry[];
  commits: CommitInfo[];
  flags: Flag[];
  evaluations: { id: string; kind: string; status: string; score: number | null; effective_score: number | null; sha: string; finished_at: string | null; error: string | null }[];
  help: HelpRequest[];
  submission: { sha: string | null; frozen_at: string; source: string; archived: boolean; note: string | null } | null;
  updates_expected: number;
  updates_filled: number;
}

export function TeamDrawer({ teamId, onClose }: { teamId: string; onClose: () => void }) {
  const { event, base, role } = useEventCtx();
  const api = apiBase(event.id);
  const { data, error, isLoading } = useApi<TeamDetail>(`${api}/org/teams/${teamId}`);
  const [tab, setTab] = useState<"timeline" | "commits" | "members" | "flags">("timeline");
  const sync = useAction("post", `${api}/org/teams/${teamId}/sync`, { invalidate: ["/org/teams"], success: "Repository check queued" });
  const patch = useAction<Record<string, unknown>>("patch", `${api}/org/teams/${teamId}`, { invalidate: ["/org/teams"], success: "Team updated" });
  const [desk, setDesk] = useState<string | null>(null);
  return (
    <Drawer
      open
      onClose={onClose}
      title={data ? <><Desk value={data.team.desk} /><h2 className="truncate">{data.team.name}</h2>{data.team.status !== "active" ? <Badge tone="danger">{data.team.status}</Badge> : null}</> : <h2>Team</h2>}
      actions={data?.team.repo_url ? <Button size="sm" variant="secondary" icon={<RefreshCw {...ICON} />} loading={sync.isPending} onClick={() => sync.mutate(undefined)}>Check repo now</Button> : null}
    >
      {isLoading ? <Loading /> : error || !data ? <ErrorState error={error} /> : (
        <div className="stack loose">
          <dl className="kv">
            <dt>Problem</dt>
            <dd>{data.problem ? `${data.problem.code} · ${data.problem.title}` : "not chosen"}</dd>
            <dt>Repository</dt>
            <dd className="row wrap">
              {data.team.repo_url ? <a href={data.team.repo_url} target="_blank" rel="noreferrer noopener" className="mono">{data.team.repo_url.replace("https://github.com/", "")} <ExternalLink size={12} strokeWidth={1.5} /></a> : "not linked"}
              {data.team.repo_branch ? <Badge>{data.team.repo_branch}</Badge> : null}
            </dd>
            {data.team.repo_last_error ? (<><dt>Repo error</dt><dd style={{ color: "var(--danger)" }}>{data.team.repo_last_error}</dd></>) : null}
            {data.submission ? (<><dt>Submission</dt><dd className="row"><Sha value={data.submission.sha} /><span className="small muted">{data.submission.source.replace(/_/g, " ")}{data.submission.archived ? " · archived" : ""}</span></dd></>) : null}
            <dt>Join code</dt>
            <dd className="mono">{data.team.join_code}</dd>
            <dt>Progress</dt>
            <dd>{data.updates_expected ? `${data.updates_filled} of ${data.updates_expected} hourly updates` : plural(data.timeline.filter((t) => t.kind === "update").length, "update")}</dd>
            <dt>Readiness</dt>
            <dd>{data.readiness.ready ? <Badge tone="ok">ready</Badge> : <span className="small secondary">{data.readiness.missing.join(" · ")}</span>}</dd>
          </dl>
          <div className="row wrap">
            <Input className="mono input-sm" style={{ width: 120 }} placeholder="Desk" defaultValue={data.team.desk ?? ""} onChange={(e) => setDesk(e.target.value)} />
            <Button size="sm" variant="secondary" disabled={desk === null} loading={patch.isPending} onClick={() => patch.mutate({ desk })}>Save desk</Button>
            {role === "organizer" ? (
              data.team.status === "active" ? (
                <ConfirmButton size="sm" variant="danger" title={`Disqualify ${data.team.name}?`} body="The team is excluded from standings. This is recorded in the audit log and the reason is shown to the team." reason={{ label: "Reason", required: true }} confirmLabel="Disqualify" onConfirm={(reason) => patch.mutateAsync({ status: "disqualified", status_reason: reason })}>
                  Disqualify
                </ConfirmButton>
              ) : (
                <ConfirmButton size="sm" variant="secondary" title={`Reinstate ${data.team.name}?`} confirmLabel="Reinstate" onConfirm={() => patch.mutateAsync({ status: "active" })}>Reinstate</ConfirmButton>
              )
            ) : null}
            {data.evaluations[0] && role === "organizer" ? <Link className="btn btn-ghost btn-sm" to={`${base}/org/evaluations?team=${teamId}`}>Evaluation · {score(data.evaluations[0].effective_score)}</Link> : null}
          </div>
          {data.team.status_reason ? <Notice tone="danger">{data.team.status_reason}</Notice> : null}
          <div>
            <Tabs
              value={tab}
              onChange={setTab}
              tabs={[
                { value: "timeline", label: `Timeline · ${data.timeline.length}` },
                { value: "commits", label: `Commits · ${data.commits.length}` },
                { value: "members", label: `Members · ${data.members.length}` },
                { value: "flags", label: `Flags · ${data.flags.length}` },
              ]}
            />
            {tab === "timeline" ? (
              data.timeline.length ? (
                <div className="timeline">
                  {data.timeline.map((e) => (
                    <div key={e.id} className="tl-item">
                      <span className={`tl-mark ${e.kind}`}>{e.kind === "update" ? <Send size={11} strokeWidth={1.5} /> : <Check size={11} strokeWidth={1.5} />}</span>
                      <div className="tl-body">
                        <div className="row between top"><span className={e.kind === "system" ? "secondary" : ""} style={{ fontWeight: e.kind === "update" ? 500 : 400 }}>{e.title}</span><span className="small muted nowrap">{when(e.created_at)}</span></div>
                        {e.body ? <Markdown>{e.body}</Markdown> : null}
                        {e.kind === "update" ? <span className="small muted">{e.author_name} · {plural(e.commit_count, "commit")} · <span className="num">+{e.additions} −{e.deletions}</span></span> : null}
                      </div>
                    </div>
                  ))}
                </div>
              ) : <Empty title="No activity yet" />
            ) : null}
            {tab === "commits" ? (
              <div className="list card">
                {data.commits.map((c) => (
                  <div key={c.sha} className="list-item">
                    <GitCommitHorizontal {...ICON} className="muted" />
                    <div className="grow stack tight">
                      <span className="truncate">{c.message || "(no message)"}</span>
                      <span className="small muted"><Sha value={c.sha} /> · {c.author_name}{c.is_member ? "" : " (not a member)"} · seen {when(c.first_seen_at)} · authored {when(c.authored_at)}</span>
                    </div>
                    <span className="small mono num muted nowrap">+{c.counted_additions}</span>
                  </div>
                ))}
                {data.commits.length === 0 ? <Empty title="No commits observed" /> : null}
              </div>
            ) : null}
            {tab === "members" ? (
              <div className="list card">
                {data.members.map((m) => (
                  <div key={m.id} className="list-item">
                    <div className="grow stack tight">
                      <span className="row">{m.full_name}{m.is_leader ? <Badge>leader</Badge> : null}</span>
                      <span className="small muted">{[m.email, m.phone, m.institution, m.github_username ? `@${m.github_username}` : null].filter(Boolean).join(" · ")}</span>
                    </div>
                    {m.profile_missing.length ? <Badge tone="warn">missing {m.profile_missing.join(", ")}</Badge> : null}
                  </div>
                ))}
              </div>
            ) : null}
            {tab === "flags" ? (
              data.flags.length ? <div className="stack">{data.flags.map((f) => <FlagCard key={f.id} flag={f} />)}</div> : <Empty title="No integrity flags" />
            ) : null}
          </div>
        </div>
      )}
    </Drawer>
  );
}

export function FlagCard({ flag, actions }: { flag: Flag; actions?: React.ReactNode }) {
  const d = flag.details ?? {};
  return (
    <div className="card card-pad stack">
      <div className="row between top">
        <div className="stack tight">
          <span className="row wrap">
            <Badge tone={flag.severity === "critical" ? "danger" : flag.severity === "warning" ? "warn" : undefined}>{flag.severity}</Badge>
            <span style={{ fontWeight: 500 }}>{flag.title}</span>
          </span>
          <span className="small muted">{flag.kind.replace(/_/g, " ")} · {when(flag.created_at)}{flag.status !== "open" ? ` · ${flag.status}` : ""}</span>
        </div>
        {actions}
      </div>
      {Array.isArray(d.examples) && d.examples.length ? (
        <div className="code">
          <pre>{d.examples.slice(0, 6).map((e: any) => `${e.path ?? e.sha?.slice(0, 7) ?? ""}${e.line ? `:${e.line}` : ""}  ${e.text ?? e.message ?? e.authored_at ?? ""}`).join("\n")}</pre>
        </div>
      ) : null}
      {Array.isArray(d.file_pairs) ? (
        <div className="code">
          <div className="code-head"><span>{d.team_a_name}</span><span className="mono">{Math.round((d.containment ?? 0) * 100)}% shared</span><span>{d.team_b_name}</span></div>
          <pre>{d.file_pairs.map((p: any) => `${p.file_a}  ⟷  ${p.file_b}   (${p.shared})`).join("\n")}</pre>
        </div>
      ) : null}
      {d.code_lines ? <span className="small secondary">{d.code_lines} lines in {d.files} files at go-live · {d.commits_before_start} commits authored before the start</span> : null}
      {d.error ? <span className="small secondary">{d.error}</span> : null}
      {flag.review_note ? <span className="small secondary">Decision: {flag.review_note}</span> : null}
    </div>
  );
}

// ------------------------------------------------------------------------------------------ messages

interface SentMessage {
  id: string;
  kind: string;
  priority: string;
  audience: string;
  title: string;
  body: string;
  requires_ack: boolean;
  created_at: string;
  sender_name: string | null;
  targets: { id: string; name: string }[];
  acked_teams: number;
  expected_teams: number;
  read_count: number;
}

const TEMPLATES = [
  { label: "Call for review", kind: "review_call", priority: "urgent", title: "Team {team}: please come to the review desk", body: "Bring a laptop with your demo ready.", ack: true },
  { label: "Mentor visit", kind: "direct", priority: "important", title: "A mentor is coming to your desk", body: "", ack: true },
  { label: "Hourly reminder", kind: "announcement", priority: "info", title: "Post your progress update for this hour", body: "Open Progress timeline and tell us what you built.", ack: false },
] as const;

export function MessagesAdminPage() {
  const { event, role } = useEventCtx();
  const api = apiBase(event.id);
  const sent = useApi<{ messages: SentMessage[] }>(`${api}/org/messages`);
  const teams = useTeams();
  const [form, setForm] = useState({ kind: "announcement", priority: "info", audience: role === "volunteer" ? "teams" : "everyone", title: "", body: "", requires_ack: false });
  const [teamIds, setTeamIds] = useState<string[]>([]);
  const [acks, setAcks] = useState<SentMessage | null>(null);
  const send = useAction<Record<string, unknown>>("post", `${api}/org/messages`, { invalidate: ["/org/messages", "/messages"], success: "Message sent" });
  const applyTemplate = (i: number) => {
    const t = TEMPLATES[i];
    const name = teamIds.length === 1 ? teams.data?.teams.find((x) => x.id === teamIds[0])?.name ?? "{team}" : "{team}";
    setForm({ ...form, kind: t.kind, priority: t.priority, title: t.title.replace("{team}", name), body: t.body, requires_ack: t.ack, audience: t.kind === "announcement" ? form.audience : "teams" });
  };
  const submit = () =>
    send.mutate({ ...form, team_ids: form.audience === "teams" ? teamIds : [] }, { onSuccess: () => { setForm({ ...form, title: "", body: "" }); setTeamIds([]); } });
  return (
    <Page>
      <PageHead title="Messages" sub="Announcements reach dashboards instantly; urgent ones stay on screen until dismissed" />
      <div className="split">
        <Card>
          <CardHead title="Sent" meta={sent.data ? plural(sent.data.messages.length, "message") : undefined} />
          {sent.isLoading ? <Loading /> : sent.data?.messages.length ? (
            <div className="list">
              {sent.data.messages.map((m) => (
                <div key={m.id} className="list-item clickable" style={{ alignItems: "flex-start" }} onClick={() => setAcks(m)}>
                  <Megaphone {...ICON} className="muted" style={{ marginTop: 2 }} />
                  <div className="grow stack tight">
                    <span className="row wrap">
                      {m.priority !== "info" ? <Badge tone={m.priority === "urgent" ? "warn" : "accent"}>{m.priority}</Badge> : null}
                      <span style={{ fontWeight: 500 }}>{m.title}</span>
                    </span>
                    <span className="small muted">
                      to {m.audience === "teams" ? m.targets.map((t) => t.name).join(", ") : m.audience} · {m.sender_name} · {ago(m.created_at)}
                    </span>
                  </div>
                  {m.requires_ack ? <span className="small mono num nowrap" style={{ color: m.acked_teams < m.expected_teams ? "var(--warn)" : "var(--ok)" }}>{m.acked_teams}/{m.expected_teams} acked</span> : <span className="small muted nowrap num">{m.read_count} read</span>}
                </div>
              ))}
            </div>
          ) : <Empty title="No messages sent yet" />}
        </Card>
        <Card>
          <CardHead title="New message" />
          <div className="card-body stack">
            <div className="row wrap gap-4">
              {TEMPLATES.map((t, i) => <Button key={t.label} size="sm" variant="ghost" onClick={() => applyTemplate(i)}>{t.label}</Button>)}
            </div>
            <div className="grid cols-2">
              <Field label="Audience">
                <Select value={form.audience} onChange={(e) => setForm({ ...form, audience: e.target.value })}>
                  {role === "organizer" ? <option value="everyone">Everyone</option> : null}
                  {role === "organizer" ? <option value="participants">All participants</option> : null}
                  <option value="teams">Selected teams</option>
                  {role === "organizer" ? <option value="judges">Judges</option> : null}
                  <option value="staff">Organizers and volunteers</option>
                </Select>
              </Field>
              <Field label="Priority">
                <Select value={form.priority} onChange={(e) => setForm({ ...form, priority: e.target.value })}>
                  <option value="info">Info</option>
                  <option value="important">Important</option>
                  <option value="urgent">Urgent</option>
                </Select>
              </Field>
            </div>
            {form.audience === "teams" ? (
              <Field label={`Teams · ${teamIds.length} selected`}>
                <div className="card" style={{ maxHeight: 200, overflowY: "auto", padding: 8 }}>
                  {[...(teams.data?.teams ?? [])].sort(byDesk).map((t) => (
                    <label key={t.id} className="check" style={{ display: "flex", padding: "4px 4px" }}>
                      <input type="checkbox" checked={teamIds.includes(t.id)} onChange={(e) => setTeamIds(e.target.checked ? [...teamIds, t.id] : teamIds.filter((x) => x !== t.id))} />
                      <Desk value={t.desk} />
                      <span className="truncate">{t.name}</span>
                    </label>
                  ))}
                </div>
              </Field>
            ) : null}
            <Field label="Title"><Input value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} maxLength={160} /></Field>
            <Field label="Message" hint="Markdown works"><Textarea value={form.body} onChange={(e) => setForm({ ...form, body: e.target.value })} rows={4} maxLength={5000} /></Field>
            <Switch checked={form.requires_ack} onChange={(v) => setForm({ ...form, requires_ack: v })} label="Ask teams to acknowledge" />
            <div className="row end">
              <Button variant="primary" icon={<Send {...ICON} />} loading={send.isPending} disabled={form.title.trim().length < 2 || (form.audience === "teams" && !teamIds.length)} onClick={submit}>Send</Button>
            </div>
          </div>
        </Card>
      </div>
      {acks ? <AckDialog message={acks} onClose={() => setAcks(null)} /> : null}
    </Page>
  );
}

function AckDialog({ message, onClose }: { message: SentMessage; onClose: () => void }) {
  const { event } = useEventCtx();
  const { data, isLoading } = useApi<{ teams: { team_id: string; team_name: string; desk: string | null; acked_at: string | null; note: string | null }[] }>(`${apiBase(event.id)}/org/messages/${message.id}/acks`);
  const rows = [...(data?.teams ?? [])].sort((a, b) => Number(!!a.acked_at) - Number(!!b.acked_at));
  return (
    <Dialog open onClose={onClose} title={message.title} sub={message.requires_ack ? `${message.acked_teams} of ${message.expected_teams} teams acknowledged` : `${message.read_count} reads`} wide>
      {message.body ? <Markdown>{message.body}</Markdown> : null}
      {isLoading ? <Loading /> : (
        <div className="list card">
          {rows.map((r) => (
            <div key={r.team_id} className="list-item">
              <Desk value={r.desk} />
              <span className="grow">{r.team_name}</span>
              {r.note ? <span className="small secondary">“{r.note}”</span> : null}
              {r.acked_at ? <Badge tone="ok">{when(r.acked_at)}</Badge> : <Badge tone="warn">waiting</Badge>}
            </div>
          ))}
        </div>
      )}
    </Dialog>
  );
}
