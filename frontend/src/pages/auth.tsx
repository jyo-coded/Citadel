import { useState, type FormEvent, type ReactNode } from "react";
import { Link, Navigate, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowRight, CalendarClock, LogIn, MapPin } from "lucide-react";
import { api, ApiError, useApi } from "@/api";
import { useAuth } from "@/auth";
import { Button, Card, Desk, Empty, ErrorState, EventStatusPill, Field, ICON, Input, Loading, Notice } from "@/components/ui";
import { when } from "@/lib/format";
import type { EventInfo, Membership } from "@/types";

function AuthLayout({ children, aside }: { children: ReactNode; aside?: ReactNode }) {
  return (
    <div className="auth">
      <div className="auth-side">
        <div className="brand">
          <span className="brand-mark">C</span>
          Citadel
        </div>
        {aside ?? (
          <div>
            <h1>Run the floor, score the code, call the winners</h1>
            <p>
              Teams report progress and call for help from their desk. Organizers see every desk, every push and every request on one board.
              Judges score presentations; a local model reads every repository against the organizers' standard.
            </p>
          </div>
        )}
        <FloorSketch />
      </div>
      <div className="auth-main">{children}</div>
    </div>
  );
}

/** A small, quiet preview of the organizer floor board — the product's own moment. */
function FloorSketch() {
  const tiles = [
    { desk: "A-01", name: "Nexus", state: "" },
    { desk: "A-02", name: "Orbit", state: "help" },
    { desk: "A-03", name: "Cipher", state: "" },
    { desk: "A-04", name: "Bytewise", state: "claimed" },
    { desk: "B-01", name: "Halcyon", state: "" },
    { desk: "B-02", name: "Lattice", state: "" },
    { desk: "B-03", name: "Firewall Five", state: "flagged" },
    { desk: "B-04", name: "Quorum", state: "" },
  ];
  const pulses = [[1, 0, 1, 1, 0, 1], [0, 1, 0, 0, 1, 0], [1, 1, 1, 0, 1, 1], [0, 0, 1, 1, 1, 0], [1, 0, 0, 1, 0, 1], [1, 1, 0, 1, 1, 1], [0, 1, 1, 0, 0, 1], [1, 0, 1, 0, 1, 1]];
  return (
    <div className="floor" style={{ gridTemplateColumns: "repeat(4, minmax(0, 1fr))", maxWidth: 520 }} aria-hidden>
      {tiles.map((t, i) => (
        <div key={t.desk} className={`floor-tile ${t.state}`} style={{ cursor: "default" }}>
          <span className="desk" style={{ alignSelf: "flex-start" }}>{t.desk}</span>
          <span className="name">{t.name}</span>
          <div className="meta">
            <div className="pulse-bar">
              {pulses[i].map((on, j) => (
                <span key={j} className={on ? "on" : ""} style={{ height: 4 + ((i + j) % 3) * 4 }} />
              ))}
            </div>
            <span>{t.state === "help" ? "help" : t.state === "claimed" ? "on it" : `${(i * 7 + 3) % 40} c`}</span>
          </div>
        </div>
      ))}
    </div>
  );
}

function errorText(error: unknown): string | null {
  return error instanceof ApiError ? error.message : error ? "Something went wrong." : null;
}

export function LoginPage() {
  const { user, refresh } = useAuth();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const next = params.get("next") || "/";
  if (user) return <Navigate to={next} replace />;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.post("/api/auth/login", { email, password });
      await refresh();
      navigate(next, { replace: true });
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <AuthLayout>
      <form className="auth-card" onSubmit={submit}>
        <div>
          <h2>Sign in</h2>
          <p className="caption">Use the account you created for this event</p>
        </div>
        {error ? <Notice tone="danger">{error}</Notice> : null}
        <Field label="Email">
          <Input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoFocus />
        </Field>
        <Field label="Password" hint="Forgot it? Ask an organizer at the help desk for a reset link">
          <Input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
        </Field>
        <Button variant="primary" size="lg" block loading={busy} icon={<LogIn {...ICON} />}>
          Sign in
        </Button>
        <p className="caption">
          New here? <Link to={`/register${params.get("next") ? `?next=${encodeURIComponent(next)}` : ""}`}>Create an account</Link>
        </p>
      </form>
    </AuthLayout>
  );
}

export function RegisterPage() {
  const { user, refresh } = useAuth();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const [form, setForm] = useState({ full_name: "", email: "", password: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const next = params.get("next") || "/";
  if (user) return <Navigate to={next} replace />;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.post("/api/auth/register", form);
      await refresh();
      navigate(next, { replace: true });
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <AuthLayout>
      <form className="auth-card" onSubmit={submit}>
        <div>
          <h2>Create your account</h2>
          <p className="caption">Use the email you registered with for the event</p>
        </div>
        {error ? <Notice tone="danger">{error}</Notice> : null}
        <Field label="Full name">
          <Input autoComplete="name" required value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} autoFocus />
        </Field>
        <Field label="Email">
          <Input type="email" autoComplete="email" required value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
        </Field>
        <Field label="Password" hint="At least 10 characters">
          <Input type="password" autoComplete="new-password" required minLength={10} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
        </Field>
        <Button variant="primary" size="lg" block loading={busy}>
          Create account
        </Button>
        <p className="caption">
          Already have one? <Link to={`/login${params.get("next") ? `?next=${encodeURIComponent(next)}` : ""}`}>Sign in</Link>
        </p>
      </form>
    </AuthLayout>
  );
}

export function ResetPage() {
  const { token } = useParams();
  const navigate = useNavigate();
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.post("/api/auth/reset", { token, new_password: password });
      navigate("/login", { replace: true });
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <AuthLayout>
      <form className="auth-card" onSubmit={submit}>
        <div>
          <h2>Choose a new password</h2>
          <p className="caption">This link works once and expires two hours after it was issued</p>
        </div>
        {error ? <Notice tone="danger">{error}</Notice> : null}
        <Field label="New password" hint="At least 10 characters">
          <Input type="password" autoComplete="new-password" required minLength={10} value={password} onChange={(e) => setPassword(e.target.value)} autoFocus />
        </Field>
        <Button variant="primary" size="lg" block loading={busy}>
          Save password
        </Button>
      </form>
    </AuthLayout>
  );
}

interface InvitePreview {
  role: string;
  label: string | null;
  problem: string | null;
  event: EventInfo;
}

export function JoinPage() {
  const { token } = useParams();
  const { user, refresh } = useAuth();
  const navigate = useNavigate();
  const client = useQueryClient();
  const { data, error, isLoading } = useApi<InvitePreview>(`/api/public/invites/${token}`);
  const [busy, setBusy] = useState(false);
  const [joinError, setJoinError] = useState<string | null>(null);
  if (isLoading) return <Loading />;
  if (error || !data)
    return (
      <AuthLayout>
        <div className="auth-card">
          <h2>Invite not found</h2>
          <ErrorState error={error} />
        </div>
      </AuthLayout>
    );
  const next = `/join/${token}`;
  const accept = async () => {
    setBusy(true);
    setJoinError(null);
    try {
      const result = await api.post<{ event_id: string; role: string }>(`/api/invites/${token}/accept`);
      await refresh();
      client.invalidateQueries();
      navigate(`/e/${result.event_id}`, { replace: true });
    } catch (err) {
      setJoinError(errorText(err));
    } finally {
      setBusy(false);
    }
  };
  const roleName = data.role === "participant" ? "participant" : data.role;
  return (
    <AuthLayout
      aside={
        <div>
          <EventStatusPill status={data.event.status} />
          <h1 style={{ marginTop: 16 }}>{data.event.name}</h1>
          {data.event.tagline ? <p>{data.event.tagline}</p> : null}
          <div className="stack" style={{ marginTop: 24 }}>
            {data.event.hack_starts_at ? (
              <span className="row secondary">
                <CalendarClock {...ICON} /> {when(data.event.hack_starts_at)} to {when(data.event.hack_ends_at)}
              </span>
            ) : null}
            {data.event.venue ? (
              <span className="row secondary">
                <MapPin {...ICON} /> {data.event.venue}
              </span>
            ) : null}
          </div>
        </div>
      }
    >
      <div className="auth-card">
        <div>
          <h2>Join as {roleName}</h2>
          <p className="caption">{data.event.name}</p>
        </div>
        {data.problem ? <Notice tone="warn">{data.problem}</Notice> : null}
        {joinError ? <Notice tone="danger">{joinError}</Notice> : null}
        {user ? (
          <>
            <p className="secondary">
              Signed in as <strong>{user.email}</strong>
            </p>
            <Button variant="primary" size="lg" block loading={busy} disabled={!!data.problem} onClick={accept} icon={<ArrowRight {...ICON} />}>
              Join event
            </Button>
          </>
        ) : (
          <>
            <Button variant="primary" size="lg" block onClick={() => navigate(`/register?next=${encodeURIComponent(next)}`)}>
              Create an account to join
            </Button>
            <Button variant="secondary" size="lg" block onClick={() => navigate(`/login?next=${encodeURIComponent(next)}`)}>
              I already have an account
            </Button>
          </>
        )}
      </div>
    </AuthLayout>
  );
}

export function HomePage() {
  const { user, memberships } = useAuth();
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (memberships.length === 1 && !user?.is_platform_admin) return <Navigate to={`/e/${memberships[0].event_id}`} replace />;
  const create = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const event = await api.post<{ id: string }>("/api/events", { name });
      window.location.assign(`/e/${event.id}/org/settings`);
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  };
  return (
    <main className="page enter" style={{ maxWidth: 960, margin: "0 auto" }}>
      <div className="page-head">
        <div>
          <h1>Your events</h1>
          <p className="sub">Signed in as {user?.email}</p>
        </div>
      </div>
      {memberships.length === 0 ? (
        <Card>
          <Empty title="You are not part of an event yet">Open the join link your organizers shared to join an event.</Empty>
        </Card>
      ) : (
        <Card>
          <div className="list">
            {memberships.map((m: Membership) => (
              <div key={m.event_id} className="list-item clickable" onClick={() => navigate(`/e/${m.event_id}`)}>
                <div className="grow stack tight">
                  <span style={{ fontWeight: 500 }}>{m.name}</span>
                  <span className="small muted">
                    {m.role}
                    {m.via_admin ? " · platform admin" : ""} · {m.hack_starts_at ? when(m.hack_starts_at) : "dates not set"}
                  </span>
                </div>
                <EventStatusPill status={m.status} />
                <ArrowRight {...ICON} className="muted" />
              </div>
            ))}
          </div>
        </Card>
      )}
      {user?.is_platform_admin ? (
        <Card className="enter">
          <form className="card-body stack" onSubmit={create}>
            <h3>Create an event</h3>
            {error ? <Notice tone="danger">{error}</Notice> : null}
            <div className="row">
              <Input placeholder="CyberShield 2026 Hackathon" value={name} onChange={(e) => setName(e.target.value)} required minLength={3} />
              <Button variant="primary" loading={busy}>
                Create
              </Button>
            </div>
            <p className="caption">Starts in draft with a default AI standard, a judge rubric and two rounds you can edit</p>
          </form>
        </Card>
      ) : null}
    </main>
  );
}

export function ProfilePage() {
  const { user, refresh } = useAuth();
  const [form, setForm] = useState({
    full_name: user?.full_name ?? "",
    phone: user?.phone ?? "",
    institution: user?.institution ?? "",
    program: user?.program ?? "",
    graduation_year: user?.graduation_year ? String(user.graduation_year) : "",
    github_username: user?.github_username ?? "",
  });
  const [pw, setPw] = useState({ current_password: "", new_password: "" });
  const [message, setMessage] = useState<{ tone: "accent" | "danger"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await api.patch("/api/auth/me", { ...form, graduation_year: form.graduation_year ? Number(form.graduation_year) : null });
      await refresh();
      setMessage({ tone: "accent", text: "Profile saved" });
    } catch (err) {
      setMessage({ tone: "danger", text: errorText(err) ?? "Could not save" });
    } finally {
      setBusy(false);
    }
  };
  const changePassword = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await api.post("/api/auth/me/password", pw);
      setPw({ current_password: "", new_password: "" });
      setMessage({ tone: "accent", text: "Password changed; other devices were signed out" });
    } catch (err) {
      setMessage({ tone: "danger", text: errorText(err) ?? "Could not change the password" });
    }
  };
  const set = (key: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value });
  return (
    <main className="page enter" style={{ maxWidth: 880, margin: "0 auto" }}>
      <div className="page-head">
        <div>
          <h1>Profile</h1>
          <p className="sub">{user?.email}</p>
        </div>
        <Link to="/" className="btn btn-secondary">Back to events</Link>
      </div>
      {message ? <div style={{ marginBottom: 16 }}><Notice tone={message.tone}>{message.text}</Notice></div> : null}
      <Card>
        <form className="card-body stack loose" onSubmit={save}>
          <div className="grid cols-2">
            <Field label="Full name"><Input value={form.full_name} onChange={set("full_name")} required /></Field>
            <Field label="Phone" hint="So organizers can reach you at your desk"><Input value={form.phone} onChange={set("phone")} inputMode="tel" /></Field>
            <Field label="Institution"><Input value={form.institution} onChange={set("institution")} /></Field>
            <Field label="Program"><Input value={form.program} onChange={set("program")} placeholder="B.Tech CSE" /></Field>
            <Field label="Graduation year"><Input value={form.graduation_year} onChange={set("graduation_year")} inputMode="numeric" /></Field>
            <Field label="GitHub username" hint="Links your commits to you on the team timeline"><Input className="mono" value={form.github_username} onChange={set("github_username")} /></Field>
          </div>
          <div className="row end">
            <Button variant="primary" loading={busy}>Save profile</Button>
          </div>
        </form>
      </Card>
      <Card>
        <form className="card-body stack" onSubmit={changePassword}>
          <h3>Change password</h3>
          <div className="grid cols-2">
            <Field label="Current password"><Input type="password" value={pw.current_password} onChange={(e) => setPw({ ...pw, current_password: e.target.value })} required /></Field>
            <Field label="New password"><Input type="password" value={pw.new_password} minLength={10} onChange={(e) => setPw({ ...pw, new_password: e.target.value })} required /></Field>
          </div>
          <div className="row end"><Button variant="secondary">Change password</Button></div>
        </form>
      </Card>
      <p className="caption" style={{ marginTop: 16 }}>Desk numbers like <Desk value="B-14" /> are assigned by organizers on event day</p>
    </main>
  );
}
