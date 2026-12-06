import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { ArrowLeft, Cpu, ExternalLink, Play, Plus, RefreshCw, Shuffle, Trash2 } from "lucide-react";
import { useAction, useApi } from "@/api";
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
  Drawer,
  Empty,
  ErrorState,
  Field,
  ICON,
  Input,
  Loading,
  Notice,
  PageHead,
  Segmented,
  Select,
  Sha,
  Stat,
  Tabs,
  Textarea,
} from "@/components/ui";
import { ago, clock, fromLocalInput, plural, score, toLocalInput, when } from "@/lib/format";
import type { Flag, Round, Rubric, Standings } from "@/types";
import { StandingsTable } from "@/pages/shared";
import { FlagCard, PhaseControl, useTeams } from "@/pages/org/live";

// ------------------------------------------------------------------------------------------ evaluations

interface EvalRow {
  id: string;
  team_id: string;
  team_name: string | null;
  kind: "checkpoint" | "final";
  sha: string;
  status: string;
  score: number | null;
  effective_score: number | null;
  model: string | null;
  error: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  llm_calls: number;
  head_sha: string | null;
  criteria: Record<string, number | null>;
}

export function EvaluationsPage() {
  const { event } = useEventCtx();
  const api = apiBase(event.id);
  const [params, setParams] = useSearchParams();
  const { data, error, isLoading } = useApi<{ evaluations: EvalRow[]; stats: Record<string, number>; pinned_model: string | null; pinned_digest: string | null }>(`${api}/org/evaluations`, { refetchInterval: 20_000 });
  const run = useAction<{ kind: string; team_ids?: string[] }, { queued: number }>("post", `${api}/org/evaluations/run`, { invalidate: ["/org/evaluations"], success: (r) => `${plural(r.queued, "evaluation")} queued` });
  const resetPin = useAction("post", `${api}/org/evaluations/reset-pin`, { invalidate: ["/org/evaluations", "/org/overview"], success: "Model pin cleared" });
  const selectedTeam = params.get("team");
  const selected = data?.evaluations.find((e) => e.team_id === selectedTeam) ?? null;
  if (isLoading) return <Loading />;
  if (error || !data) return <Page><ErrorState error={error} /></Page>;
  const rows = data.evaluations;
  const keys = rows[0] ? Object.keys(rows[0].criteria) : [];
  const closed = event.status === "submission_closed" || event.status === "results_published";
  const finals = rows.filter((r) => r.kind === "final");
  const review = finals.filter((r) => r.status === "needs_review").length;
  return (
    <Page>
      <PageHead title="AI evaluation" sub={data.pinned_model ? `Final scores pinned to ${data.pinned_model} (${data.pinned_digest?.slice(0, 12)}) for fairness` : "The model is pinned when the first final evaluation starts"}>
        {data.pinned_digest && !finals.some((f) => f.status === "succeeded" || f.status === "needs_review") ? (
          <ConfirmButton variant="ghost" title="Clear the model pin?" body="Use this if you switched evaluator laptops or models before any final evaluation finished." onConfirm={() => resetPin.mutateAsync(undefined)}>Reset model pin</ConfirmButton>
        ) : null}
        {!closed ? (
          <Button variant="secondary" icon={<Play {...ICON} />} loading={run.isPending} onClick={() => run.mutate({ kind: "checkpoint" })}>Run checkpoint for all</Button>
        ) : (
          <ConfirmButton variant="primary" icon={<RefreshCw {...ICON} />} title="Queue final evaluations?" body="Teams that already have a pending evaluation for their submission are skipped. Completed evaluations are kept until the new ones finish." confirmLabel="Queue" onConfirm={() => run.mutateAsync({ kind: "final" })}>
            Re-run final evaluations
          </ConfirmButton>
        )}
      </PageHead>
      <div className="grid cols-4 keep" style={{ marginBottom: 16 }}>
        <Stat label="Final evaluations done" value={finals.filter((f) => f.status === "succeeded" || f.status === "needs_review").length} delta={`of ${finals.length}`} />
        <Stat label="Waiting for review" value={review} tone={review ? "warn" : undefined} delta="model disagreement or injection attempt" />
        <Stat label="Queued or running" value={(data.stats["final.queued"] ?? 0) + (data.stats["final.running"] ?? 0) + (data.stats["checkpoint.queued"] ?? 0) + (data.stats["checkpoint.running"] ?? 0)} />
        <Stat label="Failed" value={(data.stats["final.failed"] ?? 0) + (data.stats["checkpoint.failed"] ?? 0)} delta="retry from Workers and jobs" />
      </div>
      <Card>
        {rows.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Team</th>
                  <th>Kind</th>
                  <th>Commit</th>
                  <th>Status</th>
                  {keys.map((k) => <th key={k} className="num">{k.replace(/_/g, " ")}</th>)}
                  <th className="num">Score</th>
                </tr>
              </thead>
              <tbody>
                {[...rows].sort((a, b) => (b.effective_score ?? -1) - (a.effective_score ?? -1)).map((r) => (
                  <tr key={r.id} className={`clickable ${r.team_id === selectedTeam ? "selected" : ""}`} onClick={() => setParams({ team: r.team_id })}>
                    <td style={{ fontWeight: 500 }}>{r.team_name}</td>
                    <td className="dim">{r.kind}</td>
                    <td>
                      <span className="row gap-4">
                        <Sha value={r.sha} />
                        {r.kind === "checkpoint" && r.head_sha && r.head_sha !== r.sha ? <span className="small muted" title="The team has pushed since this checkpoint">older</span> : null}
                      </span>
                    </td>
                    <td><EvalStatus status={r.status} /></td>
                    {keys.map((k) => <td key={k} className="num mono dim">{score(r.criteria[k], 0)}</td>)}
                    <td className="num mono">{score(r.effective_score)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <Empty icon={<Cpu size={20} strokeWidth={1.5} />} title="No evaluations yet">Checkpoint evaluations run during the event when teams push; final evaluations start when submissions close</Empty>}
      </Card>
      {selected ? <EvaluationDrawer id={selected.id} onClose={() => setParams({})} /> : null}
    </Page>
  );
}

function EvalStatus({ status }: { status: string }) {
  const tone = status === "succeeded" ? "ok" : status === "needs_review" ? "warn" : status === "failed" ? "danger" : status === "running" ? "accent" : undefined;
  return <Badge tone={tone}>{status.replace("_", " ")}</Badge>;
}

interface EvalDetail {
  id: string;
  team_name: string;
  repo_url: string | null;
  kind: string;
  sha: string;
  status: string;
  score: number | null;
  effective_score: number | null;
  model: string | null;
  model_digest: string | null;
  depth: string;
  pipeline_version: string;
  duration_ms: number | null;
  llm_calls: number;
  tokens_in: number;
  tokens_out: number;
  error: string | null;
  criteria: Record<string, { title: string; method: string; weight: number; effective_weight: number; score: number | null; detail: string | null; needs_review: boolean; overridden?: boolean; original_score?: number | null; override_reason?: string }>;
  features: { title: string; status: string; weight: number; reason: string; samples: string[]; evidence: { path: string; start_line: number; end_line: number }[] }[];
  llm: { summaries?: { path: string; purpose: string; key_elements: string[] }[]; criteria?: Record<string, { level: number; samples: number[]; spread: number; justification: string; evidence: string[]; capped: boolean }>; model?: { name: string; parameters: string; quantization: string } };
  signals: any;
  flags: { kind: string; severity: string; title: string }[];
  overrides: { criterion_key: string; original_score: number | null; new_score: number; reason: string; by: string | null; at: string }[];
}

function EvaluationDrawer({ id, onClose }: { id: string; onClose: () => void }) {
  const { event } = useEventCtx();
  const api = apiBase(event.id);
  const { data, error, isLoading } = useApi<EvalDetail>(`${api}/org/evaluations/${id}`);
  const [tab, setTab] = useState<"criteria" | "features" | "security" | "code">("criteria");
  const [override, setOverride] = useState<string | null>(null);
  const review = useAction<{ note: string }>("post", `${api}/org/evaluations/${id}/review`, { invalidate: ["/org/evaluations"], success: "Marked as reviewed" });
  const blob = (path: string, start?: number, end?: number) => (data?.repo_url ? `${data.repo_url}/blob/${data.sha}/${path}${start ? `#L${start}${end && end !== start ? `-L${end}` : ""}` : ""}` : undefined);
  return (
    <Drawer
      open
      onClose={onClose}
      title={data ? <><h2 className="truncate">{data.team_name}</h2><EvalStatus status={data.status} /></> : <h2>Evaluation</h2>}
      actions={data?.status === "needs_review" ? <ConfirmButton size="sm" variant="primary" title="Mark this evaluation as reviewed?" body="Confirm you checked the flagged criteria. Override any score you disagree with first." reason={{ label: "Note", required: false }} onConfirm={(note) => review.mutateAsync({ note })}>Mark reviewed</ConfirmButton> : null}
    >
      {isLoading ? <Loading /> : error || !data ? <ErrorState error={error} /> : (
        <div className="stack loose">
          <div className="row between wrap">
            <div className="stack tight">
              <span className="clock">{score(data.effective_score)}</span>
              <span className="small muted">
                {data.kind} · <Sha value={data.sha} /> · {data.model ?? "no model"} · {data.depth} depth · {data.llm_calls} calls · {data.duration_ms ? `${(data.duration_ms / 1000).toFixed(0)} s` : "—"}
              </span>
            </div>
            {data.repo_url ? <a className="btn btn-secondary btn-sm" href={`${data.repo_url}/tree/${data.sha}`} target="_blank" rel="noreferrer noopener"><ExternalLink {...ICON} /> Code at this commit</a> : null}
          </div>
          {data.error ? <Notice tone="danger">{data.error}</Notice> : null}
          {data.flags.length ? data.flags.map((f, i) => <Notice key={i} tone={f.severity === "critical" ? "danger" : "warn"}>{f.title}</Notice>) : null}
          <Tabs value={tab} onChange={setTab} tabs={[{ value: "criteria", label: "Criteria" }, { value: "features", label: `Features · ${data.features.length}` }, { value: "security", label: `Security · ${data.signals?.security?.findings_total ?? 0}` }, { value: "code", label: "Code understanding" }]} />
          {tab === "criteria" ? (
            <Card>
              {Object.entries(data.criteria).map(([key, c]) => {
                const llm = data.llm.criteria?.[key];
                return (
                  <div key={key} className="criterion">
                    <div className="row between top">
                      <div className="stack tight">
                        <span className="row wrap">
                          <span style={{ fontWeight: 500 }}>{c.title}</span>
                          <span className="small muted">{c.method} · {c.effective_weight}%</span>
                          {c.needs_review ? <Badge tone="warn">models disagree</Badge> : null}
                          {c.overridden ? <Badge tone="accent">overridden from {score(c.original_score ?? null, 0)}</Badge> : null}
                        </span>
                        {c.detail ? <span className="small secondary">{c.detail}</span> : null}
                      </div>
                      <div className="row">
                        <span className="mono num" style={{ fontSize: 20 }}>{score(c.score, 0)}</span>
                        <Button size="sm" variant="ghost" onClick={() => setOverride(key)}>Override</Button>
                      </div>
                    </div>
                    <Bar value={c.score ?? 0} tone="accent" />
                    {llm ? (
                      <div className="row wrap small muted">
                        <span>samples</span>
                        {llm.samples.map((level, i) => (
                          <span key={i} className="levels" title={`level ${level}`}>
                            {[0, 1, 2, 3].map((n) => <i key={n} className={n < level ? "on" : ""} />)}
                          </span>
                        ))}
                        <span>median level {llm.level} of 4{llm.capped ? " · capped: no valid file cited" : ""}</span>
                        {llm.evidence.map((p) => <a key={p} className="mono" href={blob(p)} target="_blank" rel="noreferrer noopener">{p}</a>)}
                      </div>
                    ) : null}
                    {c.override_reason ? <span className="small secondary">Override reason: {c.override_reason}</span> : null}
                  </div>
                );
              })}
            </Card>
          ) : null}
          {tab === "features" ? (
            <div className="stack">
              {data.features.map((f) => (
                <div key={f.title} className="card card-pad stack">
                  <div className="row between top">
                    <span className="row wrap"><Badge tone={f.status === "implemented" ? "ok" : f.status === "partial" ? "warn" : undefined}>{f.status}</Badge><span style={{ fontWeight: 500 }}>{f.title}</span><span className="small muted">weight {f.weight}</span></span>
                    {f.samples.length > 1 ? <span className="small muted">samples {f.samples.join(", ")}</span> : null}
                  </div>
                  <span className="small secondary">{f.reason}</span>
                  {f.evidence.map((e, i) => (
                    <div key={i} className="code">
                      <div className="code-head">
                        <span className="mono">{e.path}:{e.start_line}-{e.end_line}</span>
                        <a href={blob(e.path, e.start_line, e.end_line)} target="_blank" rel="noreferrer noopener" className="small">Open on GitHub</a>
                      </div>
                    </div>
                  ))}
                </div>
              ))}
              {data.features.length === 0 ? <Empty title="No required features for this team's problem statement" /> : null}
            </div>
          ) : null}
          {tab === "security" ? <SecurityTab signals={data.signals} blob={blob} /> : null}
          {tab === "code" ? (
            <div className="stack">
              <Card>
                <CardHead title="Measured" />
                <div className="card-body">
                  <dl className="kv">
                    <dt>Languages</dt><dd>{Object.entries(data.signals?.inventory?.languages ?? {}).map(([k, v]) => `${k} ${v}`).join(" · ") || "—"}</dd>
                    <dt>Frameworks</dt><dd>{(data.signals?.inventory?.frameworks ?? []).join(", ") || "—"}</dd>
                    <dt>Tests</dt><dd>{data.signals?.inventory?.test_files ?? 0} files</dd>
                    <dt>Quality</dt><dd>{Object.entries(data.signals?.quality?.components ?? {}).map(([k, v]) => `${k.replace("_", " ")} ${Math.round(v as number)}`).join(" · ") || data.signals?.quality?.note}</dd>
                    <dt>Duplication</dt><dd>{data.signals?.quality?.metrics?.duplication_ratio !== undefined ? `${Math.round(data.signals.quality.metrics.duplication_ratio * 100)}%` : "—"}</dd>
                    <dt>Missing paths</dt><dd>{(data.signals?.required_paths?.missing ?? []).join(", ") || "none"}</dd>
                  </dl>
                </div>
              </Card>
              <Card>
                <CardHead title="What the model read" meta={data.llm.model ? `${data.llm.model.name} · ${data.llm.model.parameters}` : undefined} />
                <div className="list">
                  {(data.llm.summaries ?? []).map((s) => (
                    <div key={s.path} className="list-item" style={{ alignItems: "flex-start" }}>
                      <div className="grow stack tight">
                        <a className="mono small" href={blob(s.path)} target="_blank" rel="noreferrer noopener">{s.path}</a>
                        <span>{s.purpose}</span>
                        {s.key_elements.length ? <span className="small muted">{s.key_elements.join(" · ")}</span> : null}
                      </div>
                    </div>
                  ))}
                  {!data.llm.summaries?.length ? <Empty title="No files were summarized" /> : null}
                </div>
              </Card>
            </div>
          ) : null}
          {data.overrides.length ? (
            <Card>
              <CardHead title="Override history" />
              <div className="list">
                {data.overrides.map((o, i) => (
                  <div key={i} className="list-item" style={{ alignItems: "flex-start" }}>
                    <div className="grow stack tight">
                      <span>{o.criterion_key.replace(/_/g, " ")}: <span className="mono">{score(o.original_score, 0)} → {score(o.new_score, 0)}</span></span>
                      <span className="small secondary">{o.reason}</span>
                    </div>
                    <span className="small muted">{o.by} · {ago(o.at)}</span>
                  </div>
                ))}
              </div>
            </Card>
          ) : null}
        </div>
      )}
      {override && data ? <OverrideDialog evaluationId={id} criterionKey={override} title={data.criteria[override].title} current={data.criteria[override].score} onClose={() => setOverride(null)} /> : null}
    </Drawer>
  );
}

function SecurityTab({ signals, blob }: { signals: any; blob: (p: string, s?: number, e?: number) => string | undefined }) {
  const security = signals?.security ?? {};
  const findings: any[] = security.findings ?? [];
  return (
    <div className="stack">
      <div className="row wrap small secondary">
        {["critical", "high", "medium", "low"].map((s) => <span key={s}>{s} <span className="mono">{security.counts?.[s] ?? 0}</span></span>)}
        <span>· bonus +{security.bonus ?? 0} for {plural((security.positives ?? []).length, "good practice")}</span>
      </div>
      <Card>
        {findings.length ? findings.map((f, i) => (
          <div key={i} className="finding">
            <Badge tone={f.severity === "critical" || f.severity === "high" ? "danger" : f.severity === "medium" ? "warn" : undefined}>{f.severity}</Badge>
            <div className="stack tight" style={{ minWidth: 0 }}>
              <span>{f.title} <span className="small muted">· {f.owasp}</span></span>
              <a className="mono small truncate" href={blob(f.path, f.line ?? undefined)} target="_blank" rel="noreferrer noopener">{f.path}{f.line ? `:${f.line}` : ""}</a>
              {f.snippet ? <code className="small muted truncate">{f.snippet}</code> : null}
            </div>
          </div>
        )) : <Empty title="No security findings" />}
      </Card>
      {(security.positives ?? []).length ? (
        <Card>
          <CardHead title="Secure practices found" />
          <div className="list">{security.positives.map((p: any) => <div key={p.practice} className="list-item"><span className="grow">{p.practice}</span><span className="small mono muted">+{p.points}</span></div>)}</div>
        </Card>
      ) : null}
    </div>
  );
}

function OverrideDialog({ evaluationId, criterionKey, title, current, onClose }: { evaluationId: string; criterionKey: string; title: string; current: number | null; onClose: () => void }) {
  const { event } = useEventCtx();
  const [value, setValue] = useState(current !== null ? String(Math.round(current)) : "");
  const [reason, setReason] = useState("");
  const save = useAction<{ criterion_key: string; score: number; reason: string }>("post", `${apiBase(event.id)}/org/evaluations/${evaluationId}/override`, { invalidate: ["/org/evaluations", "/org/teams"], success: "Override saved" });
  return (
    <Dialog
      open
      onClose={onClose}
      title={`Override: ${title}`}
      sub={`Current score ${score(current, 0)}. The original stays visible in the history and audit log.`}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" loading={save.isPending} disabled={value === "" || reason.trim().length < 10} onClick={() => save.mutate({ criterion_key: criterionKey, score: Number(value), reason }, { onSuccess: onClose })}>Save override</Button>
        </>
      }
    >
      <Field label="New score (0 to 100)"><Input type="number" min={0} max={100} value={value} onChange={(e) => setValue(e.target.value)} /></Field>
      <Field label="Reason" hint="At least 10 characters"><Textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={3} /></Field>
    </Dialog>
  );
}

// ------------------------------------------------------------------------------------------ integrity

export function IntegrityPage() {
  const { event } = useEventCtx();
  const api = apiBase(event.id);
  const [status, setStatus] = useState<"open" | "dismissed" | "confirmed">("open");
  const { data, error, isLoading } = useApi<{ flags: Flag[] }>(`${api}/org/integrity?status=${status}`);
  const scan = useAction("post", `${api}/org/integrity/similarity`, { invalidate: ["/org/integrity"], success: "Similarity scan queued" });
  const [deciding, setDeciding] = useState<{ flag: Flag; to: "dismissed" | "confirmed" | "open" } | null>(null);
  return (
    <Page>
      <PageHead title="Integrity" sub="Automated checks raise flags with evidence. Nothing here changes a score until you decide.">
        <Segmented value={status} onChange={setStatus} options={[{ value: "open", label: "Open" }, { value: "confirmed", label: "Confirmed" }, { value: "dismissed", label: "Dismissed" }]} />
        <Button variant="secondary" loading={scan.isPending} onClick={() => scan.mutate(undefined)}>Run similarity scan</Button>
      </PageHead>
      {isLoading ? <Loading /> : error ? <ErrorState error={error} /> : data?.flags.length ? (
        <div className="stack gap-12" style={{ maxWidth: 980 }}>
          {data.flags.map((f) => (
            <div key={f.id} className="stack tight">
              <span className="small secondary">{f.team_name ?? "—"}{f.other_team_name ? ` and ${f.other_team_name}` : ""}</span>
              <FlagCard
                flag={f}
                actions={
                  f.status === "open" ? (
                    <div className="row gap-4">
                      <Button size="sm" variant="ghost" onClick={() => setDeciding({ flag: f, to: "dismissed" })}>Dismiss</Button>
                      <Button size="sm" variant="danger" onClick={() => setDeciding({ flag: f, to: "confirmed" })}>Confirm</Button>
                    </div>
                  ) : <Button size="sm" variant="ghost" onClick={() => setDeciding({ flag: f, to: "open" })}>Reopen</Button>
                }
              />
            </div>
          ))}
        </div>
      ) : <Card><Empty title={status === "open" ? "No open flags" : `No ${status} flags`} /></Card>}
      {deciding ? <FlagDecision flag={deciding.flag} to={deciding.to} onClose={() => setDeciding(null)} /> : null}
    </Page>
  );
}

function FlagDecision({ flag, to, onClose }: { flag: Flag; to: string; onClose: () => void }) {
  const { event } = useEventCtx();
  const [note, setNote] = useState("");
  const review = useAction<{ status: string; note: string }>("patch", `${apiBase(event.id)}/org/integrity/${flag.id}`, { invalidate: ["/org/integrity", "/org/overview"], success: "Decision recorded" });
  return (
    <Dialog
      open
      onClose={onClose}
      title={to === "confirmed" ? "Confirm this flag" : to === "dismissed" ? "Dismiss this flag" : "Reopen this flag"}
      sub={flag.title}
      footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant={to === "confirmed" ? "danger" : "primary"} loading={review.isPending} disabled={to !== "open" && note.trim().length < 3} onClick={() => review.mutate({ status: to, note }, { onSuccess: onClose })}>Save decision</Button></>}
    >
      {to === "confirmed" ? <Notice tone="warn">Confirming records your finding. Disqualify the team from its team page if the rules call for it.</Notice> : null}
      <Field label="Note" hint="Recorded in the audit log"><Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} /></Field>
    </Dialog>
  );
}

// ------------------------------------------------------------------------------------------ rounds

export function RoundsPage() {
  const { event, base } = useEventCtx();
  const api = apiBase(event.id);
  const navigate = useNavigate();
  const rounds = useApi<{ rounds: Round[]; total_weight: number }>(`${api}/org/rounds`);
  const rubrics = useApi<{ rubrics: Rubric[] }>(`${api}/org/rubrics`);
  const [creating, setCreating] = useState(false);
  if (rounds.isLoading) return <Loading />;
  if (rounds.error || !rounds.data) return <Page><ErrorState error={rounds.error} /></Page>;
  const rubricName = (id: string | null) => rubrics.data?.rubrics.find((r) => r.id === id)?.name ?? "no rubric";
  return (
    <Page>
      <PageHead title="Rounds and judging" sub="Final score = weighted sum of every round. Exactly one AI round; add as many judged rounds as you need.">
        <Button variant="primary" icon={<Plus {...ICON} />} onClick={() => setCreating(true)}>Add judged round</Button>
      </PageHead>
      {Math.abs(rounds.data.total_weight - 100) > 0.01 ? <div style={{ marginBottom: 16 }}><Notice tone="warn">Round weights add up to {rounds.data.total_weight}%. They are normalized when standings are computed, but 100% is clearer.</Notice></div> : null}
      <Card>
        <div className="table-wrap">
          <table className="table">
            <thead><tr><th>Round</th><th>Kind</th><th>Rubric</th><th className="num">Weight</th><th>Judging</th><th>Progress</th><th>Status</th></tr></thead>
            <tbody>
              {rounds.data.rounds.map((r) => (
                <tr key={r.id} className="clickable" onClick={() => navigate(`${base}/org/rounds/${r.id}`)}>
                  <td style={{ fontWeight: 500 }}>{r.name}{r.advance_count ? <span className="small muted"> · top {r.advance_count} advance</span> : null}</td>
                  <td className="dim">{r.kind === "ai" ? "AI" : "Judges"}</td>
                  <td className="dim">{rubricName(r.rubric_id)}</td>
                  <td className="num mono">{r.weight}%</td>
                  <td className="dim">{r.kind === "judge" ? `${r.assignment_mode === "per_team" ? `${r.judges_per_team} per team` : r.assignment_mode} · ${r.normalization === "bias" ? "leniency-corrected" : r.normalization}` : "pinned model"}</td>
                  <td>{r.progress ? <span className="row small"><span style={{ width: 80 }}><Bar value={r.progress.submitted} max={Math.max(1, r.progress.total)} tone="accent" /></span><span className="mono muted">{r.progress.submitted}/{r.progress.total}</span></span> : <span className="small muted">—</span>}</td>
                  <td><RoundStatus round={r} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      <ConflictsCard />
      {creating ? <CreateRoundDialog rubrics={rubrics.data?.rubrics ?? []} onClose={() => setCreating(false)} /> : null}
    </Page>
  );
}

function ConflictsCard() {
  const { event } = useEventCtx();
  const api = apiBase(event.id);
  const conflicts = useApi<{ conflicts: { id: string; judge_name: string; team_name: string; reason: string; created_at: string }[] }>(`${api}/org/conflicts`);
  const judges = useApi<{ members: Member[] }>(`${api}/org/members?role=judge`);
  const teams = useTeams();
  const [form, setForm] = useState({ judge_id: "", team_id: "", reason: "" });
  const add = useAction<{ judge_id: string; team_id: string; reason: string }>("post", `${api}/org/conflicts`, { invalidate: ["/org/conflicts", "/org/rounds"], success: "Conflict recorded; the judge will not be assigned this team" });
  const remove = useAction<{ id: string }>("del", (b) => `${api}/org/conflicts/${b.id}`, { invalidate: ["/org/conflicts"], success: "Conflict removed" });
  const rows = conflicts.data?.conflicts ?? [];
  return (
    <Card className="enter">
      <CardHead title="Conflicts of interest" meta={rows.length ? plural(rows.length, "conflict") : "judges can also declare their own"} />
      <div className="card-body stack">
        <div className="grid" style={{ gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1fr) minmax(0, 1.4fr) auto", alignItems: "end" }}>
          <Field label="Judge">
            <Select value={form.judge_id} onChange={(e) => setForm({ ...form, judge_id: e.target.value })}>
              <option value="">Choose a judge</option>
              {(judges.data?.members ?? []).map((j) => <option key={j.user.id} value={j.user.id}>{j.user.full_name}</option>)}
            </Select>
          </Field>
          <Field label="Team">
            <Select value={form.team_id} onChange={(e) => setForm({ ...form, team_id: e.target.value })}>
              <option value="">Choose a team</option>
              {[...(teams.data?.teams ?? [])].sort((a, b) => a.name.localeCompare(b.name)).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </Select>
          </Field>
          <Field label="Reason"><Input value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} placeholder="Mentored this team during the semester" maxLength={300} /></Field>
          <Button variant="secondary" loading={add.isPending} disabled={!form.judge_id || !form.team_id || form.reason.trim().length < 3} onClick={() => add.mutate(form, { onSuccess: () => setForm({ judge_id: "", team_id: "", reason: "" }) })}>Record</Button>
        </div>
      </div>
      {rows.length ? (
        <div className="list" style={{ borderTop: "1px solid var(--line)" }}>
          {rows.map((c) => (
            <div key={c.id} className="list-item">
              <span className="grow"><span style={{ fontWeight: 500 }}>{c.judge_name}</span><span className="muted"> and </span><span style={{ fontWeight: 500 }}>{c.team_name}</span><span className="small secondary"> · {c.reason}</span></span>
              <Button size="sm" variant="ghost" icon={<Trash2 {...ICON} />} aria-label="Remove conflict" onClick={() => remove.mutate({ id: c.id })} />
            </div>
          ))}
        </div>
      ) : null}
    </Card>
  );
}

function RoundStatus({ round }: { round: Round }) {
  return (
    <span className="row">
      <Badge tone={round.status === "open" ? "accent" : round.status === "finalized" ? "ok" : undefined}>{round.status}</Badge>
      {round.results_published ? <Badge tone="ok">published</Badge> : null}
    </span>
  );
}

function CreateRoundDialog({ rubrics, onClose }: { rubrics: Rubric[]; onClose: () => void }) {
  const { event, base } = useEventCtx();
  const navigate = useNavigate();
  const judgeRubrics = rubrics.filter((r) => r.kind === "judge");
  const [form, setForm] = useState({ name: "", weight: "20", rubric_id: judgeRubrics[0]?.id ?? "" });
  const create = useAction<Record<string, unknown>, Round>("post", `${apiBase(event.id)}/org/rounds`, { invalidate: ["/org/rounds"], success: "Round created" });
  return (
    <Dialog
      open
      onClose={onClose}
      title="Add a judged round"
      sub="For example a mid-event review, a semi-final or the final presentations"
      footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" loading={create.isPending} disabled={form.name.trim().length < 2} onClick={() => create.mutate({ name: form.name, kind: "judge", weight: Number(form.weight), rubric_id: form.rubric_id || null }, { onSuccess: (r) => navigate(`${base}/org/rounds/${r.id}`) })}>Create round</Button></>}
    >
      <Field label="Name"><Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Mid-event review" /></Field>
      <div className="grid cols-2">
        <Field label="Weight in final score (%)"><Input type="number" min={0} max={100} value={form.weight} onChange={(e) => setForm({ ...form, weight: e.target.value })} /></Field>
        <Field label="Rubric">
          <Select value={form.rubric_id} onChange={(e) => setForm({ ...form, rubric_id: e.target.value })}>
            {judgeRubrics.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          </Select>
        </Field>
      </div>
    </Dialog>
  );
}

interface AssignmentRow {
  id: string;
  team_id: string;
  team_name: string;
  desk: string | null;
  judge_id: string;
  judge_name: string;
  panel: string | null;
  status: string;
  slot_start: string | null;
  submitted_at: string | null;
  recuse_reason: string | null;
}

interface Member {
  member_id: string;
  role: string;
  expertise: string[];
  user: { id: string; full_name: string; email: string };
}

export function RoundDetailPage() {
  const { roundId } = useParams();
  const { event, base } = useEventCtx();
  const api = apiBase(event.id);
  const rounds = useApi<{ rounds: Round[] }>(`${api}/org/rounds`);
  const rubrics = useApi<{ rubrics: Rubric[] }>(`${api}/org/rubrics`);
  const round = rounds.data?.rounds.find((r) => r.id === roundId);
  const isJudge = round?.kind === "judge";
  const assignments = useApi<{ assignments: AssignmentRow[]; progress: { total: number; submitted: number; by_judge: Record<string, { assigned: number; submitted: number }> }; stats: any }>(isJudge ? `${api}/org/rounds/${roundId}/assignments` : null, { refetchInterval: 20_000 });
  const results = useApi<{ results: { team_id: string; team_name: string; raw_score: number | null; score: number | null; judge_count: number; flags: string[]; advanced: boolean | null; breakdown: Record<string, number | null> }[] }>(round && round.status !== "draft" ? `${api}/org/rounds/${roundId}/results` : null);
  const judges = useApi<{ members: Member[] }>(isJudge ? `${api}/org/members?role=judge` : null);
  const inv = ["/org/rounds", "/org/standings", "/judge/"];
  const action = useAction<{ action: string }, { result: Record<string, any> }>("post", `${api}/org/rounds/${roundId}/action`, { invalidate: inv, success: (r) => (r.result?.teams !== undefined ? `Computed results for ${plural(r.result.teams, "team")}${r.result.missing ? `, ${r.result.missing} missing` : ""}` : "Round updated") });
  const assign = useAction<{ seed?: number }, { pairs: number; method: string; shortfall: Record<string, number> }>("post", `${api}/org/rounds/${roundId}/assign`, { invalidate: inv, success: (r) => `${r.pairs} assignments created (${r.method})${Object.keys(r.shortfall ?? {}).length ? `, ${Object.keys(r.shortfall).length} teams short of judges` : ""}` });
  const edit = useAction<{ team_id: string; judge_id: string; remove: boolean }>("post", `${api}/org/rounds/${roundId}/assignments`, { invalidate: inv });
  const update = useAction<Record<string, unknown>>("patch", `${api}/org/rounds/${roundId}`, { invalidate: inv, success: "Round saved" });
  const remove = useAction("del", `${api}/org/rounds/${roundId}`, { invalidate: inv, success: "Round deleted" });
  const navigate = useNavigate();
  const [tab, setTab] = useState<"setup" | "assignments" | "results">("setup");
  const [form, setForm] = useState<Record<string, any> | null>(null);
  useEffect(() => {
    if (round && !form) setForm({ ...round, opens_at: toLocalInput(round.opens_at), closes_at: toLocalInput(round.closes_at), schedule_start_at: toLocalInput(round.schedule_start_at) });
  }, [round, form]);
  useEffect(() => {
    if (round && round.status !== "draft") setTab((t) => (t === "setup" ? (round.kind === "judge" && round.status === "open" ? "assignments" : "results") : t));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [round?.status]);
  if (rounds.isLoading) return <Loading />;
  if (!round || !form) return <Page><ErrorState error={rounds.error ?? new Error("Round not found")} /></Page>;
  const draft = round.status === "draft";
  const set = (key: string) => (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value });
  const save = () =>
    update.mutate({
      name: form.name,
      weight: Number(form.weight),
      rubric_id: form.rubric_id || null,
      opens_at: fromLocalInput(form.opens_at),
      closes_at: fromLocalInput(form.closes_at),
      ...(isJudge
        ? {
            assignment_mode: form.assignment_mode,
            judges_per_team: Number(form.judges_per_team),
            slot_minutes: form.slot_minutes ? Number(form.slot_minutes) : null,
            schedule_start_at: fromLocalInput(form.schedule_start_at),
            normalization: form.normalization,
            advance_count: form.advance_count ? Number(form.advance_count) : null,
            advance_basis: form.advance_basis,
          }
        : { advance_count: form.advance_count ? Number(form.advance_count) : null, advance_basis: form.advance_basis }),
    });
  const byTeam = new Map<string, AssignmentRow[]>();
  for (const a of assignments.data?.assignments ?? []) byTeam.set(a.team_id, [...(byTeam.get(a.team_id) ?? []), a]);
  return (
    <Page>
      <Link to={`${base}/org/rounds`} className="btn btn-ghost btn-sm" style={{ marginBottom: 12 }}><ArrowLeft {...ICON} /> Rounds</Link>
      <PageHead title={round.name} sub={`${round.kind === "ai" ? "AI evaluation" : "Judged round"} · ${round.weight}% of the final score`}>
        <RoundStatus round={round} />
        {draft ? <Button variant="primary" loading={action.isPending} onClick={() => action.mutate({ action: "open" })}>Open round</Button> : null}
        {round.status === "open" ? <ConfirmButton variant="primary" title="Close the round and compute results?" body={isJudge ? "Judges can no longer change scores. Missing scores are flagged." : "Scores come from completed final evaluations, including overrides."} confirmLabel="Close round" onConfirm={() => action.mutateAsync({ action: "close" })}>Close and compute</ConfirmButton> : null}
        {round.status === "closed" ? (
          <>
            <Button variant="ghost" onClick={() => action.mutate({ action: "reopen" })}>Reopen</Button>
            <Button variant="secondary" onClick={() => action.mutate({ action: "compute" })}>Recompute</Button>
            <ConfirmButton variant="primary" title="Finalize this round?" body={round.advance_count ? `Teams outside the top ${round.advance_count} are eliminated from later rounds. This cannot be undone.` : "Results become final and the rubric stays locked."} confirmLabel="Finalize" onConfirm={() => action.mutateAsync({ action: "finalize" })}>Finalize</ConfirmButton>
          </>
        ) : null}
        {round.status === "closed" || round.status === "finalized" ? (
          <Button variant="secondary" onClick={() => action.mutate({ action: round.results_published ? "unpublish" : "publish" })}>{round.results_published ? "Unpublish results" : "Publish to leaderboard"}</Button>
        ) : null}
      </PageHead>
      <Tabs value={tab} onChange={setTab} tabs={[{ value: "setup", label: "Setup" }, ...(isJudge ? [{ value: "assignments" as const, label: `Assignments · ${assignments.data?.assignments.length ?? 0}` }] : []), { value: "results", label: "Results" }]} />
      {tab === "setup" ? (
        <Card>
          <div className="card-body stack loose">
            <div className="grid cols-3">
              <Field label="Name"><Input value={form.name} onChange={set("name")} /></Field>
              <Field label="Weight in final score (%)"><Input type="number" value={form.weight} onChange={set("weight")} /></Field>
              <Field label="Rubric">
                <Select value={form.rubric_id ?? ""} onChange={set("rubric_id")} disabled={!draft}>
                  {(rubrics.data?.rubrics ?? []).filter((r) => r.kind === round.kind).map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
                </Select>
              </Field>
            </div>
            {isJudge ? (
              <>
                <div className="grid cols-3">
                  <Field label="Who judges whom" hint={form.assignment_mode === "panel" ? "Teams meet one panel each" : form.assignment_mode === "all" ? "Every judge scores every team" : "Constraint solver balances load and avoids conflicts"}>
                    <Select value={form.assignment_mode} onChange={set("assignment_mode")} disabled={!draft}>
                      <option value="per_team">Several judges per team</option>
                      <option value="panel">Panels</option>
                      <option value="all">All judges, all teams</option>
                    </Select>
                  </Field>
                  <Field label="Judges per team"><Input type="number" min={1} max={20} value={form.judges_per_team} onChange={set("judges_per_team")} disabled={form.assignment_mode !== "per_team"} /></Field>
                  <Field label="Score normalization" hint="Leniency correction removes the effect of strict or generous judges">
                    <Select value={form.normalization} onChange={set("normalization")} disabled={!draft}>
                      <option value="bias">Leniency-corrected (recommended)</option>
                      <option value="zscore">Standardized per judge</option>
                      <option value="none">Plain average</option>
                    </Select>
                  </Field>
                </div>
                <div className="grid cols-3">
                  <Field label="Presentation slot (minutes)" hint="Optional; builds a schedule nobody is double-booked in"><Input type="number" min={2} value={form.slot_minutes ?? ""} onChange={set("slot_minutes")} /></Field>
                  <Field label="Schedule starts"><Input type="datetime-local" value={form.schedule_start_at} onChange={set("schedule_start_at")} /></Field>
                  <Field label="Closes automatically at"><Input type="datetime-local" value={form.closes_at} onChange={set("closes_at")} /></Field>
                </div>
              </>
            ) : null}
            <div className="grid cols-3">
              <Field label="Teams advancing" hint="Leave empty to keep every team; ties at the cutoff advance together"><Input type="number" min={1} value={form.advance_count ?? ""} onChange={set("advance_count")} /></Field>
              <Field label="Advance by">
                <Select value={form.advance_basis} onChange={set("advance_basis")}>
                  <option value="cumulative">Cumulative score so far</option>
                  <option value="round">This round's score only</option>
                </Select>
              </Field>
              <Field label="Opens automatically at"><Input type="datetime-local" value={form.opens_at} onChange={set("opens_at")} disabled={!draft} /></Field>
            </div>
            <div className="row between">
              {draft && round.kind === "judge" ? <ConfirmButton variant="ghost" icon={<Trash2 {...ICON} />} title="Delete this round?" confirmLabel="Delete" onConfirm={() => remove.mutateAsync(undefined).then(() => navigate(`${base}/org/rounds`))}>Delete round</ConfirmButton> : <span />}
              <Button variant="primary" loading={update.isPending} onClick={save}>Save setup</Button>
            </div>
            {form.assignment_mode === "panel" && isJudge ? <PanelsEditor roundId={round.id} judges={judges.data?.members ?? []} disabled={!draft && round.status !== "open"} /> : null}
          </div>
        </Card>
      ) : null}
      {tab === "assignments" && isJudge ? (
        <div className="stack gap-16">
          <div className="row between wrap">
            <span className="secondary">
              {assignments.data?.progress.submitted ?? 0} of {assignments.data?.progress.total ?? 0} scored
              {assignments.data?.stats?.method ? ` · solved with ${assignments.data.stats.method}` : ""}
              {assignments.data?.stats?.connected === false ? " · judge groups do not overlap; consider plain averages" : ""}
            </span>
            <ConfirmButton variant="secondary" icon={<Shuffle {...ICON} />} title="Generate assignments?" body="Existing assignments are replaced. Conflicts of interest are always respected. This is only possible before any judge saves a score." confirmLabel="Generate" disabled={round.status === "closed" || round.status === "finalized"} onConfirm={() => assign.mutateAsync({})}>
              Generate assignments
            </ConfirmButton>
          </div>
          <Card>
            {assignments.isLoading ? <Loading /> : byTeam.size ? (
              <div className="table-wrap">
                <table className="table">
                  <thead><tr><th>Desk</th><th>Team</th><th>Judges</th><th>Time</th></tr></thead>
                  <tbody>
                    {[...byTeam.entries()].sort((a, b) => (a[1][0].desk ?? "~").localeCompare(b[1][0].desk ?? "~", undefined, { numeric: true })).map(([teamId, rows]) => (
                      <tr key={teamId}>
                        <td><Desk value={rows[0].desk} /></td>
                        <td style={{ fontWeight: 500 }}>{rows[0].team_name}</td>
                        <td>
                          <div className="row wrap gap-4" style={{ padding: "6px 0" }}>
                            {rows.map((a) => (
                              <Badge key={a.id} tone={a.status === "submitted" ? "ok" : a.status === "recused" ? "danger" : undefined}>
                                {a.judge_name}{a.status === "recused" ? " (recused)" : ""}
                                {a.status === "pending" && round.status !== "finalized" ? (
                                  <button aria-label="Remove" style={{ border: 0, background: "transparent", color: "inherit", cursor: "pointer", padding: 0 }} onClick={() => edit.mutate({ team_id: teamId, judge_id: a.judge_id, remove: true })}>×</button>
                                ) : null}
                              </Badge>
                            ))}
                            <AddJudge teamId={teamId} judges={judges.data?.members ?? []} assigned={rows.map((r) => r.judge_id)} onAdd={(judgeId) => edit.mutate({ team_id: teamId, judge_id: judgeId, remove: false })} />
                          </div>
                        </td>
                        <td className="mono num dim">{rows[0].slot_start ? clock(rows[0].slot_start) : "—"}{rows[0].panel ? ` · ${rows[0].panel}` : ""}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : <Empty title="No assignments yet">Invite judges in People and invites, then generate assignments</Empty>}
          </Card>
          {assignments.data ? (
            <Card>
              <CardHead title="Judges" />
              <div className="list">
                {(judges.data?.members ?? []).map((j) => {
                  const p = assignments.data?.progress.by_judge[j.user.id];
                  return (
                    <div key={j.member_id} className="list-item">
                      <span className="grow">{j.user.full_name}<span className="small muted"> · {j.expertise.join(", ") || "no expertise tags"}</span></span>
                      <span className="mono small muted">{p ? `${p.submitted}/${p.assigned}` : "0/0"}</span>
                      <span style={{ width: 120 }}><Bar value={p?.submitted ?? 0} max={Math.max(1, p?.assigned ?? 0)} tone="accent" /></span>
                    </div>
                  );
                })}
              </div>
            </Card>
          ) : null}
        </div>
      ) : null}
      {tab === "results" ? (
        <Card>
          {results.data?.results.length ? (
            <div className="table-wrap">
              <table className="table">
                <thead><tr><th className="num">#</th><th>Team</th>{isJudge ? <th className="num">Judges</th> : null}<th className="num">Raw</th><th className="num">Score</th><th>Notes</th></tr></thead>
                <tbody>
                  {results.data.results.map((r, i) => (
                    <tr key={r.team_id}>
                      <td className="num mono dim">{r.score !== null ? i + 1 : "—"}</td>
                      <td style={{ fontWeight: 500 }}>{r.team_name}</td>
                      {isJudge ? <td className="num mono">{r.judge_count}</td> : null}
                      <td className="num mono dim">{score(r.raw_score)}</td>
                      <td className="num mono">{score(r.score)}</td>
                      <td>
                        <span className="row wrap gap-4">
                          {r.advanced === true ? <Badge tone="ok">advances</Badge> : r.advanced === false ? <Badge>eliminated</Badge> : null}
                          {r.flags.map((f) => <Badge key={f} tone="warn">{f.replace(/_/g, " ")}</Badge>)}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : <Empty title="No results yet">Close the round to compute results</Empty>}
        </Card>
      ) : null}
    </Page>
  );
}

function AddJudge({ teamId, judges, assigned, onAdd }: { teamId: string; judges: Member[]; assigned: string[]; onAdd: (judgeId: string) => void }) {
  const options = judges.filter((j) => !assigned.includes(j.user.id));
  if (!options.length) return null;
  return (
    <select key={teamId + assigned.join()} className="select input-sm" style={{ width: 140, height: 24, fontSize: 12 }} value="" onChange={(e) => e.target.value && onAdd(e.target.value)}>
      <option value="">Add judge</option>
      {options.map((j) => <option key={j.user.id} value={j.user.id}>{j.user.full_name}</option>)}
    </select>
  );
}

function PanelsEditor({ roundId, judges, disabled }: { roundId: string; judges: Member[]; disabled: boolean }) {
  const { event } = useEventCtx();
  const api = apiBase(event.id);
  const { data } = useApi<{ panels: { id: string; name: string; location: string | null; judge_ids: string[] }[] }>(`${api}/org/rounds/${roundId}/panels`);
  const [panels, setPanels] = useState<{ name: string; location: string; judge_ids: string[] }[] | null>(null);
  useEffect(() => {
    if (data && panels === null) setPanels(data.panels.length ? data.panels.map((p) => ({ name: p.name, location: p.location ?? "", judge_ids: p.judge_ids })) : [{ name: "Panel A", location: "", judge_ids: [] }]);
  }, [data, panels]);
  const save = useAction<{ panels: unknown[] }>("put", `${api}/org/rounds/${roundId}/panels`, { invalidate: ["/org/rounds"], success: "Panels saved" });
  if (!panels) return <Loading />;
  const used = new Set(panels.flatMap((p) => p.judge_ids));
  return (
    <div className="stack">
      <h3>Panels</h3>
      {panels.map((panel, i) => (
        <div key={i} className="card card-pad stack">
          <div className="grid cols-2">
            <Field label="Panel name"><Input value={panel.name} onChange={(e) => setPanels(panels.map((p, j) => (j === i ? { ...p, name: e.target.value } : p)))} /></Field>
            <Field label="Room or location"><Input value={panel.location} onChange={(e) => setPanels(panels.map((p, j) => (j === i ? { ...p, location: e.target.value } : p)))} /></Field>
          </div>
          <div className="row wrap">
            {judges.map((j) => {
              const mine = panel.judge_ids.includes(j.user.id);
              return (
                <label key={j.user.id} className="check" style={{ opacity: !mine && used.has(j.user.id) ? 0.5 : 1 }}>
                  <input type="checkbox" checked={mine} disabled={!mine && used.has(j.user.id)} onChange={(e) => setPanels(panels.map((p, k) => (k === i ? { ...p, judge_ids: e.target.checked ? [...p.judge_ids, j.user.id] : p.judge_ids.filter((x) => x !== j.user.id) } : p)))} />
                  {j.user.full_name}
                </label>
              );
            })}
          </div>
        </div>
      ))}
      <div className="row between">
        <Button variant="ghost" icon={<Plus {...ICON} />} onClick={() => setPanels([...panels, { name: `Panel ${String.fromCharCode(65 + panels.length)}`, location: "", judge_ids: [] }])}>Add panel</Button>
        <Button variant="secondary" disabled={disabled} loading={save.isPending} onClick={() => save.mutate({ panels })}>Save panels</Button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------------------------------ standings

export function StandingsPage() {
  const { event } = useEventCtx();
  const { data, error, isLoading } = useApi<{ standings: Standings; published_version: number | null; published_at: string | null }>(`${apiBase(event.id)}/org/standings`);
  const teams = useTeams();
  const [view, setView] = useState<"table" | "detail">("table");
  const rows = useMemo(() => data?.standings.rows ?? [], [data]);
  if (isLoading) return <Loading />;
  if (error || !data) return <Page><ErrorState error={error} /></Page>;
  return (
    <Page>
      <PageHead title="Standings" sub={data.published_version ? `Version ${data.published_version} published ${when(data.published_at)} · this view is live` : "Live computation from closed rounds. Teams only see published rounds."}>
        <Segmented value={view} onChange={setView} options={[{ value: "table", label: "Ranking" }, { value: "detail", label: "Tie-break detail" }]} />
        {event.public_leaderboard ? <a className="btn btn-secondary" href={`/board/${event.slug}`} target="_blank" rel="noreferrer">Projector view</a> : null}
        <PhaseControl event={event} />
      </PageHead>
      <Card>
        {rows.length ? (
          view === "table" ? <StandingsTable standings={data.standings} /> : (
            <div className="table-wrap">
              <table className="table">
                <thead><tr><th className="num">Rank</th><th>Team</th><th className="num">Stage</th><th className="num">Score</th><th className="num">Judge total</th><th className="num">AI total</th><th>Submitted</th></tr></thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.team_id}>
                      <td className="num mono">{r.rank ?? "—"}</td>
                      <td><span className="row"><Desk value={teams.data?.teams.find((t) => t.id === r.team_id)?.desk} />{r.team_name}</span></td>
                      <td className="num mono dim">{r.stage}</td>
                      <td className="num mono">{score(r.score, 3)}</td>
                      <td className="num mono dim">{score(r.judge_total, 3)}</td>
                      <td className="num mono dim">{score(r.ai_total, 3)}</td>
                      <td className="dim small">{(r as any).earliest_submission ? when((r as any).earliest_submission) : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        ) : <Empty title="No closed rounds yet">Close a round to see standings</Empty>}
      </Card>
      <p className="caption" style={{ marginTop: 12 }}>Ties are broken by {data.standings.tie_breakers.map((t) => t.replace(/_/g, " ")).join(", then ") || "nothing"}; teams that stay tied share a rank.</p>
    </Page>
  );
}
