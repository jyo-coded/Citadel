import { useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import {
  CheckCircle2,
  Circle,
  Copy,
  Crown,
  GitBranch,
  GitCommitHorizontal,
  LifeBuoy,
  Link2,
  LogOut,
  Mail,
  RefreshCw,
  Send,
  ShieldCheck,
  UserMinus,
  Users,
} from "lucide-react";
import { useApi, useAction } from "@/api";
import { Page, apiBase, useEventCtx } from "@/components/Shell";
import {
  Badge,
  Bar,
  Button,
  Card,
  CardHead,
  ConfirmButton,
  Desk,
  Dialog,
  Empty,
  ErrorState,
  Field,
  ICON,
  Input,
  Loading,
  Markdown,
  Notice,
  PageHead,
  Select,
  Sha,
  Switch,
  Textarea,
} from "@/components/ui";
import { useToast } from "@/components/toast";
import { CATEGORY_LABEL, ago, clock, duration, initials, plural, score, syncClock, useNow, waited, when } from "@/lib/format";
import type { CommitInfo, EventInfo, Problem, TimelineEntry } from "@/types";

interface Dashboard {
  event: EventInfo;
  server_time: string;
  me: { profile_missing: string[] };
  team: null | {
    id: string;
    name: string;
    desk: string | null;
    status: string;
    status_reason: string | null;
    join_code: string;
    join_enabled: boolean;
    is_leader: boolean;
    repo_url: string | null;
    repo_branch: string | null;
    repo_head_sha: string | null;
    repo_last_polled_at: string | null;
    repo_last_error: string | null;
    repo_health: null | {
      code_lines: number;
      languages: Record<string, number>;
      frameworks: string[];
      checklist: { label: string; ok: boolean }[];
      security: { counts: Record<string, number>; top: { title: string; path: string; line: number | null; severity: string }[] };
      checked_at: string;
    };
    members: { id: string; full_name: string; is_leader: boolean; profile_complete: boolean; is_me: boolean }[];
    readiness: { ready: boolean; missing: string[] };
    problem: { id: string; code: string; title: string } | null;
    submission_sha: string | null;
  };
  help: null | { quota: number; used: number; remaining: number; cooldown_until: string | null; active_id: string | null; active_status: string | null; enabled: boolean };
  timeline: null | { enabled: boolean; interval_minutes?: number; expected?: number; filled?: number; filled_slots?: number[]; current_slot?: number | null; current_slot_filled?: boolean; next_slot_at?: string | null };
  schedule: { round: string; slot_start: string | null; slot_end: string | null; panel: string | null; location: string | null }[];
  unread_messages: number;
  can: { edit_team: boolean; choose_problem: boolean; link_repo: boolean; post_update: boolean };
}

function useDashboard() {
  const { event } = useEventCtx();
  const query = useApi<Dashboard>(`${apiBase(event.id)}/p/dashboard`, { refetchInterval: 60_000 });
  if (query.data?.server_time) syncClock(query.data.server_time);
  return query;
}

const PROFILE_LABEL: Record<string, string> = { full_name: "name", phone: "phone", institution: "institution", program: "program", graduation_year: "graduation year", github_username: "GitHub username" };

export function ParticipantDashboard() {
  const { data, error, isLoading } = useDashboard();
  if (isLoading) return <Loading />;
  if (error || !data) return <Page><ErrorState error={error} /></Page>;
  if (!data.team) return <NoTeam data={data} />;
  const { team } = data;
  return (
    <Page>
      <PageHead
        title={
          <span className="row gap-12">
            {team.name}
            <Desk value={team.desk} />
          </span>
        }
        sub={team.problem ? `${team.problem.code} · ${team.problem.title}` : "No problem statement selected yet"}
      >
        {data.unread_messages ? (
          <Link to="../messages" relative="path" className="btn btn-secondary">
            <Mail {...ICON} /> {plural(data.unread_messages, "unread message")}
          </Link>
        ) : null}
      </PageHead>
      {team.status !== "active" ? (
        <div style={{ marginBottom: 16 }}>
          <Notice tone="danger">
            Your team is {team.status}. {team.status_reason}
          </Notice>
        </div>
      ) : null}
      {data.me.profile_missing.length ? (
        <div style={{ marginBottom: 16 }}>
          <Notice tone="warn">
            Complete your profile: {data.me.profile_missing.map((f) => PROFILE_LABEL[f] ?? f).join(", ")}. <Link to="/profile">Open profile</Link>
          </Notice>
        </div>
      ) : null}
      <div className="split">
        <div className="stack gap-16">
          <DeadlineCard data={data} />
          {!team.readiness.ready && data.event.status !== "submission_closed" ? <ReadinessCard data={data} /> : null}
          <RepoCard data={data} />
        </div>
        <div className="stack gap-16">
          <HelpCard data={data} />
          {data.schedule.length ? <ScheduleCard schedule={data.schedule} /> : null}
          <MembersCard data={data} />
        </div>
      </div>
    </Page>
  );
}

function DeadlineCard({ data }: { data: Dashboard }) {
  const now = useNow(1000);
  const { event, timeline } = data;
  const [open, setOpen] = useState(false);
  const deadline = event.hack_ends_at ? Date.parse(event.hack_ends_at) + event.freeze_grace_seconds * 1000 : null;
  const start = event.went_live_at ? Date.parse(event.went_live_at) : event.hack_starts_at ? Date.parse(event.hack_starts_at) : null;
  let label = "Submissions close in";
  let value = deadline ? duration(deadline - now) : "—";
  if (event.status === "registration") {
    label = start ? "Hacking starts in" : "Waiting for organizers to start";
    value = start && start > now ? duration(start - now) : "soon";
  } else if (event.status === "submission_closed" || event.status === "results_published" || event.status === "archived") {
    label = "Submissions closed";
    value = event.frozen_at ? clock(event.frozen_at) : "closed";
  } else if (deadline && deadline <= now) {
    value = "closing";
  }
  const totalSlots = start && deadline && event.timeline_interval_minutes ? Math.max(1, Math.ceil((deadline - start) / (event.timeline_interval_minutes * 60000))) : 0;
  const filled = new Set(timeline?.filled_slots ?? []);
  const current = timeline?.current_slot ?? -1;
  return (
    <Card>
      <div className="card-body stack gap-16">
        <div className="row between top wrap">
          <div className="stack tight">
            <span className="clock-label">{label}</span>
            <span className="clock">{value}</span>
            {event.hack_ends_at && event.status === "live" ? <span className="small muted">Deadline {when(event.hack_ends_at)}</span> : null}
          </div>
          {data.can.post_update ? (
            <Button variant="primary" icon={<Send {...ICON} />} onClick={() => setOpen(true)}>
              Post progress update
            </Button>
          ) : null}
        </div>
        {totalSlots && timeline?.enabled ? (
          <div className="stack tight">
            <div className="row between small">
              <span className="secondary">Hourly progress updates</span>
              <span className="muted num">
                {timeline.filled ?? 0} of {timeline.expected ?? 0} so far
              </span>
            </div>
            <div className="hours" aria-label="Progress updates by hour">
              {Array.from({ length: Math.min(totalSlots, 72) }, (_, i) => (
                <span key={i} title={`Hour ${i + 1}`} className={filled.has(i) ? "done" : i === current ? "now" : i < current ? "missed" : ""} />
              ))}
            </div>
            {timeline.current_slot !== null && timeline.current_slot !== undefined && !timeline.current_slot_filled && event.status === "live" ? (
              <span className="small muted">No update yet for hour {(timeline.current_slot ?? 0) + 1}</span>
            ) : null}
          </div>
        ) : null}
      </div>
      <UpdateDialog open={open} onClose={() => setOpen(false)} />
    </Card>
  );
}

export function UpdateDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { event } = useEventCtx();
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const post = useAction<{ title: string; body: string }>("post", `${apiBase(event.id)}/p/team/timeline`, {
    invalidate: ["/p/dashboard", "/p/team/timeline"],
    success: "Update posted",
  });
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Post a progress update"
      sub="Commits pushed since your last update are attached automatically"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            loading={post.isPending}
            disabled={title.trim().length < 3}
            onClick={() => post.mutate({ title, body }, { onSuccess: () => { setTitle(""); setBody(""); onClose(); } })}
          >
            Post update
          </Button>
        </>
      }
    >
      <Field label="What did you get done">
        <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Login flow and task API working" maxLength={140} autoFocus />
      </Field>
      <Field label="Details" hint="Markdown works. Mention blockers so organizers can help">
        <Textarea value={body} onChange={(e) => setBody(e.target.value)} rows={5} maxLength={4000} />
      </Field>
    </Dialog>
  );
}

function ReadinessCard({ data }: { data: Dashboard }) {
  const team = data.team!;
  const items = [
    { label: `At least ${data.event.team_min_size} member${data.event.team_min_size > 1 ? "s" : ""}`, ok: team.members.length >= data.event.team_min_size },
    { label: "Every member's profile is complete", ok: team.members.every((m) => m.profile_complete) },
    { label: "Problem statement chosen", ok: !!team.problem },
    { label: "Repository linked", ok: !!team.repo_url },
  ];
  return (
    <Card>
      <CardHead title="Before hacking starts" meta={`${items.filter((i) => i.ok).length} of ${items.length} done`}>
        <Link to="setup" className="btn btn-secondary btn-sm">Open team setup</Link>
      </CardHead>
      <div className="list">
        {items.map((item) => (
          <div key={item.label} className="list-item" style={{ minHeight: 44 }}>
            {item.ok ? <CheckCircle2 {...ICON} style={{ color: "var(--ok)" }} /> : <Circle {...ICON} className="muted" />}
            <span className={item.ok ? "secondary" : ""}>{item.label}</span>
          </div>
        ))}
      </div>
    </Card>
  );
}

function RepoCard({ data }: { data: Dashboard }) {
  const team = data.team!;
  const health = team.repo_health;
  if (!team.repo_url)
    return (
      <Card>
        <Empty icon={<GitBranch size={20} strokeWidth={1.5} />} title="No repository linked">
          {team.is_leader ? <Link to="setup">Link your GitHub repository</Link> : "Your team leader links the repository from team setup"}
        </Empty>
      </Card>
    );
  return (
    <Card>
      <CardHead title="Repository" meta={team.repo_last_polled_at ? `checked ${ago(team.repo_last_polled_at)}` : "waiting for first check"}>
        <a className="btn btn-secondary btn-sm" href={team.repo_url} target="_blank" rel="noreferrer noopener">
          <Link2 {...ICON} /> Open
        </a>
      </CardHead>
      <div className="card-body stack">
        <div className="row wrap gap-12">
          <span className="mono truncate">{team.repo_url.replace("https://", "")}</span>
          <Badge>
            <GitBranch size={12} strokeWidth={1.5} /> {team.repo_branch}
          </Badge>
          {data.team?.submission_sha ? <Badge tone="accent">submitted <Sha value={data.team.submission_sha} /></Badge> : <Sha value={team.repo_head_sha} />}
        </div>
        {team.repo_last_error ? <Notice tone="danger">{team.repo_last_error}</Notice> : null}
        {health ? (
          <div className="stack">
            <div className="row wrap gap-16 small secondary">
              <span className="num">{health.code_lines.toLocaleString()} lines of code</span>
              <span>{Object.keys(health.languages).slice(0, 3).join(", ")}</span>
              {health.frameworks.length ? <span>{health.frameworks.slice(0, 4).join(", ")}</span> : null}
            </div>
            <div className="grid cols-2" style={{ gap: 8 }}>
              {health.checklist.map((item) => (
                <span key={item.label} className="row small">
                  {item.ok ? <CheckCircle2 size={14} strokeWidth={1.5} style={{ color: "var(--ok)" }} /> : <Circle size={14} strokeWidth={1.5} className="muted" />}
                  <span className={item.ok ? "secondary" : ""}>{item.label}</span>
                </span>
              ))}
            </div>
            {health.security.top.length ? (
              <Notice tone="warn" icon={<ShieldCheck {...ICON} />}>
                <div className="stack tight">
                  <span>Security checks found {plural(health.security.top.length, "issue")} worth fixing</span>
                  {health.security.top.slice(0, 3).map((f, i) => (
                    <span key={i} className="small secondary mono truncate">
                      {f.title} · {f.path}
                      {f.line ? `:${f.line}` : ""}
                    </span>
                  ))}
                </div>
              </Notice>
            ) : null}
          </div>
        ) : (
          <span className="caption">Health checks appear after the first push is analyzed</span>
        )}
      </div>
    </Card>
  );
}

function HelpCard({ data }: { data: Dashboard }) {
  const { event } = useEventCtx();
  const now = useNow(1000);
  const toast = useToast();
  const help = data.help!;
  const [open, setOpen] = useState(false);
  const [category, setCategory] = useState("technical");
  const [message, setMessage] = useState("");
  const call = useAction<{ category: string; message: string }>("post", `${apiBase(event.id)}/p/help`, { invalidate: ["/p/dashboard", "/p/help"] });
  const cancel = useAction<{ id: string }>("post", (b) => `${apiBase(event.id)}/p/help/${b.id}/cancel`, { invalidate: ["/p/dashboard", "/p/help"], success: "Request cancelled" });
  const cooldown = help.cooldown_until ? Date.parse(help.cooldown_until) - now : 0;
  const blocked = !help.enabled || help.remaining <= 0 || cooldown > 0 || !!help.active_id || data.team?.status !== "active";
  return (
    <Card>
      <div className="card-body stack gap-16">
        <div className="row between">
          <h3>Need an organizer</h3>
          <span className="small muted num">
            {help.remaining} of {help.quota} left
          </span>
        </div>
        {help.active_id ? (
          <div className="stack">
            <Notice tone={help.active_status === "claimed" ? "accent" : "warn"} icon={<LifeBuoy {...ICON} />}>
              {help.active_status === "claimed" ? "An organizer is on the way to your desk" : "Request sent. An organizer will come to your desk"}
              {data.team?.desk ? <> <Desk value={data.team.desk} /></> : null}
            </Notice>
            <Button variant="ghost" size="sm" onClick={() => cancel.mutate({ id: help.active_id! })} loading={cancel.isPending}>
              Cancel request
            </Button>
          </div>
        ) : (
          <button className="help-button" disabled={blocked} onClick={() => setOpen(true)}>
            <LifeBuoy size={18} strokeWidth={1.5} />
            {cooldown > 0 ? `Available in ${duration(cooldown)}` : help.remaining <= 0 ? "No requests left" : "Call for help"}
          </button>
        )}
        <span className="caption">Requests cancelled within two minutes are refunded. Organizers can refund requests caused by venue problems.</span>
      </div>
      <Dialog
        open={open}
        onClose={() => setOpen(false)}
        title="Call an organizer to your desk"
        sub={`This uses 1 of your ${help.remaining} remaining requests`}
        footer={
          <>
            <Button variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
            <Button
              variant="primary"
              loading={call.isPending}
              onClick={() =>
                call.mutate(
                  { category, message },
                  {
                    onSuccess: () => {
                      setOpen(false);
                      setMessage("");
                      toast.show({ title: "Help is on the way", body: "Stay at your desk", tone: "ok" });
                    },
                  },
                )
              }
            >
              Send request
            </Button>
          </>
        }
      >
        <Field label="What do you need">
          <Select value={category} onChange={(e) => setCategory(e.target.value)}>
            {Object.entries(CATEGORY_LABEL).map(([value, label]) => (
              <option key={value} value={value}>{label}</option>
            ))}
          </Select>
        </Field>
        <Field label="Details" hint="Optional, helps us bring the right person">
          <Textarea value={message} onChange={(e) => setMessage(e.target.value)} maxLength={500} rows={3} />
        </Field>
      </Dialog>
    </Card>
  );
}

function ScheduleCard({ schedule }: { schedule: Dashboard["schedule"] }) {
  return (
    <Card>
      <CardHead title="Your presentations" />
      <div className="list">
        {schedule.map((slot, i) => (
          <div key={i} className="list-item">
            <span className="mono num" style={{ minWidth: 48 }}>{slot.slot_start ? clock(slot.slot_start) : "—"}</span>
            <div className="grow stack tight">
              <span>{slot.round}</span>
              <span className="small muted">{[slot.panel, slot.location].filter(Boolean).join(" · ") || "Judges come to your desk"}</span>
            </div>
          </div>
        ))}
      </div>
    </Card>
  );
}

function MembersCard({ data }: { data: Dashboard }) {
  const team = data.team!;
  return (
    <Card>
      <CardHead title="Team" meta={`${team.members.length} of ${data.event.team_max_size}`}>
        <Link to="setup" className="btn btn-ghost btn-sm"><Users {...ICON} /> Manage</Link>
      </CardHead>
      <div className="list">
        {team.members.map((m) => (
          <div key={m.id} className="list-item" style={{ minHeight: 48 }}>
            <span className="avatar">{initials(m.full_name)}</span>
            <span className="grow truncate">{m.full_name}{m.is_me ? <span className="muted"> (you)</span> : null}</span>
            {m.is_leader ? <Badge>leader</Badge> : null}
            {!m.profile_complete ? <Badge tone="warn">profile</Badge> : null}
          </div>
        ))}
      </div>
    </Card>
  );
}

function NoTeam({ data }: { data: Dashboard }) {
  const { event } = useEventCtx();
  const [name, setName] = useState("");
  const [code, setCode] = useState("");
  const create = useAction<{ name: string }>("post", `${apiBase(event.id)}/p/teams`, { invalidate: [`/api/events/${event.id}`], success: "Team created" });
  const join = useAction<{ code: string }>("post", `${apiBase(event.id)}/p/teams/join`, { invalidate: [`/api/events/${event.id}`], success: (r: any) => `Joined ${r?.name ?? "the team"}` });
  const open = data.can.edit_team;
  return (
    <Page>
      <PageHead title={data.event.name} sub={open ? "Create a team or join one with the code your team leader shares" : "Teams are locked. Ask an organizer at the help desk"} />
      <div className="grid cols-2">
        <Card>
          <form className="card-body stack" onSubmit={(e: FormEvent) => { e.preventDefault(); create.mutate({ name }); }}>
            <h3>Create a team</h3>
            <p className="caption">You become the team leader and get a join code for your teammates</p>
            <Field label="Team name"><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Nexus" maxLength={40} disabled={!open} /></Field>
            <Button variant="primary" loading={create.isPending} disabled={!open || name.trim().length < 3}>Create team</Button>
          </form>
        </Card>
        <Card>
          <form className="card-body stack" onSubmit={(e: FormEvent) => { e.preventDefault(); join.mutate({ code }); }}>
            <h3>Join a team</h3>
            <p className="caption">Teams have {data.event.team_min_size} to {data.event.team_max_size} members</p>
            <Field label="Join code"><Input className="mono" value={code} onChange={(e) => setCode(e.target.value.toUpperCase())} placeholder="K7Q2M9TX" maxLength={16} disabled={!open} /></Field>
            <Button variant="secondary" loading={join.isPending} disabled={!open || code.trim().length < 6}>Join team</Button>
          </form>
        </Card>
      </div>
    </Page>
  );
}

// ------------------------------------------------------------------------------------------ team setup

export function TeamSetupPage() {
  const { event } = useEventCtx();
  const { data, error, isLoading } = useDashboard();
  const problems = useApi<{ problems: Problem[] }>(`${apiBase(event.id)}/p/problems`);
  const base = apiBase(event.id);
  const inv = ["/p/dashboard", "/p/problems", `/api/events/${event.id}`];
  const rename = useAction<{ name?: string; join_enabled?: boolean }>("patch", `${base}/p/team`, { invalidate: inv, success: "Saved" });
  const rotate = useAction("post", `${base}/p/team/rotate-code`, { invalidate: inv, success: "New join code created" });
  const remove = useAction<{ id: string }>("post", (b) => `${base}/p/team/members/${b.id}/remove`, { invalidate: inv, success: "Member removed" });
  const transfer = useAction<{ user_id: string }>("post", `${base}/p/team/transfer`, { invalidate: inv, success: "Leadership transferred" });
  const leave = useAction("post", `${base}/p/team/leave`, { invalidate: inv, success: "You left the team" });
  const choose = useAction<{ problem_statement_id: string }>("post", `${base}/p/team/problem`, { invalidate: inv, success: "Problem statement selected" });
  const link = useAction<{ url: string; branch?: string }>("post", `${base}/p/team/repo`, { invalidate: inv, success: "Repository linked" });
  const [repo, setRepo] = useState("");
  const [branch, setBranch] = useState("");
  const [name, setName] = useState<string | null>(null);
  const toast = useToast();
  if (isLoading) return <Loading />;
  if (error || !data) return <Page><ErrorState error={error} /></Page>;
  if (!data.team) return <NoTeam data={data} />;
  const team = data.team;
  const leader = team.is_leader;
  const joinUrl = team.join_code;
  return (
    <Page>
      <PageHead title="Team and repository" sub={leader ? "You are the team leader" : "Only the team leader can change these settings"} />
      <div className="split">
        <div className="stack gap-16">
          <Card>
            <CardHead title="Problem statement" meta={data.can.choose_problem ? undefined : "locked"} />
            {problems.isLoading ? <Loading /> : (
              <div className="list">
                {(problems.data?.problems ?? []).map((ps) => {
                  const mine = team.problem?.id === ps.id;
                  return (
                    <div key={ps.id} className="list-item" style={{ alignItems: "flex-start", paddingTop: 16, paddingBottom: 16 }}>
                      <span className="desk" style={{ marginTop: 2 }}>{ps.code}</span>
                      <div className="grow stack tight">
                        <span style={{ fontWeight: 500 }}>{ps.title}</span>
                        {ps.track ? <span className="small muted">{ps.track}</span> : null}
                        <div className="caption"><Markdown>{ps.description}</Markdown></div>
                        {ps.features.length ? (
                          <div className="stack tight" style={{ marginTop: 8 }}>
                            <span className="small muted">Evaluated features</span>
                            {ps.features.map((f) => (
                              <span key={f.title} className="small secondary">· {f.title}{f.weight > 1 ? ` (weight ${f.weight})` : ""}</span>
                            ))}
                          </div>
                        ) : null}
                      </div>
                      <div className="stack tight" style={{ alignItems: "flex-end" }}>
                        {mine ? <Badge tone="accent">selected</Badge> : leader && data.can.choose_problem ? (
                          <Button size="sm" variant="secondary" disabled={ps.full} loading={choose.isPending && choose.variables?.problem_statement_id === ps.id} onClick={() => choose.mutate({ problem_statement_id: ps.id })}>
                            {ps.full ? "Full" : "Choose"}
                          </Button>
                        ) : null}
                        {ps.max_teams ? <span className="small muted num">{ps.teams} of {ps.max_teams} teams</span> : null}
                      </div>
                    </div>
                  );
                })}
                {problems.data?.problems.length === 0 ? <Empty title="No problem statements published yet" /> : null}
              </div>
            )}
          </Card>
          <Card>
            <CardHead title="Repository" />
            <div className="card-body stack">
              {team.repo_url ? (
                <div className="row wrap gap-12">
                  <span className="mono">{team.repo_url.replace("https://", "")}</span>
                  <Badge><GitBranch size={12} strokeWidth={1.5} /> {team.repo_branch}</Badge>
                  <Sha value={team.repo_head_sha} />
                </div>
              ) : (
                <p className="caption">Create a repository on GitHub for this event, then link it here. It must be public, or private with the organizers' GitHub account added.</p>
              )}
              {team.repo_last_error ? <Notice tone="danger">{team.repo_last_error}</Notice> : null}
              {leader && data.can.link_repo ? (
                <form className="stack" onSubmit={(e: FormEvent) => { e.preventDefault(); link.mutate({ url: repo, branch: branch || undefined }, { onSuccess: () => setRepo("") }); }}>
                  <div className="grid" style={{ gridTemplateColumns: "minmax(0, 2fr) minmax(0, 1fr)" }}>
                    <Field label={team.repo_url ? "Change repository" : "GitHub URL"}>
                      <Input className="mono" value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="https://github.com/team/project" />
                    </Field>
                    <Field label="Branch" hint="Default branch if empty">
                      <Input className="mono" value={branch} onChange={(e) => setBranch(e.target.value)} placeholder="main" />
                    </Field>
                  </div>
                  <div className="row end"><Button variant="primary" loading={link.isPending} disabled={!repo.trim()}>Link repository</Button></div>
                </form>
              ) : team.repo_url && event.status === "live" ? (
                <span className="caption">The repository is locked while the event is live</span>
              ) : null}
            </div>
          </Card>
        </div>
        <div className="stack gap-16">
          <Card>
            <CardHead title="Invite teammates" />
            <div className="card-body stack">
              <div className="row">
                <span className="clock" style={{ fontSize: 28 }}>{joinUrl}</span>
                <Button size="sm" variant="ghost" aria-label="Copy code" icon={<Copy {...ICON} />} onClick={() => { navigator.clipboard?.writeText(joinUrl); toast.show({ title: "Join code copied", tone: "ok" }); }} />
              </div>
              <p className="caption">Teammates sign in, open this event and enter the code under Join a team</p>
              {leader ? (
                <div className="row between">
                  <Switch checked={team.join_enabled} onChange={(v) => rename.mutate({ join_enabled: v })} label="Accepting members" />
                  <Button size="sm" variant="ghost" icon={<RefreshCw {...ICON} />} loading={rotate.isPending} onClick={() => rotate.mutate(undefined)}>New code</Button>
                </div>
              ) : null}
            </div>
          </Card>
          <Card>
            <CardHead title="Members" meta={`${team.members.length} of ${data.event.team_max_size}`} />
            <div className="list">
              {team.members.map((m) => (
                <div key={m.id} className="list-item">
                  <span className="avatar">{initials(m.full_name)}</span>
                  <div className="grow stack tight">
                    <span className="truncate">{m.full_name}{m.is_me ? <span className="muted"> (you)</span> : null}</span>
                    {!m.profile_complete ? <span className="small" style={{ color: "var(--warn)" }}>profile incomplete</span> : null}
                  </div>
                  {m.is_leader ? <Badge><Crown size={12} strokeWidth={1.5} /> leader</Badge> : leader && data.can.edit_team ? (
                    <div className="row gap-4">
                      <ConfirmButton size="sm" variant="ghost" title={`Make ${m.full_name} the team leader?`} body="They will control the problem statement, repository and members." confirmLabel="Transfer" onConfirm={() => transfer.mutateAsync({ user_id: m.id })}>
                        <Crown {...ICON} />
                      </ConfirmButton>
                      <ConfirmButton size="sm" variant="ghost" title={`Remove ${m.full_name} from the team?`} confirmLabel="Remove" onConfirm={() => remove.mutateAsync({ id: m.id })}>
                        <UserMinus {...ICON} />
                      </ConfirmButton>
                    </div>
                  ) : null}
                </div>
              ))}
            </div>
          </Card>
          {leader ? (
            <Card>
              <form className="card-body stack" onSubmit={(e: FormEvent) => { e.preventDefault(); if (name) rename.mutate({ name }); }}>
                <Field label="Team name"><Input defaultValue={team.name} onChange={(e) => setName(e.target.value)} disabled={!data.can.edit_team} /></Field>
                <div className="row end"><Button variant="secondary" disabled={!name || !data.can.edit_team} loading={rename.isPending}>Rename</Button></div>
              </form>
            </Card>
          ) : null}
          {data.can.edit_team ? (
            <ConfirmButton variant="ghost" icon={<LogOut {...ICON} />} title="Leave this team?" body={leader && team.members.length > 1 ? "Transfer leadership first. Leaders cannot leave a team with other members." : "You can join or create another team afterwards."} confirmLabel="Leave team" onConfirm={() => leave.mutateAsync(undefined)}>
              Leave team
            </ConfirmButton>
          ) : null}
        </div>
      </div>
    </Page>
  );
}

// ------------------------------------------------------------------------------------------ timeline

export function TimelinePage() {
  const { event } = useEventCtx();
  const base = apiBase(event.id);
  const timeline = useApi<{ entries: TimelineEntry[]; slots: Dashboard["timeline"] }>(`${base}/p/team/timeline`);
  const commits = useApi<{ commits: CommitInfo[] }>(`${base}/p/team/commits?limit=60`);
  const [open, setOpen] = useState(false);
  return (
    <Page>
      <PageHead title="Progress timeline" sub="Your updates, with the commits behind each one">
        {event.status === "live" ? <Button variant="primary" icon={<Send {...ICON} />} onClick={() => setOpen(true)}>Post update</Button> : null}
      </PageHead>
      <div className="split">
        <Card>
          <CardHead title="Updates" meta={timeline.data?.slots?.enabled ? `${timeline.data.slots.filled} of ${timeline.data.slots.expected} hours reported` : undefined} />
          <div className="card-body">
            {timeline.isLoading ? <Loading /> : timeline.data?.entries.length ? (
              <div className="timeline">
                {timeline.data.entries.map((e) => (
                  <div key={e.id} className="tl-item">
                    <span className={`tl-mark ${e.kind}`}>{e.kind === "update" ? <Send size={11} strokeWidth={1.5} /> : <Circle size={8} strokeWidth={2} />}</span>
                    <div className="tl-body">
                      <div className="row between top">
                        <span style={{ fontWeight: e.kind === "update" ? 500 : 400 }} className={e.kind === "system" ? "secondary" : ""}>{e.title}</span>
                        <span className="small muted nowrap">{when(e.created_at)}</span>
                      </div>
                      {e.body ? <Markdown>{e.body}</Markdown> : null}
                      {e.kind === "update" ? (
                        <span className="small muted">
                          {e.author_name} · {plural(e.commit_count, "commit")}
                          {e.commit_count ? <span className="num"> · +{e.additions} −{e.deletions}</span> : null}
                          {e.slot_index !== null ? ` · hour ${e.slot_index + 1}` : ""}
                        </span>
                      ) : null}
                    </div>
                  </div>
                ))}
              </div>
            ) : <Empty title="No updates yet">Post one every hour so organizers and judges can follow your progress</Empty>}
          </div>
        </Card>
        <Card>
          <CardHead title="Recent commits" />
          {commits.isLoading ? <Loading /> : commits.data?.commits.length ? (
            <div className="list">
              {commits.data.commits.map((c) => (
                <div key={c.sha} className="list-item" style={{ alignItems: "flex-start" }}>
                  <GitCommitHorizontal {...ICON} className="muted" style={{ marginTop: 2 }} />
                  <div className="grow stack tight">
                    <span className="truncate">{c.message || "(no message)"}</span>
                    <span className="small muted">
                      <Sha value={c.sha} /> · {c.author_name} · {ago(c.first_seen_at)} · <span className="num">+{c.additions} −{c.deletions}</span>
                    </span>
                  </div>
                </div>
              ))}
            </div>
          ) : <Empty title="No commits seen yet">Push to your linked branch; new commits appear within a minute</Empty>}
        </Card>
      </div>
      <UpdateDialog open={open} onClose={() => setOpen(false)} />
    </Page>
  );
}

// ------------------------------------------------------------------------------------------ feedback

interface Feedback {
  available: boolean;
  judges: { round: string; score: number | null; criteria: { title: string; average: number; comments: string[] }[]; comments: string[] }[] | null;
  ai: null | {
    score: number | null;
    criteria: Record<string, { title: string; score: number | null; detail: string | null }>;
    features: { title: string; status: string; reason: string | null }[];
    security: { title: string; severity: string; path: string; line: number | null; owasp: string; advice: string | null }[];
    quality: Record<string, number> | null;
    practices: { label: string; earned: number; possible: number }[] | null;
  };
}

export function FeedbackPage() {
  const { event } = useEventCtx();
  const { data, error, isLoading } = useApi<Feedback>(`${apiBase(event.id)}/p/feedback`);
  if (isLoading) return <Loading />;
  if (error || !data) return <Page><ErrorState error={error} /></Page>;
  if (!data.available) return <Page><PageHead title="Feedback" /><Card><Empty title="Feedback appears after results are published" /></Card></Page>;
  return (
    <Page>
      <PageHead title="Feedback" sub="What the judges and the evaluator saw in your project" />
      <div className="split even">
        <div className="stack gap-16">
          {data.ai ? (
            <Card>
              <CardHead title="Code evaluation" meta={`score ${score(data.ai.score)}`} />
              <div className="card-body stack">
                {Object.entries(data.ai.criteria).map(([key, c]) => (
                  <div key={key} className="score-row">
                    <span className="truncate">{c.title}</span>
                    <Bar value={c.score ?? 0} tone="accent" />
                    <span className="val">{score(c.score, 0)}</span>
                  </div>
                ))}
              </div>
              {data.ai.features.length ? (
                <div className="list" style={{ borderTop: "1px solid var(--line)" }}>
                  {data.ai.features.map((f) => (
                    <div key={f.title} className="list-item" style={{ alignItems: "flex-start" }}>
                      <Badge tone={f.status === "implemented" ? "ok" : f.status === "partial" ? "warn" : undefined}>{f.status}</Badge>
                      <div className="grow stack tight"><span>{f.title}</span><span className="small muted">{f.reason}</span></div>
                    </div>
                  ))}
                </div>
              ) : null}
            </Card>
          ) : null}
          {data.ai?.security.length ? (
            <Card>
              <CardHead title="Security findings" meta="OWASP Top 10" />
              <div className="list">
                {data.ai.security.map((f, i) => (
                  <div key={i} className="finding">
                    <Badge tone={f.severity === "critical" || f.severity === "high" ? "danger" : f.severity === "medium" ? "warn" : undefined}>{f.severity}</Badge>
                    <div className="stack tight">
                      <span>{f.title}</span>
                      <span className="small mono muted truncate">{f.path}{f.line ? `:${f.line}` : ""}</span>
                      <span className="small muted">{f.owasp}{f.advice ? ` · ${f.advice}` : ""}</span>
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          ) : null}
        </div>
        <div className="stack gap-16">
          {(data.judges ?? []).map((round) => (
            <Card key={round.round}>
              <CardHead title={round.round} meta={`score ${score(round.score)}`} />
              <div className="card-body stack">
                {round.criteria.map((c) => (
                  <div key={c.title} className="stack tight">
                    <div className="row between"><span>{c.title}</span><span className="mono num">{c.average.toFixed(1)}</span></div>
                    {c.comments.map((comment, i) => <span key={i} className="small secondary">“{comment}”</span>)}
                  </div>
                ))}
                {round.comments.length ? <hr className="divider" /> : null}
                {round.comments.map((comment, i) => <p key={i} className="secondary">{comment}</p>)}
              </div>
            </Card>
          ))}
          {!data.judges?.length && !data.ai ? <Card><Empty title="Organizers did not share detailed feedback for this event" /></Card> : null}
        </div>
      </div>
    </Page>
  );
}

export { waited };
