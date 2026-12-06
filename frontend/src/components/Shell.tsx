import { createContext, useContext, useState, type ReactNode } from "react";
import { NavLink, Outlet, useNavigate, useParams } from "react-router-dom";
import {
  Activity,
  BookOpen,
  ClipboardList,
  Cog,
  FileClock,
  Gauge,
  GitCommitHorizontal,
  LayoutGrid,
  LifeBuoy,
  ListChecks,
  LogOut,
  Mail,
  Medal,
  Menu,
  Moon,
  ScrollText,
  ServerCog,
  ShieldAlert,
  Sun,
  Trophy,
  UserRound,
  Users,
  Scale,
  ArrowLeftRight,
} from "lucide-react";
import { useApi } from "@/api";
import { useAuth, useTheme } from "@/auth";
import { Button, Dot, ErrorState, EventStatusPill, ICON, Loading } from "@/components/ui";
import { duration, serverNow, syncClock, useNow } from "@/lib/format";
import { useEventStream, type StreamState } from "@/realtime";
import type { EventDetail, EventInfo, Role } from "@/types";

interface EventCtx {
  event: EventInfo;
  role: Role;
  teamId: string | null;
  isOwner: boolean;
  base: string;
  stream: StreamState;
}

const Ctx = createContext<EventCtx | null>(null);

export function useEventCtx(): EventCtx {
  const value = useContext(Ctx);
  if (!value) throw new Error("useEventCtx outside of an event");
  return value;
}

interface NavEntry {
  to: string;
  label: string;
  icon: ReactNode;
  count?: number;
  alert?: boolean;
  end?: boolean;
}

function navFor(role: Role, base: string, counts: { help: number; flags: number }, published: boolean): { label?: string; items: NavEntry[] }[] {
  const icon = (C: typeof Gauge) => <C {...ICON} />;
  if (role === "organizer" || role === "volunteer") {
    const live: NavEntry[] = [
      { to: `${base}/org`, label: "Command center", icon: icon(Gauge), end: true },
      { to: `${base}/org/teams`, label: "Teams", icon: icon(Users) },
      { to: `${base}/org/help`, label: "Help desk", icon: icon(LifeBuoy), count: counts.help, alert: counts.help > 0 },
      { to: `${base}/org/messages`, label: "Messages", icon: icon(Mail) },
    ];
    if (role === "volunteer") return [{ items: live }];
    return [
      { items: live },
      {
        label: "Scoring",
        items: [
          { to: `${base}/org/evaluations`, label: "AI evaluation", icon: icon(Activity) },
          { to: `${base}/org/integrity`, label: "Integrity", icon: icon(ShieldAlert), count: counts.flags, alert: counts.flags > 0 },
          { to: `${base}/org/rounds`, label: "Rounds and judging", icon: icon(Scale) },
          { to: `${base}/org/standings`, label: "Standings", icon: icon(Trophy) },
        ],
      },
      {
        label: "Setup",
        items: [
          { to: `${base}/org/problems`, label: "Problem statements", icon: icon(BookOpen) },
          { to: `${base}/org/rubrics`, label: "Rubrics", icon: icon(ListChecks) },
          { to: `${base}/org/people`, label: "People and invites", icon: icon(UserRound) },
          { to: `${base}/org/settings`, label: "Event settings", icon: icon(Cog) },
        ],
      },
      {
        label: "Operations",
        items: [
          { to: `${base}/org/system`, label: "Workers and jobs", icon: icon(ServerCog) },
          { to: `${base}/org/audit`, label: "Audit log", icon: icon(ScrollText) },
        ],
      },
    ];
  }
  if (role === "judge") {
    return [
      {
        items: [
          { to: `${base}/judge`, label: "My assignments", icon: icon(ClipboardList), end: true },
          { to: `${base}/messages`, label: "Messages", icon: icon(Mail) },
          { to: `${base}/leaderboard`, label: "Leaderboard", icon: icon(Trophy) },
        ],
      },
    ];
  }
  return [
    {
      items: [
        { to: `${base}/team`, label: "Dashboard", icon: icon(LayoutGrid), end: true },
        { to: `${base}/team/setup`, label: "Team and repository", icon: icon(Users) },
        { to: `${base}/team/timeline`, label: "Progress timeline", icon: icon(GitCommitHorizontal) },
        { to: `${base}/messages`, label: "Messages", icon: icon(Mail) },
        { to: `${base}/leaderboard`, label: "Leaderboard", icon: icon(Trophy) },
        ...(published ? [{ to: `${base}/team/feedback`, label: "Feedback", icon: icon(Medal) }] : []),
      ],
    },
  ];
}

function Countdown({ event }: { event: EventInfo }) {
  const now = useNow(1000);
  if (event.status !== "live" || !event.hack_ends_at) return null;
  const left = Date.parse(event.hack_ends_at) + (event.freeze_grace_seconds ?? 0) * 1000 - now;
  return (
    <span className="row gap-4 nowrap" title="Time until submissions close">
      <FileClock {...ICON} className="muted" />
      <span className="clock small">{left > 0 ? duration(left) : "closing"}</span>
    </span>
  );
}

function StreamIndicator({ state }: { state: StreamState }) {
  const label = state === "live" ? "Live" : state === "connecting" ? "Reconnecting" : "Offline";
  return (
    <span className="row gap-4 small muted nowrap" title="Realtime connection">
      <Dot tone={state === "live" ? "live" : state === "connecting" ? "warn" : "danger"} />
      {label}
    </span>
  );
}

export function EventShell() {
  const { eventId } = useParams();
  const { data, error, isLoading } = useApi<EventDetail>(eventId ? `/api/events/${eventId}` : null);
  if (isLoading) return <Loading />;
  if (error || !data) return <div className="page"><ErrorState error={error} /></div>;
  return <EventShellInner detail={data} />;
}

function EventShellInner({ detail }: { detail: EventDetail }) {
  const { event, role } = detail;
  const base = `/e/${event.id}`;
  const stream = useEventStream(event.id, role, detail.team_id);
  const staff = role === "organizer" || role === "volunteer";
  const overview = useApi<{ help: Record<string, number>; flags_open: Record<string, number>; server_time: string }>(staff ? `${base.replace("/e/", "/api/events/")}/org/overview` : null, { refetchInterval: 30_000 });
  if (overview.data?.server_time) syncClock(overview.data.server_time);
  const helpCount = (overview.data?.help?.open ?? 0) + (overview.data?.help?.claimed ?? 0);
  const flagCount = Object.values(overview.data?.flags_open ?? {}).reduce((a, b) => a + b, 0);
  const groups = navFor(role, base, { help: helpCount, flags: flagCount }, event.status === "results_published" || event.status === "archived");
  const { user, logout, memberships } = useAuth();
  const [theme, toggleTheme] = useTheme();
  const [open, setOpen] = useState(false);
  const navigate = useNavigate();

  return (
    <Ctx.Provider value={{ event, role, teamId: detail.team_id, isOwner: detail.is_owner, base, stream }}>
      <div className="shell">
        <aside className={`sidebar ${open ? "open" : ""}`} onClick={() => setOpen(false)}>
          <div className="brand">
            <span className="brand-mark">C</span>
            Citadel
          </div>
          <div className="event-switch">
            <span className="name truncate" title={event.name}>{event.name}</span>
            <span className="small muted">{role === "organizer" ? (detail.is_owner ? "Owner" : "Organizer") : role[0].toUpperCase() + role.slice(1)}</span>
          </div>
          {groups.map((group, i) => (
            <div key={i}>
              {group.label ? <div className="nav-label">{group.label}</div> : <div style={{ height: 8 }} />}
              <nav className="nav">
                {group.items.map((item) => (
                  <NavLink key={item.to} to={item.to} end={item.end} className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`}>
                    {item.icon}
                    <span className="truncate">{item.label}</span>
                    {item.count ? <span className={`count ${item.alert ? "alert" : ""}`}>{item.count}</span> : null}
                  </NavLink>
                ))}
              </nav>
            </div>
          ))}
          <div className="sidebar-foot">
            {memberships.length > 1 ? (
              <button className="nav-item" style={{ border: 0, background: "transparent", cursor: "pointer", width: "100%" }} onClick={() => navigate("/")}>
                <ArrowLeftRight {...ICON} />
                All events
              </button>
            ) : null}
            <NavLink to="/profile" className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`}>
              <UserRound {...ICON} />
              <span className="truncate">{user?.full_name ?? "Profile"}</span>
            </NavLink>
            <button className="nav-item" style={{ border: 0, background: "transparent", cursor: "pointer", width: "100%" }} onClick={toggleTheme}>
              {theme === "dark" ? <Sun {...ICON} /> : <Moon {...ICON} />}
              {theme === "dark" ? "Light theme" : "Dark theme"}
            </button>
            <button className="nav-item" style={{ border: 0, background: "transparent", cursor: "pointer", width: "100%" }} onClick={logout}>
              <LogOut {...ICON} />
              Sign out
            </button>
          </div>
        </aside>
        <div className="main">
          <header className="topbar">
            <Button variant="ghost" size="sm" className="menu-button" aria-label="Menu" onClick={() => setOpen((v) => !v)} icon={<Menu {...ICON} />} />
            <div className="crumbs grow">
              <strong className="truncate">{event.name}</strong>
            </div>
            <Countdown event={event} />
            <EventStatusPill status={event.status} />
            <StreamIndicator state={stream} />
          </header>
          <Outlet />
        </div>
      </div>
    </Ctx.Provider>
  );
}

export function Page({ children }: { children: ReactNode }) {
  return <main className="page enter">{children}</main>;
}

export function apiBase(eventId: string): string {
  return `/api/events/${eventId}`;
}

export { serverNow };
