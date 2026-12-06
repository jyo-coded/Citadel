import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, ArrowRight, CheckCircle2, GitBranch, Hand, Send, Users } from "lucide-react";
import { useAction, useApi } from "@/api";
import { Page, apiBase, useEventCtx } from "@/components/Shell";
import { Badge, Button, Card, CardHead, ConfirmButton, Desk, Dialog, Empty, ErrorState, Field, ICON, Input, Loading, Markdown, Notice, PageHead, Select, Textarea } from "@/components/ui";
import { ago, clock, plural, score } from "@/lib/format";

interface AssignmentRow {
  id: string;
  team_id: string;
  team_name: string;
  desk: string | null;
  problem: string | null;
  status: "pending" | "submitted" | "recused";
  slot_start: string | null;
  slot_end: string | null;
  panel: string | null;
  location: string | null;
  submitted_at: string | null;
}

interface JudgeRound {
  round_id: string;
  name: string;
  status: string;
  closes_at: string | null;
  assignments: AssignmentRow[];
}

export function JudgeHome() {
  const { event } = useEventCtx();
  const navigate = useNavigate();
  const { data, error, isLoading } = useApi<{ rounds: JudgeRound[] }>(`${apiBase(event.id)}/judge/assignments`);
  const [conflictOpen, setConflictOpen] = useState(false);
  if (isLoading) return <Loading />;
  if (error) return <Page><ErrorState error={error} /></Page>;
  const rounds = data?.rounds ?? [];
  return (
    <Page>
      <PageHead title="My assignments" sub="Score each team on the rubric after its presentation">
        <Button variant="secondary" icon={<Hand {...ICON} />} onClick={() => setConflictOpen(true)}>Declare a conflict</Button>
      </PageHead>
      {rounds.length === 0 ? (
        <Card><Empty title="No assignments yet">Organizers assign teams to judges before each round opens</Empty></Card>
      ) : (
        rounds.map((round) => {
          const done = round.assignments.filter((a) => a.status === "submitted").length;
          return (
            <Card key={round.round_id}>
              <CardHead title={round.name} meta={`${done} of ${plural(round.assignments.filter((a) => a.status !== "recused").length, "team")} scored`}>
                <Badge tone={round.status === "open" ? "accent" : undefined}>{round.status === "open" ? "scoring open" : round.status}</Badge>
              </CardHead>
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th style={{ width: 80 }}>Time</th>
                      <th>Team</th>
                      <th>Desk</th>
                      <th>Problem</th>
                      <th>Status</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {round.assignments.map((a) => (
                      <tr key={a.id} className="clickable" onClick={() => navigate(a.id)}>
                        <td className="mono num">{a.slot_start ? clock(a.slot_start) : "—"}</td>
                        <td style={{ fontWeight: 500 }}>{a.team_name}</td>
                        <td>{a.panel ? <span className="small muted">{a.panel}{a.location ? ` · ${a.location}` : ""}</span> : <Desk value={a.desk} />}</td>
                        <td className="dim truncate" style={{ maxWidth: 320 }}>{a.problem ?? "—"}</td>
                        <td>
                          {a.status === "submitted" ? <Badge tone="ok"><CheckCircle2 size={12} strokeWidth={1.5} /> scored</Badge> : a.status === "recused" ? <Badge>recused</Badge> : <Badge tone="warn">to score</Badge>}
                        </td>
                        <td className="right"><ArrowRight {...ICON} className="muted" /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          );
        })
      )}
      <ConflictDialog open={conflictOpen} onClose={() => setConflictOpen(false)} />
    </Page>
  );
}

function ConflictDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { event } = useEventCtx();
  const teams = useApi<{ teams: { id: string; name: string; conflict: boolean }[] }>(open ? `${apiBase(event.id)}/judge/teams` : null);
  const [teamId, setTeamId] = useState("");
  const [reason, setReason] = useState("");
  const declare = useAction<{ team_id: string; reason: string }>("post", `${apiBase(event.id)}/judge/conflicts`, { invalidate: ["/judge/"], success: "Conflict recorded. You will not be assigned this team" });
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="Declare a conflict of interest"
      sub="Friends, relatives, classmates you mentor, or anyone you cannot judge fairly"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={!teamId || reason.trim().length < 5} loading={declare.isPending} onClick={() => declare.mutate({ team_id: teamId, reason }, { onSuccess: onClose })}>Record conflict</Button>
        </>
      }
    >
      <Field label="Team">
        <Select value={teamId} onChange={(e) => setTeamId(e.target.value)}>
          <option value="">Choose a team</option>
          {(teams.data?.teams ?? []).map((t) => (
            <option key={t.id} value={t.id} disabled={t.conflict}>{t.name}{t.conflict ? " (declared)" : ""}</option>
          ))}
        </Select>
      </Field>
      <Field label="Reason" hint="Visible to organizers only">
        <Input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} />
      </Field>
    </Dialog>
  );
}

interface Detail {
  assignment: { id: string; status: string; overall_comment: string | null; slot_start: string | null; submitted_at: string | null };
  round: { id: string; name: string; status: string; closes_at: string | null };
  team: { id: string; name: string; desk: string | null; repo_url: string | null; members: string[] };
  problem: { code: string; title: string; description: string; features: string[] } | null;
  updates: { title: string; body: string; created_at: string; commit_count: number }[];
  rubric: { name: string; scale_min: number; scale_max: number; criteria: { id: string; key: string; title: string; description: string; weight: number; anchors: string[] }[] };
  scores: Record<string, { score: number; comment: string | null }>;
  ai_score: number | null;
}

export function ScorePage() {
  const { event } = useEventCtx();
  const { assignmentId } = useParams();
  const navigate = useNavigate();
  const base = apiBase(event.id);
  const { data, error, isLoading } = useApi<Detail>(`${base}/judge/assignments/${assignmentId}`);
  const [values, setValues] = useState<Record<string, number | null>>({});
  const [comments, setComments] = useState<Record<string, string>>({});
  const [overall, setOverall] = useState("");
  const save = useAction<{ scores: { criterion_id: string; score: number | null; comment: string }[]; overall_comment: string; submit: boolean }>("put", `${base}/judge/assignments/${assignmentId}/scores`, { invalidate: ["/judge/assignments"] });
  const recuse = useAction<{ reason: string }>("post", `${base}/judge/assignments/${assignmentId}/recuse`, { invalidate: ["/judge/assignments"], success: "Recused; organizers will reassign this team" });

  useEffect(() => {
    if (!data) return;
    const v: Record<string, number | null> = {};
    const c: Record<string, string> = {};
    for (const crit of data.rubric.criteria) {
      v[crit.id] = data.scores[crit.id]?.score ?? null;
      c[crit.id] = data.scores[crit.id]?.comment ?? "";
    }
    setValues(v);
    setComments(c);
    setOverall(data.assignment.overall_comment ?? "");
  }, [data]);

  const total = useMemo(() => {
    if (!data) return null;
    const { scale_min, scale_max, criteria } = data.rubric;
    if (criteria.some((c) => values[c.id] === null || values[c.id] === undefined)) return null;
    const weight = criteria.reduce((a, c) => a + c.weight, 0) || 1;
    return criteria.reduce((a, c) => a + (c.weight * 100 * ((values[c.id] as number) - scale_min)) / (scale_max - scale_min || 1), 0) / weight;
  }, [data, values]);

  if (isLoading) return <Loading />;
  if (error || !data) return <Page><ErrorState error={error} /></Page>;
  const open = data.round.status === "open" && data.assignment.status !== "recused";
  const steps = Array.from({ length: (data.rubric.scale_max - data.rubric.scale_min) * 2 + 1 }, (_, i) => data.rubric.scale_min + i / 2);
  const payload = (submit: boolean) => ({
    scores: data.rubric.criteria.map((c) => ({ criterion_id: c.id, score: values[c.id] ?? null, comment: comments[c.id] ?? "" })),
    overall_comment: overall,
    submit,
  });
  const complete = data.rubric.criteria.every((c) => values[c.id] !== null && values[c.id] !== undefined);
  return (
    <Page>
      <Link to=".." relative="path" className="btn btn-ghost btn-sm" style={{ marginBottom: 12 }}><ArrowLeft {...ICON} /> Assignments</Link>
      <PageHead
        title={<span className="row gap-12">{data.team.name}<Desk value={data.team.desk} /></span>}
        sub={`${data.round.name}${data.assignment.slot_start ? ` · ${clock(data.assignment.slot_start)}` : ""}`}
      >
        {data.assignment.status === "submitted" ? <Badge tone="ok">submitted {ago(data.assignment.submitted_at)}</Badge> : null}
      </PageHead>
      {!open ? <div style={{ marginBottom: 16 }}><Notice>{data.assignment.status === "recused" ? "You recused yourself from this team." : "Scoring is closed for this round."}</Notice></div> : null}
      <div className="split">
        <Card>
          <CardHead title={data.rubric.name} meta={`scale ${data.rubric.scale_min} to ${data.rubric.scale_max}`} />
          {data.rubric.criteria.map((c) => (
            <div key={c.id} className="criterion">
              <div className="row between top">
                <div className="stack tight">
                  <span style={{ fontWeight: 500 }}>{c.title}</span>
                  <span className="small muted">{c.description} · weight {c.weight}%</span>
                </div>
                <span className="clock" style={{ fontSize: 24 }}>{values[c.id] ?? "—"}</span>
              </div>
              <input
                type="range"
                min={data.rubric.scale_min}
                max={data.rubric.scale_max}
                step={0.5}
                disabled={!open}
                value={values[c.id] ?? data.rubric.scale_min}
                onChange={(e) => setValues({ ...values, [c.id]: Number(e.target.value) })}
                style={{ width: "100%", accentColor: "var(--accent)" }}
                aria-label={c.title}
              />
              <div className="row between small muted mono">
                {steps.filter((s) => Number.isInteger(s)).map((s) => <span key={s}>{s}</span>)}
              </div>
              {c.anchors.length ? <div className="stack tight small secondary">{c.anchors.map((a, i) => <span key={i}>{a}</span>)}</div> : null}
              <Input className="input-sm" placeholder="Comment for the team (optional)" value={comments[c.id] ?? ""} disabled={!open} onChange={(e) => setComments({ ...comments, [c.id]: e.target.value })} maxLength={1000} />
            </div>
          ))}
          <div className="card-body stack" style={{ borderTop: "1px solid var(--line)" }}>
            <Field label="Overall feedback" hint="Shared with the team after results are published, without your name">
              <Textarea value={overall} disabled={!open} onChange={(e) => setOverall(e.target.value)} rows={3} maxLength={3000} />
            </Field>
            <div className="row between wrap">
              <span className="secondary">Weighted total <span className="mono num" style={{ color: "var(--text)" }}>{total === null ? "—" : total.toFixed(1)}</span> / 100</span>
              {open ? (
                <div className="row">
                  {data.assignment.status !== "submitted" ? <Button variant="secondary" loading={save.isPending && !save.variables?.submit} onClick={() => save.mutate(payload(false))}>Save draft</Button> : null}
                  <Button variant="primary" icon={<Send {...ICON} />} disabled={!complete} loading={save.isPending && !!save.variables?.submit} onClick={() => save.mutate(payload(true), { onSuccess: () => navigate("..", { relative: "path" }) })}>
                    {data.assignment.status === "submitted" ? "Update scores" : "Submit scores"}
                  </Button>
                </div>
              ) : null}
            </div>
          </div>
        </Card>
        <div className="stack gap-16">
          <Card>
            <CardHead title="Team" />
            <div className="card-body stack">
              <span className="row secondary"><Users {...ICON} /> {data.team.members.join(", ")}</span>
              {data.team.repo_url ? <a className="row mono small" href={data.team.repo_url} target="_blank" rel="noreferrer noopener"><GitBranch {...ICON} /> {data.team.repo_url.replace("https://", "")}</a> : null}
              {data.ai_score !== null ? <span className="secondary">Code evaluation score <span className="mono">{score(data.ai_score)}</span></span> : null}
            </div>
          </Card>
          {data.problem ? (
            <Card>
              <CardHead title={`${data.problem.code} · ${data.problem.title}`} />
              <div className="card-body stack">
                <Markdown>{data.problem.description}</Markdown>
                {data.problem.features.length ? <div className="stack tight">{data.problem.features.map((f) => <span key={f} className="small secondary">· {f}</span>)}</div> : null}
              </div>
            </Card>
          ) : null}
          <Card>
            <CardHead title="Progress updates" meta={plural(data.updates.length, "update")} />
            <div className="list">
              {data.updates.slice(0, 6).map((u, i) => (
                <div key={i} className="list-item" style={{ alignItems: "flex-start" }}>
                  <div className="stack tight grow">
                    <span>{u.title}</span>
                    <span className="small muted">{ago(u.created_at)} · {plural(u.commit_count, "commit")}</span>
                  </div>
                </div>
              ))}
              {data.updates.length === 0 ? <Empty title="No updates posted" /> : null}
            </div>
          </Card>
          {open && data.assignment.status !== "submitted" ? (
            <ConfirmButton variant="ghost" icon={<Hand {...ICON} />} title="Recuse yourself from this team?" body="Organizers will reassign the team to another judge." reason={{ label: "Reason", required: true }} confirmLabel="Recuse" onConfirm={(reason) => recuse.mutateAsync({ reason })}>
              Recuse from this team
            </ConfirmButton>
          ) : null}
        </div>
      </div>
    </Page>
  );
}
