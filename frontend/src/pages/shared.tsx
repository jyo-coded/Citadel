import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { Check, Mail, MonitorUp } from "lucide-react";
import { useAction, useApi } from "@/api";
import { Page, apiBase, useEventCtx } from "@/components/Shell";
import { Badge, Button, Card, Empty, ErrorState, ICON, Input, Loading, Markdown, PageHead } from "@/components/ui";
import { ago, score, when } from "@/lib/format";
import type { EventInfo, InboxMessage, Standings } from "@/types";

export function MessagesPage() {
  const { event } = useEventCtx();
  const base = apiBase(event.id);
  const { data, error, isLoading } = useApi<{ messages: InboxMessage[] }>(`${base}/messages`);
  const read = useAction<{ id: string }>("post", (b) => `${base}/messages/${b.id}/read`, { invalidate: ["/messages", "/p/dashboard"], silent: true });
  const ack = useAction<{ id: string; note: string }>("post", (b) => `${base}/messages/${b.id}/ack`, { invalidate: ["/messages", "/p/dashboard"], success: "Acknowledged" });
  const [notes, setNotes] = useState<Record<string, string>>({});
  useEffect(() => {
    for (const m of data?.messages ?? []) if (!m.read) read.mutate({ id: m.id });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data?.messages?.length]);
  if (isLoading) return <Loading />;
  if (error) return <Page><ErrorState error={error} /></Page>;
  const messages = data?.messages ?? [];
  return (
    <Page>
      <PageHead title="Messages" sub="Announcements and calls from the organizers" />
      {messages.length === 0 ? (
        <Card><Empty icon={<Mail size={20} strokeWidth={1.5} />} title="No messages yet">Urgent calls also appear as a notice wherever you are in the app</Empty></Card>
      ) : (
        <div className="stack gap-12" style={{ maxWidth: 820 }}>
          {messages.map((m) => (
            <Card key={m.id} className={m.priority === "urgent" && !m.acked ? "enter" : ""}>
              <div className="card-body stack">
                <div className="row between top">
                  <div className="stack tight">
                    <div className="row wrap">
                      {m.priority !== "info" ? <Badge tone={m.priority === "urgent" ? "warn" : "accent"}>{m.priority}</Badge> : null}
                      {m.kind === "review_call" ? <Badge>review call</Badge> : null}
                      <h3>{m.title}</h3>
                    </div>
                    <span className="small muted">{m.sender_name ?? "Organizers"} · {ago(m.created_at)}</span>
                  </div>
                  {m.acked ? <Badge tone="ok"><Check size={12} strokeWidth={1.5} /> acknowledged{m.acked_by ? ` by ${m.acked_by}` : ""}</Badge> : null}
                </div>
                {m.body ? <Markdown>{m.body}</Markdown> : null}
                {m.requires_ack && !m.acked ? (
                  <div className="row">
                    <Input className="input-sm" placeholder="Optional reply, like “on our way”" value={notes[m.id] ?? ""} onChange={(e) => setNotes({ ...notes, [m.id]: e.target.value })} maxLength={280} />
                    <Button size="sm" variant="primary" loading={ack.isPending && ack.variables?.id === m.id} onClick={() => ack.mutate({ id: m.id, note: notes[m.id] ?? "" })}>
                      Acknowledge
                    </Button>
                  </div>
                ) : null}
              </div>
            </Card>
          ))}
        </div>
      )}
    </Page>
  );
}

export function StandingsTable({ standings, highlight }: { standings: Standings; highlight?: string | null }) {
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th className="num" style={{ width: 64 }}>Rank</th>
            <th>Team</th>
            {standings.rounds.map((r) => (
              <th key={r.id} className="num">{r.name} <span className="muted">· {r.weight}%</span></th>
            ))}
            <th className="num">Score</th>
          </tr>
        </thead>
        <tbody>
          {standings.rows.map((row) => (
            <tr key={row.team_id} className={row.team_id === highlight ? "selected" : ""}>
              <td className="num mono">{row.rank ?? "—"}</td>
              <td>
                <span className="row">
                  <span className="truncate" style={{ fontWeight: row.rank === 1 ? 500 : 400 }}>{row.team_name}</span>
                  {row.eliminated_in ? <span className="small muted">out after {row.eliminated_in}</span> : null}
                  {row.status !== "active" ? <Badge tone="danger">{row.status}</Badge> : null}
                </span>
              </td>
              {standings.rounds.map((r) => (
                <td key={r.id} className="num mono dim">{score(row.by_round[r.id])}</td>
              ))}
              <td className="num mono">{score(row.score, 2)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function LeaderboardPage() {
  const { event } = useEventCtx();
  const { data, error, isLoading } = useApi<{ standings: Standings | null; my_team_id: string | null }>(`${apiBase(event.id)}/p/leaderboard`);
  if (isLoading) return <Loading />;
  if (error) return <Page><ErrorState error={error} /></Page>;
  const standings = data?.standings;
  return (
    <Page>
      <PageHead
        title="Leaderboard"
        sub={standings ? (standings.provisional ? "Provisional: only rounds whose results are published are counted" : `Final results, published ${when(standings.published_at)}`) : undefined}
      >
        {event.public_leaderboard ? (
          <a className="btn btn-secondary" href={`/board/${event.slug}`} target="_blank" rel="noreferrer">
            <MonitorUp {...ICON} /> Projector view
          </a>
        ) : null}
      </PageHead>
      <Card>
        {standings && standings.rows.length ? <StandingsTable standings={standings} highlight={data?.my_team_id} /> : <Empty title="No results published yet">Organizers publish results after each round is reviewed</Empty>}
      </Card>
    </Page>
  );
}

export function PublicBoard() {
  const { slug } = useParams();
  const { data, error, isLoading } = useApi<{ event: EventInfo; standings: Standings | null }>(`/api/public/events/${slug}/leaderboard`, { refetchInterval: 20_000 });
  if (isLoading) return <Loading />;
  if (error || !data) return <div className="board"><ErrorState error={error} /></div>;
  const rows = data.standings?.rows.filter((r) => r.rank !== null) ?? [];
  return (
    <div className="board">
      <div className="board-head">
        <div className="stack tight">
          <span className="secondary">{data.standings?.provisional === false ? "Final standings" : "Standings so far"}</span>
          <h1>{data.event.name}</h1>
        </div>
        <span className="muted mono">{data.standings ? `updated ${ago(data.standings.computed_at)}` : ""}</span>
      </div>
      {rows.length ? (
        <div className="board-rows">
          {rows.slice(0, 12).map((row) => (
            <div key={row.team_id} className={`board-row ${row.rank === 1 ? "first" : ""}`}>
              <span className="rank">{String(row.rank).padStart(2, "0")}</span>
              <span className="team">{row.team_name}</span>
              <span className="score">{score(row.score, 1)}</span>
            </div>
          ))}
        </div>
      ) : (
        <Empty title="Results will appear here once published" />
      )}
    </div>
  );
}
