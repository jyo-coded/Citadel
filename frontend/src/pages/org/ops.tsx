import { useState } from "react";
import { Cpu, RotateCcw } from "lucide-react";
import { useAction, useApi } from "@/api";
import { Page, apiBase, useEventCtx } from "@/components/Shell";
import { Badge, Button, Card, CardHead, Dot, Empty, ErrorState, ICON, Loading, PageHead } from "@/components/ui";
import { ago, when } from "@/lib/format";

interface SystemStatus {
  workers: { id: string; hostname: string; capabilities: string[]; info: Record<string, any>; version: string; running: number; last_heartbeat_at: string; online: boolean }[];
  jobs: { kind: string; status: string; count: number }[];
  dead: { id: number; kind: string; payload: Record<string, any>; attempts: number; last_error: string | null; finished_at: string | null }[];
  waiting: { id: number; kind: string; requires: string; run_at: string; last_error: string | null; attempts: number }[];
}

export function SystemPage() {
  const { event } = useEventCtx();
  const api = apiBase(event.id);
  const { data, error, isLoading } = useApi<SystemStatus>(`${api}/org/system`, { refetchInterval: 10_000 });
  const retry = useAction<{ id: number }>("post", (b) => `${api}/org/jobs/${b.id}/retry`, { invalidate: ["/org/system", "/org/evaluations"], success: "Job queued again" });
  if (isLoading) return <Loading />;
  if (error || !data) return <Page><ErrorState error={error} /></Page>;
  const kinds = [...new Set(data.jobs.map((j) => j.kind))].sort();
  const count = (kind: string, status: string) => data.jobs.find((j) => j.kind === kind && j.status === status)?.count ?? 0;
  return (
    <Page>
      <PageHead title="Workers and jobs" sub="Add evaluator laptops by running a worker that points at this database; they join the pool automatically" />
      <Card>
        <CardHead title="Workers" />
        {data.workers.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Worker</th><th>Model</th><th>GPU</th><th>Roles</th><th className="num">Running</th><th>Heartbeat</th></tr></thead>
              <tbody>
                {data.workers.map((w) => (
                  <tr key={w.id}>
                    <td><span className="row"><Dot tone={w.online ? "live" : "danger"} /><span className="mono small">{w.id}</span></span></td>
                    <td>{w.info.model ? <span className="stack tight" style={{ padding: "6px 0" }}><span>{w.info.model}</span><span className="small muted">{[w.info.parameters, w.info.quantization, w.info.digest].filter(Boolean).join(" · ")}</span></span> : <span className="small muted">{w.info.llm_error ? "model unavailable" : "no model"}</span>}</td>
                    <td className="dim">{w.info.gpu ? `${w.info.gpu}${w.info.vram_mb ? ` · ${Math.round(w.info.vram_mb / 1024)} GB` : ""}` : "CPU only"}</td>
                    <td><span className="row wrap gap-4">{w.capabilities.filter((c) => !c.startsWith("llm:")).map((c) => <Badge key={c}>{c}</Badge>)}</span></td>
                    <td className="num mono">{w.running}</td>
                    <td className="dim">{ago(w.last_heartbeat_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <Empty icon={<Cpu size={20} strokeWidth={1.5} />} title="No worker has connected">Start one with: python -m app.worker.main</Empty>}
      </Card>
      <div className="split even" style={{ marginTop: 16 }}>
        <Card>
          <CardHead title="Jobs for this event" />
          {kinds.length ? (
            <table className="table">
              <thead><tr><th>Kind</th><th className="num">Queued</th><th className="num">Running</th><th className="num">Done</th><th className="num">Dead</th></tr></thead>
              <tbody>
                {kinds.map((k) => (
                  <tr key={k}><td className="mono small">{k}</td><td className="num mono">{count(k, "queued")}</td><td className="num mono">{count(k, "running")}</td><td className="num mono dim">{count(k, "done")}</td><td className="num mono" style={{ color: count(k, "dead") ? "var(--danger)" : undefined }}>{count(k, "dead")}</td></tr>
                ))}
              </tbody>
            </table>
          ) : <Empty title="No jobs yet" />}
        </Card>
        <Card>
          <CardHead title="Waiting with a reason" meta="retrying or waiting for a compatible worker" />
          {data.waiting.length ? (
            <div className="list">
              {data.waiting.map((j) => (
                <div key={j.id} className="list-item" style={{ alignItems: "flex-start" }}>
                  <div className="grow stack tight">
                    <span className="mono small">{j.kind} · needs {j.requires}</span>
                    <span className="small secondary">{j.last_error?.split("\n")[0]}</span>
                  </div>
                  <span className="small muted nowrap">{when(j.run_at)}</span>
                </div>
              ))}
            </div>
          ) : <Empty title="Nothing waiting" />}
        </Card>
      </div>
      <Card className="enter" >
        <CardHead title="Failed jobs" meta="ran out of retries" />
        {data.dead.length ? (
          <div className="list">
            {data.dead.map((j) => (
              <div key={j.id} className="list-item" style={{ alignItems: "flex-start" }}>
                <div className="grow stack tight">
                  <span className="mono small">{j.kind} · {j.attempts} attempts · {ago(j.finished_at)}</span>
                  <span className="small secondary" style={{ whiteSpace: "pre-wrap" }}>{(j.last_error ?? "").split("\n").slice(0, 2).join("\n")}</span>
                </div>
                <Button size="sm" variant="secondary" icon={<RotateCcw {...ICON} />} loading={retry.isPending && retry.variables?.id === j.id} onClick={() => retry.mutate({ id: j.id })}>Retry</Button>
              </div>
            ))}
          </div>
        ) : <Empty title="No failed jobs" />}
      </Card>
    </Page>
  );
}

interface AuditEntry {
  id: number;
  actor: string | null;
  action: string;
  entity_type: string;
  summary: string;
  note: string | null;
  created_at: string;
}

export function AuditPage() {
  const { event } = useEventCtx();
  const [before, setBefore] = useState<number | null>(null);
  const { data, error, isLoading } = useApi<{ entries: AuditEntry[] }>(`${apiBase(event.id)}/org/audit?limit=100${before ? `&before_id=${before}` : ""}`);
  if (isLoading) return <Loading />;
  if (error) return <Page><ErrorState error={error} /></Page>;
  const entries = data?.entries ?? [];
  return (
    <Page>
      <PageHead title="Audit log" sub="Every organizer action, override and automatic transition. Entries cannot be edited or deleted.">
        {before ? <Button variant="ghost" onClick={() => setBefore(null)}>Newest</Button> : null}
      </PageHead>
      <Card>
        {entries.length ? (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th style={{ width: 150 }}>When</th><th style={{ width: 180 }}>Who</th><th style={{ width: 200 }}>Action</th><th>What</th></tr></thead>
              <tbody>
                {entries.map((e) => (
                  <tr key={e.id}>
                    <td className="dim nowrap small">{when(e.created_at)}</td>
                    <td>{e.actor ?? <span className="muted">system</span>}</td>
                    <td className="mono small dim">{e.action}</td>
                    <td><span className="stack tight" style={{ padding: "6px 0" }}><span>{e.summary}</span>{e.note ? <span className="small secondary">“{e.note}”</span> : null}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <Empty title="Nothing recorded yet" />}
      </Card>
      {entries.length === 100 ? <div className="row end" style={{ marginTop: 12 }}><Button variant="secondary" onClick={() => setBefore(entries[entries.length - 1].id)}>Older entries</Button></div> : null}
    </Page>
  );
}
