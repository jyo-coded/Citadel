import { useEffect, useState } from "react";
import { Copy, KeyRound, Link2, Plus, Trash2, Upload } from "lucide-react";
import { useAction, useApi } from "@/api";
import { Page, apiBase, useEventCtx } from "@/components/Shell";
import {
  Badge,
  Button,
  Card,
  CardHead,
  ConfirmButton,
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
  Switch,
  Tabs,
  Textarea,
} from "@/components/ui";
import { useToast } from "@/components/toast";
import { fromLocalInput, plural, toLocalInput, when } from "@/lib/format";
import type { Criterion, EventInfo, Problem, Rubric } from "@/types";
import { PhaseControl } from "@/pages/org/live";

// ------------------------------------------------------------------------------------------ problems

const blankProblem = (): Problem => ({ id: "", code: "", title: "", description: "", track: "", max_teams: null, is_active: true, required_paths: ["README.md"], expected_stack: [], evaluator_notes: "", teams: 0, features: [] });

export function ProblemsPage() {
  const { event } = useEventCtx();
  const { data, error, isLoading } = useApi<{ problems: Problem[] }>(`${apiBase(event.id)}/org/problems`);
  const [editing, setEditing] = useState<Problem | null>(null);
  if (isLoading) return <Loading />;
  if (error) return <Page><ErrorState error={error} /></Page>;
  return (
    <Page>
      <PageHead title="Problem statements" sub="Each one carries the standard the evaluator checks: required features, required files and organizer notes">
        <Button variant="primary" icon={<Plus {...ICON} />} onClick={() => setEditing(blankProblem())}>Add problem statement</Button>
      </PageHead>
      {data?.problems.length ? (
        <div className="stack gap-12">
          {data.problems.map((ps) => (
            <Card key={ps.id}>
              <div className="card-body stack">
                <div className="row between top">
                  <div className="row wrap gap-12">
                    <span className="desk">{ps.code}</span>
                    <h3>{ps.title}</h3>
                    {ps.track ? <span className="small muted">{ps.track}</span> : null}
                    {!ps.is_active ? <Badge>inactive</Badge> : null}
                  </div>
                  <div className="row">
                    <span className="small muted num">{ps.teams}{ps.max_teams ? ` of ${ps.max_teams}` : ""} teams</span>
                    <Button size="sm" variant="secondary" onClick={() => setEditing(ps)}>Edit</Button>
                  </div>
                </div>
                <div className="caption"><Markdown>{ps.description}</Markdown></div>
                <div className="row wrap small secondary">
                  <span>{plural(ps.features.length, "required feature")}</span>
                  {ps.required_paths.length ? <span>· must contain {ps.required_paths.join(", ")}</span> : null}
                  {ps.expected_stack.length ? <span>· expected stack {ps.expected_stack.join(", ")}</span> : null}
                </div>
              </div>
            </Card>
          ))}
        </div>
      ) : <Card><Empty title="No problem statements yet">Teams pick one during registration; its required features become the evaluator's checklist</Empty></Card>}
      {editing ? <ProblemEditor problem={editing} onClose={() => setEditing(null)} /> : null}
    </Page>
  );
}

function ProblemEditor({ problem, onClose }: { problem: Problem; onClose: () => void }) {
  const { event } = useEventCtx();
  const api = apiBase(event.id);
  const [form, setForm] = useState({ ...problem, track: problem.track ?? "", evaluator_notes: problem.evaluator_notes ?? "" });
  const body = () => ({
    code: form.code,
    title: form.title,
    description: form.description,
    track: form.track || null,
    max_teams: form.max_teams ? Number(form.max_teams) : null,
    is_active: form.is_active ?? true,
    required_paths: form.required_paths.filter(Boolean),
    expected_stack: form.expected_stack.filter(Boolean),
    evaluator_notes: form.evaluator_notes || null,
    features: form.features.filter((f) => f.title.trim()).map((f) => ({ title: f.title, description: f.description, weight: Number(f.weight) || 1, hints: (f.hints ?? []).filter(Boolean) })),
  });
  const save = useAction<unknown>(problem.id ? "put" : "post", problem.id ? `${api}/org/problems/${problem.id}` : `${api}/org/problems`, { invalidate: ["/problems"], success: "Problem statement saved" });
  const remove = useAction("del", `${api}/org/problems/${problem.id}`, { invalidate: ["/problems"], success: "Problem statement deleted" });
  const setFeature = (i: number, patch: Partial<Problem["features"][number]>) => setForm({ ...form, features: form.features.map((f, j) => (j === i ? { ...f, ...patch } : f)) });
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={problem.id ? `Edit ${problem.code}` : "New problem statement"}
      footer={
        <>
          {problem.id ? <ConfirmButton variant="danger" title="Delete this problem statement?" body="Only possible while no team has chosen it." onConfirm={() => remove.mutateAsync(undefined).then(onClose)}>Delete</ConfirmButton> : null}
          <span className="grow" />
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" loading={save.isPending} onClick={() => save.mutate(body(), { onSuccess: onClose })}>Save</Button>
        </>
      }
    >
      <div className="grid" style={{ gridTemplateColumns: "120px minmax(0, 1fr) 160px" }}>
        <Field label="Code"><Input className="mono" value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })} placeholder="PS-01" /></Field>
        <Field label="Title"><Input value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></Field>
        <Field label="Max teams" hint="Empty for no limit"><Input type="number" min={1} value={form.max_teams ?? ""} onChange={(e) => setForm({ ...form, max_teams: e.target.value ? Number(e.target.value) : null })} /></Field>
      </div>
      <Field label="Description" hint="Markdown. Teams and judges see this"><Textarea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} rows={5} /></Field>
      <div className="grid cols-2">
        <Field label="Track" hint="Matched against judge expertise tags"><Input value={form.track} onChange={(e) => setForm({ ...form, track: e.target.value })} placeholder="web security" /></Field>
        <Field label="Status"><Switch checked={form.is_active ?? true} onChange={(v) => setForm({ ...form, is_active: v })} label="Teams can choose it" /></Field>
      </div>
      <div className="stack">
        <div className="row between"><h3>Required features</h3><span className="small muted">Each is verified against the code with cited evidence</span></div>
        {form.features.map((f, i) => (
          <div key={i} className="card card-pad stack">
            <div className="grid" style={{ gridTemplateColumns: "minmax(0, 1fr) 96px 32px", alignItems: "end" }}>
              <Field label="Feature"><Input value={f.title} onChange={(e) => setFeature(i, { title: e.target.value })} placeholder="Users log in with email and password" /></Field>
              <Field label="Weight"><Select value={String(f.weight)} onChange={(e) => setFeature(i, { weight: Number(e.target.value) })}>{[1, 2, 3, 4, 5].map((w) => <option key={w}>{w}</option>)}</Select></Field>
              <Button variant="ghost" aria-label="Remove feature" icon={<Trash2 {...ICON} />} onClick={() => setForm({ ...form, features: form.features.filter((_, j) => j !== i) })} />
            </div>
            <div className="grid cols-2">
              <Field label="What counts as done"><Input value={f.description} onChange={(e) => setFeature(i, { description: e.target.value })} /></Field>
              <Field label="Code words to look for" hint="Comma separated, like jwt, bcrypt, session"><Input value={(f.hints ?? []).join(", ")} onChange={(e) => setFeature(i, { hints: e.target.value.split(",").map((h) => h.trim()) })} /></Field>
            </div>
          </div>
        ))}
        <Button variant="ghost" icon={<Plus {...ICON} />} onClick={() => setForm({ ...form, features: [...form.features, { title: "", description: "", weight: 1, hints: [] }] })}>Add feature</Button>
      </div>
      <div className="grid cols-2">
        <Field label="Files the repository must contain" hint="Comma separated paths or globs"><Input className="mono" value={form.required_paths.join(", ")} onChange={(e) => setForm({ ...form, required_paths: e.target.value.split(",").map((p) => p.trim()) })} /></Field>
        <Field label="Expected stack" hint="Languages or frameworks, comma separated"><Input value={form.expected_stack.join(", ")} onChange={(e) => setForm({ ...form, expected_stack: e.target.value.split(",").map((p) => p.trim()) })} /></Field>
      </div>
      <Field label="Notes for the evaluator" hint="What a strong solution includes. Only the evaluator sees this"><Textarea value={form.evaluator_notes} onChange={(e) => setForm({ ...form, evaluator_notes: e.target.value })} rows={3} /></Field>
    </Dialog>
  );
}

// ------------------------------------------------------------------------------------------ rubrics

const METHOD_LABEL: Record<string, string> = {
  features: "Feature checklist (model + evidence)",
  llm: "Model judgement on anchored levels",
  quality: "Code quality metrics",
  security: "Security rules (OWASP)",
  practices: "Engineering practices",
  activity: "Commit activity and updates",
  judge: "Judge score",
};

export function RubricsPage() {
  const { event } = useEventCtx();
  const api = apiBase(event.id);
  const { data, error, isLoading } = useApi<{ rubrics: Rubric[] }>(`${api}/org/rubrics`);
  const [selected, setSelected] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const create = useAction<{ name: string; kind: string; scale_min?: number; scale_max?: number }, Rubric>("post", `${api}/org/rubrics`, { invalidate: ["/org/rubrics"], success: "Rubric created" });
  useEffect(() => {
    if (!selected && data?.rubrics.length) setSelected(data.rubrics[0].id);
  }, [data, selected]);
  if (isLoading) return <Loading />;
  if (error || !data) return <Page><ErrorState error={error} /></Page>;
  const rubric = data.rubrics.find((r) => r.id === selected) ?? null;
  return (
    <Page>
      <PageHead title="Rubrics" sub="The AI rubric decides what the evaluator scores; judge rubrics appear in the judges' scoring form">
        <Button variant="secondary" icon={<Plus {...ICON} />} onClick={() => setCreating(true)}>New judge rubric</Button>
      </PageHead>
      <Tabs value={selected ?? ""} onChange={setSelected} tabs={data.rubrics.map((r) => ({ value: r.id, label: `${r.name}${r.kind === "ai" ? " · AI" : ""}` }))} />
      {rubric ? <RubricEditor key={rubric.id} rubric={rubric} /> : <Empty title="No rubrics" />}
      <Dialog
        open={creating}
        onClose={() => setCreating(false)}
        title="New judge rubric"
        footer={<><Button variant="ghost" onClick={() => setCreating(false)}>Cancel</Button><Button variant="primary" loading={create.isPending} onClick={() => create.mutate({ name: "Mid-event review", kind: "judge", scale_min: 0, scale_max: 10 }, { onSuccess: (r) => { setSelected(r.id); setCreating(false); } })}>Create</Button></>}
      >
        <p className="secondary">Creates a rubric on a 0 to 10 scale. Add criteria and weights next, then attach it to a round.</p>
      </Dialog>
    </Page>
  );
}

function RubricEditor({ rubric }: { rubric: Rubric }) {
  const { event } = useEventCtx();
  const [criteria, setCriteria] = useState<Criterion[]>(rubric.criteria);
  const [name, setName] = useState(rubric.name);
  const [scale, setScale] = useState({ min: rubric.scale_min, max: rubric.scale_max });
  const save = useAction<Record<string, unknown>>("patch", `${apiBase(event.id)}/org/rubrics/${rubric.id}`, { invalidate: ["/org/rubrics"], success: "Rubric saved" });
  const total = criteria.reduce((a, c) => a + (Number(c.weight) || 0), 0);
  const locked = rubric.locked || (rubric.kind === "ai" && !!event.eval_model_digest);
  const set = (i: number, patch: Partial<Criterion>) => setCriteria(criteria.map((c, j) => (j === i ? { ...c, ...patch } : c)));
  const methods = rubric.kind === "ai" ? ["features", "llm", "quality", "security", "practices", "activity"] : ["judge"];
  return (
    <Card>
      <div className="card-body stack loose">
        {locked ? <Notice>This rubric is locked because a round using it has opened{rubric.kind === "ai" ? " or final evaluations started" : ""}. Changing criteria now would make scores inconsistent.</Notice> : null}
        <div className="grid cols-3">
          <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
          {rubric.kind === "judge" ? (
            <>
              <Field label="Lowest score"><Input type="number" value={scale.min} disabled={locked} onChange={(e) => setScale({ ...scale, min: Number(e.target.value) })} /></Field>
              <Field label="Highest score"><Input type="number" value={scale.max} disabled={locked} onChange={(e) => setScale({ ...scale, max: Number(e.target.value) })} /></Field>
            </>
          ) : null}
        </div>
        <div className="stack">
          <div className="row between">
            <h3>Criteria</h3>
            <span className="mono small" style={{ color: Math.abs(total - 100) < 0.01 ? "var(--ok)" : "var(--warn)" }}>{total}% of 100%</span>
          </div>
          <div className="weights" aria-hidden>
            {criteria.map((c, i) => <span key={i} style={{ flexGrow: Number(c.weight) || 0.01 }} />)}
          </div>
          {criteria.map((c, i) => (
            <div key={i} className="card card-pad stack">
              <div className="grid" style={{ gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1fr) 96px 32px", alignItems: "end" }}>
                <Field label="Title"><Input value={c.title} disabled={locked} onChange={(e) => set(i, { title: e.target.value })} /></Field>
                <Field label="How it is scored">
                  <Select value={c.method} disabled={locked || rubric.kind === "judge"} onChange={(e) => set(i, { method: e.target.value, anchors: e.target.value === "llm" ? (c.anchors.length === 5 ? c.anchors : ["", "", "", "", ""]) : c.anchors })}>
                    {methods.map((m) => <option key={m} value={m}>{METHOD_LABEL[m]}</option>)}
                  </Select>
                </Field>
                <Field label="Weight %"><Input type="number" min={1} max={100} value={c.weight} disabled={locked} onChange={(e) => set(i, { weight: Number(e.target.value) })} /></Field>
                <Button variant="ghost" aria-label="Remove" icon={<Trash2 {...ICON} />} disabled={locked} onClick={() => setCriteria(criteria.filter((_, j) => j !== i))} />
              </div>
              <Field label="Description"><Input value={c.description} disabled={locked} onChange={(e) => set(i, { description: e.target.value })} /></Field>
              {c.method === "llm" ? (
                <div className="stack tight">
                  <span className="small muted">Level descriptions: the model picks the level the code supports</span>
                  {[0, 1, 2, 3, 4].map((level) => (
                    <div key={level} className="row">
                      <span className="mono small muted" style={{ width: 24 }}>{level}</span>
                      <Input className="input-sm" value={c.anchors[level] ?? ""} disabled={locked} onChange={(e) => { const anchors = [...(c.anchors.length === 5 ? c.anchors : ["", "", "", "", ""])]; anchors[level] = e.target.value; set(i, { anchors }); }} />
                    </div>
                  ))}
                </div>
              ) : null}
            </div>
          ))}
          {!locked ? <Button variant="ghost" icon={<Plus {...ICON} />} onClick={() => setCriteria([...criteria, { key: "", title: "", description: "", weight: 10, method: methods[0], anchors: methods[0] === "llm" ? ["", "", "", "", ""] : [] }])}>Add criterion</Button> : null}
        </div>
        <div className="row end">
          <Button
            variant="primary"
            loading={save.isPending}
            disabled={!locked && Math.abs(total - 100) > 0.01}
            onClick={() => save.mutate(locked ? { name } : { name, scale_min: scale.min, scale_max: scale.max, criteria: criteria.map(({ id: _id, ...c }) => c) })}
          >
            Save rubric
          </Button>
        </div>
      </div>
    </Card>
  );
}

// ------------------------------------------------------------------------------------------ people

interface MemberRow {
  member_id: string;
  role: string;
  is_owner: boolean;
  expertise: string[];
  affiliation: string | null;
  max_load: number | null;
  team_name: string | null;
  user: { id: string; full_name: string; email: string; phone: string | null; institution: string | null; profile_missing: string[] };
}

interface Invite {
  id: string;
  role: string;
  label: string | null;
  url: string;
  max_uses: number | null;
  uses: number;
  expires_at: string | null;
  revoked_at: string | null;
}

export function PeoplePage() {
  const { event } = useEventCtx();
  const api = apiBase(event.id);
  const toast = useToast();
  const [tab, setTab] = useState<"participant" | "judge" | "staff" | "invites" | "allowlist">("participant");
  const members = useApi<{ members: MemberRow[] }>(`${api}/org/members`);
  const invites = useApi<{ invites: Invite[] }>(`${api}/org/invites`);
  const allowlist = useApi<{ entries: { id: string; email: string; name: string | null; external_ref: string | null; claimed: boolean }[]; total: number; claimed: number }>(tab === "allowlist" ? `${api}/org/allowlist` : null);
  const createInvite = useAction<{ role: string; label?: string; max_uses?: number | null }>("post", `${api}/org/invites`, { invalidate: ["/org/invites"], success: "Invite link created" });
  const revoke = useAction<{ id: string }>("del", (b) => `${api}/org/invites/${b.id}`, { invalidate: ["/org/invites"], success: "Invite revoked" });
  const removeMember = useAction<{ id: string }>("del", (b) => `${api}/org/members/${b.id}`, { invalidate: ["/org/members"], success: "Member removed" });
  const patchMember = useAction<{ id: string; expertise?: string[]; affiliation?: string; max_load?: number | null }>("patch", (b) => `${api}/org/members/${b.id}`, { invalidate: ["/org/members"], silent: false });
  const resetLink = useAction<{ id: string }, { url: string }>("post", (b) => `${api}/org/members/${b.id}/reset-link`, {});
  const importList = useAction<{ csv: string }, { added: number; invalid: number; duplicates: number }>("post", `${api}/org/allowlist`, { invalidate: ["/org/allowlist"], success: (r) => `${r.added} added, ${r.duplicates} already listed, ${r.invalid} invalid` });
  const [csv, setCsv] = useState("");
  const [reset, setReset] = useState<string | null>(null);
  const copy = (text: string) => { navigator.clipboard?.writeText(text); toast.show({ title: "Copied", tone: "ok" }); };
  const all = members.data?.members ?? [];
  const list = tab === "staff" ? all.filter((m) => m.role === "organizer" || m.role === "volunteer") : all.filter((m) => m.role === tab);
  return (
    <Page>
      <PageHead title="People and invites" sub={`${plural(all.filter((m) => m.role === "participant").length, "participant")} · ${plural(all.filter((m) => m.role === "judge").length, "judge")} · ${plural(all.filter((m) => m.role === "organizer" || m.role === "volunteer").length, "staff member")}`} />
      <Tabs value={tab} onChange={setTab} tabs={[{ value: "participant", label: "Participants" }, { value: "judge", label: "Judges" }, { value: "staff", label: "Staff" }, { value: "invites", label: "Invite links" }, { value: "allowlist", label: "Registration list" }]} />
      {tab === "invites" ? (
        <div className="stack gap-16">
          <div className="row wrap">
            {(["participant", "judge", "volunteer", "organizer"] as const).map((role) => (
              <Button key={role} variant="secondary" icon={<Link2 {...ICON} />} loading={createInvite.isPending && createInvite.variables?.role === role} onClick={() => createInvite.mutate({ role, max_uses: role === "participant" ? null : role === "organizer" ? 1 : 30 })}>
                New {role} link
              </Button>
            ))}
          </div>
          <Card>
            <div className="list">
              {(invites.data?.invites ?? []).map((inv) => (
                <div key={inv.id} className="list-item">
                  <Badge tone={inv.revoked_at ? undefined : "accent"}>{inv.role}</Badge>
                  <span className="mono small truncate grow">{inv.url}</span>
                  <span className="small muted num nowrap">{inv.uses}{inv.max_uses ? ` / ${inv.max_uses}` : ""} used</span>
                  {inv.revoked_at ? <span className="small muted">revoked</span> : (
                    <>
                      <Button size="sm" variant="ghost" icon={<Copy {...ICON} />} onClick={() => copy(inv.url)}>Copy</Button>
                      <ConfirmButton size="sm" variant="ghost" title="Revoke this link?" body="People who already joined keep their access." onConfirm={() => revoke.mutateAsync({ id: inv.id })}>Revoke</ConfirmButton>
                    </>
                  )}
                </div>
              ))}
            </div>
          </Card>
          <p className="caption">Judge, volunteer and organizer links are single-use or capped. Share the participant link on Unstop, email or the event group.</p>
        </div>
      ) : tab === "allowlist" ? (
        <div className="split">
          <Card>
            <CardHead title="Registered emails" meta={allowlist.data ? `${allowlist.data.claimed} of ${allowlist.data.total} joined` : undefined} />
            {allowlist.isLoading ? <Loading /> : (
              <div className="table-wrap" style={{ maxHeight: 520 }}>
                <table className="table">
                  <thead><tr><th>Email</th><th>Name</th><th>Registration</th><th>Joined</th></tr></thead>
                  <tbody>
                    {(allowlist.data?.entries ?? []).map((e) => (
                      <tr key={e.id}><td className="mono small">{e.email}</td><td>{e.name ?? "—"}</td><td className="dim">{e.external_ref ?? "—"}</td><td>{e.claimed ? <Badge tone="ok">joined</Badge> : <span className="small muted">not yet</span>}</td></tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
          <Card>
            <CardHead title="Import from Unstop" />
            <div className="card-body stack">
              <p className="caption">Paste the CSV export. Any column containing “email” is used; name and registration ID columns are picked up when present.</p>
              <Textarea className="mono" rows={10} value={csv} onChange={(e) => setCsv(e.target.value)} placeholder={"Name,Email,Registration ID\nAsha K,asha@college.edu,U-1042"} />
              <label className="btn btn-ghost btn-sm" style={{ alignSelf: "flex-start" }}>
                <Upload {...ICON} /> Choose CSV file
                <input type="file" accept=".csv,text/csv" hidden onChange={(e) => e.target.files?.[0]?.text().then(setCsv)} />
              </label>
              <Button variant="primary" disabled={!csv.trim()} loading={importList.isPending} onClick={() => importList.mutate({ csv }, { onSuccess: () => setCsv("") })}>Import</Button>
              {!event.require_allowlist ? <Notice>Joining is open to anyone with the link. Turn on “Only registered emails can join” in Event settings to enforce this list.</Notice> : null}
            </div>
          </Card>
        </div>
      ) : (
        <Card>
          {members.isLoading ? <Loading /> : list.length ? (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Contact</th>
                    {tab === "participant" ? <th>Team</th> : null}
                    {tab === "judge" ? <th>Expertise tags</th> : null}
                    {tab === "judge" ? <th className="num">Max teams</th> : null}
                    {tab === "staff" ? <th>Role</th> : null}
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {list.map((m) => (
                    <tr key={m.member_id}>
                      <td>
                        <span className="stack tight" style={{ padding: "6px 0" }}>
                          <span style={{ fontWeight: 500 }}>{m.user.full_name}</span>
                          {m.user.profile_missing.length && tab === "participant" ? <span className="small" style={{ color: "var(--warn)" }}>missing {m.user.profile_missing.join(", ")}</span> : null}
                        </span>
                      </td>
                      <td className="small secondary">{m.user.email}{m.user.phone ? ` · ${m.user.phone}` : ""}</td>
                      {tab === "participant" ? <td className="dim">{m.team_name ?? "no team"}</td> : null}
                      {tab === "judge" ? (
                        <td><Input className="input-sm" defaultValue={m.expertise.join(", ")} placeholder="web security, ml" onBlur={(e) => patchMember.mutate({ id: m.member_id, expertise: e.target.value.split(",").map((t) => t.trim()).filter(Boolean) })} /></td>
                      ) : null}
                      {tab === "judge" ? <td className="num"><Input className="input-sm" style={{ width: 72 }} type="number" min={1} defaultValue={m.max_load ?? ""} onBlur={(e) => patchMember.mutate({ id: m.member_id, max_load: e.target.value ? Number(e.target.value) : null })} /></td> : null}
                      {tab === "staff" ? <td className="dim">{m.is_owner ? "owner" : m.role}</td> : null}
                      <td className="right">
                        <span className="row end gap-4">
                          <Button size="sm" variant="ghost" icon={<KeyRound {...ICON} />} title="Password reset link" onClick={() => resetLink.mutate({ id: m.member_id }, { onSuccess: (r) => setReset(r.url) })} />
                          {!m.is_owner ? <ConfirmButton size="sm" variant="ghost" icon={<Trash2 {...ICON} />} title={`Remove ${m.user.full_name}?`} body="Participants must leave their team first. Judges with submitted scores cannot be removed." onConfirm={() => removeMember.mutateAsync({ id: m.member_id })}>{""}</ConfirmButton> : null}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <Empty title="Nobody here yet">Share an invite link from the Invite links tab</Empty>}
        </Card>
      )}
      <Dialog open={!!reset} onClose={() => setReset(null)} title="Password reset link" sub="Single use, valid for two hours. Hand it to the person directly">
        <div className="row"><Input className="mono" readOnly value={reset ?? ""} onFocus={(e) => e.target.select()} /><Button variant="secondary" icon={<Copy {...ICON} />} onClick={() => reset && copy(reset)}>Copy</Button></div>
      </Dialog>
    </Page>
  );
}

// ------------------------------------------------------------------------------------------ settings

export function SettingsPage() {
  const { event } = useEventCtx();
  const api = apiBase(event.id);
  const full = useApi<{ event: EventInfo }>(`${api}`);
  const [form, setForm] = useState<Record<string, any> | null>(null);
  const save = useAction<Record<string, unknown>>("patch", `${api}/org/settings`, { invalidate: [`/api/events/${event.id}`], success: "Settings saved" });
  useEffect(() => {
    const e = full.data?.event;
    if (e && !form) setForm({ ...e, hack_starts_at: toLocalInput(e.hack_starts_at), hack_ends_at: toLocalInput(e.hack_ends_at), baseline_repo_urls: (e.baseline_repo_urls ?? []).join("\n") });
  }, [full.data, form]);
  if (!form) return <Loading />;
  const set = (key: string) => (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value });
  const toggle = (key: string) => (value: boolean) => setForm({ ...form, [key]: value });
  const num = (key: string) => Number(form[key]);
  const submit = () =>
    save.mutate({
      name: form.name,
      tagline: form.tagline || null,
      description: form.description || null,
      external_url: form.external_url || null,
      venue: form.venue || null,
      hack_starts_at: fromLocalInput(form.hack_starts_at),
      hack_ends_at: fromLocalInput(form.hack_ends_at),
      team_min_size: num("team_min_size"),
      team_max_size: num("team_max_size"),
      lock_teams_on_live: form.lock_teams_on_live,
      lock_ps_on_live: form.lock_ps_on_live,
      require_allowlist: form.require_allowlist,
      help_quota: num("help_quota"),
      help_cooldown_minutes: num("help_cooldown_minutes"),
      help_escalate_minutes: num("help_escalate_minutes"),
      timeline_interval_minutes: num("timeline_interval_minutes"),
      freeze_grace_seconds: num("freeze_grace_seconds"),
      auto_freeze: form.auto_freeze,
      leaderboard_enabled: form.leaderboard_enabled,
      public_leaderboard: form.public_leaderboard,
      share_judge_feedback: form.share_judge_feedback,
      share_ai_report: form.share_ai_report,
      show_repo_health: form.show_repo_health,
      judges_see_ai_scores: form.judges_see_ai_scores,
      eval_depth: form.eval_depth,
      checkpoint_evals: form.checkpoint_evals,
      checkpoint_interval_minutes: num("checkpoint_interval_minutes"),
      baseline_repo_urls: String(form.baseline_repo_urls || "").split(/\s+/).filter(Boolean),
    });
  return (
    <Page>
      <PageHead title="Event settings" sub={`Join page: /board/${event.slug} for the projector · ${when(event.hack_starts_at)} to ${when(event.hack_ends_at)}`}>
        <PhaseControl event={event} />
      </PageHead>
      <div className="stack gap-16" style={{ maxWidth: 1080 }}>
        <Card>
          <CardHead title="Event" />
          <div className="card-body stack">
            <div className="grid cols-2">
              <Field label="Name"><Input value={form.name} onChange={set("name")} /></Field>
              <Field label="Tagline"><Input value={form.tagline ?? ""} onChange={set("tagline")} /></Field>
              <Field label="Venue"><Input value={form.venue ?? ""} onChange={set("venue")} /></Field>
              <Field label="Event page (for example on Unstop)"><Input value={form.external_url ?? ""} onChange={set("external_url")} /></Field>
              <Field label="Hacking starts"><Input type="datetime-local" value={form.hack_starts_at} onChange={set("hack_starts_at")} /></Field>
              <Field label="Submissions close" hint="Repositories are snapshotted at this instant"><Input type="datetime-local" value={form.hack_ends_at} onChange={set("hack_ends_at")} /></Field>
            </div>
            <Field label="About" hint="Markdown"><Textarea value={form.description ?? ""} onChange={set("description")} rows={3} /></Field>
          </div>
        </Card>
        <Card>
          <CardHead title="Teams" />
          <div className="card-body grid cols-3">
            <Field label="Minimum size"><Input type="number" min={1} value={form.team_min_size} onChange={set("team_min_size")} /></Field>
            <Field label="Maximum size"><Input type="number" min={1} value={form.team_max_size} onChange={set("team_max_size")} /></Field>
            <div className="stack">
              <Switch checked={form.lock_teams_on_live} onChange={toggle("lock_teams_on_live")} label="Lock teams when hacking starts" />
              <Switch checked={form.lock_ps_on_live} onChange={toggle("lock_ps_on_live")} label="Lock problem statements when hacking starts" />
              <Switch checked={form.require_allowlist} onChange={toggle("require_allowlist")} label="Only registered emails can join" />
            </div>
          </div>
        </Card>
        <Card>
          <CardHead title="Live operations" />
          <div className="card-body grid cols-3">
            <Field label="Help requests per team"><Input type="number" min={0} value={form.help_quota} onChange={set("help_quota")} /></Field>
            <Field label="Cooldown between requests (min)"><Input type="number" min={0} value={form.help_cooldown_minutes} onChange={set("help_cooldown_minutes")} /></Field>
            <Field label="Re-alert unclaimed requests after (min)"><Input type="number" min={1} value={form.help_escalate_minutes} onChange={set("help_escalate_minutes")} /></Field>
            <Field label="Progress update interval (min)" hint="0 turns hourly updates off"><Input type="number" min={0} value={form.timeline_interval_minutes} onChange={set("timeline_interval_minutes")} /></Field>
            <Field label="Grace after the deadline (s)" hint="Absorbs a slow final push"><Input type="number" min={0} max={900} value={form.freeze_grace_seconds} onChange={set("freeze_grace_seconds")} /></Field>
            <div className="stack"><Switch checked={form.auto_freeze} onChange={toggle("auto_freeze")} label="Close submissions automatically at the deadline" /></div>
          </div>
        </Card>
        <Card>
          <CardHead title="Evaluation" meta={event.eval_model ? `pinned to ${event.eval_model}` : undefined} />
          <div className="card-body grid cols-3">
            <Field label="Depth" hint="Deeper reads more files and samples the model more often">
              <Select value={form.eval_depth} onChange={set("eval_depth")} disabled={!!event.eval_model_digest}>
                <option value="quick">Quick · 6 files, 1 sample</option>
                <option value="standard">Standard · 10 files, 3 samples</option>
                <option value="deep">Deep · 16 files, 5 samples</option>
              </Select>
            </Field>
            <Field label="Checkpoint every (min)" hint="Warms the cache so final runs are fast"><Input type="number" min={10} value={form.checkpoint_interval_minutes} onChange={set("checkpoint_interval_minutes")} /></Field>
            <div className="stack"><Switch checked={form.checkpoint_evals} onChange={toggle("checkpoint_evals")} label="Run checkpoint evaluations during the event" /></div>
            <div style={{ gridColumn: "1 / -1" }}>
              <Field label="Starter or template repositories" hint="One URL per line. Code from these is ignored by the similarity check"><Textarea className="mono" rows={2} value={form.baseline_repo_urls} onChange={set("baseline_repo_urls")} /></Field>
            </div>
          </div>
        </Card>
        <Card>
          <CardHead title="Visibility" />
          <div className="card-body grid cols-2">
            <Switch checked={form.leaderboard_enabled} onChange={toggle("leaderboard_enabled")} label="Teams can see published round results before the final results" />
            <Switch checked={form.public_leaderboard} onChange={toggle("public_leaderboard")} label="Public projector board" />
            <Switch checked={form.show_repo_health} onChange={toggle("show_repo_health")} label="Show teams their repository health checks" />
            <Switch checked={form.judges_see_ai_scores} onChange={toggle("judges_see_ai_scores")} label="Judges see AI scores (not recommended)" />
            <Switch checked={form.share_judge_feedback} onChange={toggle("share_judge_feedback")} label="Share judge comments with teams after results" />
            <Switch checked={form.share_ai_report} onChange={toggle("share_ai_report")} label="Share the code evaluation report with teams after results" />
          </div>
        </Card>
        <div className="row end"><Button variant="primary" size="lg" loading={save.isPending} onClick={submit}>Save settings</Button></div>
      </div>
    </Page>
  );
}
