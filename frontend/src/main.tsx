import "@fontsource/ibm-plex-sans/400.css";
import "@fontsource/ibm-plex-sans/500.css";
import "@fontsource/ibm-plex-sans/600.css";
import "@fontsource/ibm-plex-mono/400.css";
import "@fontsource/ibm-plex-mono/500.css";
import "./styles.css";

import { StrictMode, type ReactElement } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Link, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ApiError } from "@/api";
import { AuthProvider, RequireAuth, applyInitialTheme } from "@/auth";
import { EventShell, useEventCtx } from "@/components/Shell";
import { ToastProvider } from "@/components/toast";
import { Empty } from "@/components/ui";
import { HomePage, JoinPage, LoginPage, ProfilePage, RegisterPage, ResetPage } from "@/pages/auth";
import { JudgeHome, ScorePage } from "@/pages/judge";
import { FeedbackPage, ParticipantDashboard, TeamSetupPage, TimelinePage } from "@/pages/participant";
import { LeaderboardPage, MessagesPage, PublicBoard } from "@/pages/shared";
import { HelpDeskPage, MessagesAdminPage, OverviewPage, TeamsPage } from "@/pages/org/live";
import { EvaluationsPage, IntegrityPage, RoundDetailPage, RoundsPage, StandingsPage } from "@/pages/org/scoring";
import { PeoplePage, ProblemsPage, RubricsPage, SettingsPage } from "@/pages/org/setup";
import { AuditPage, SystemPage } from "@/pages/org/ops";

applyInitialTheme();

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      refetchOnWindowFocus: true,
      retry: (count, error) => !(error instanceof ApiError && error.status >= 400 && error.status < 500) && count < 2,
    },
  },
});

function RoleHome() {
  const { role } = useEventCtx();
  if (role === "organizer" || role === "volunteer") return <Navigate to="org" replace />;
  if (role === "judge") return <Navigate to="judge" replace />;
  return <Navigate to="team" replace />;
}

function StaffOnly({ children, organizer }: { children: ReactElement; organizer?: boolean }) {
  const { role } = useEventCtx();
  const allowed = organizer ? role === "organizer" : role === "organizer" || role === "volunteer";
  return allowed ? children : <Navigate to=".." replace />;
}

function RoleOnly({ children, role: required }: { children: ReactElement; role: string }) {
  const { role } = useEventCtx();
  return role === required ? children : <Navigate to=".." replace />;
}

function StaffMessages() {
  const { role } = useEventCtx();
  return role === "organizer" || role === "volunteer" ? <Navigate to="../org/messages" replace /> : <MessagesPage />;
}

function NotFound() {
  return (
    <main className="page">
      <Empty title="This page does not exist">
        <Link to="/">Back to your events</Link>
      </Empty>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <BrowserRouter>
          <AuthProvider>
            <Routes>
              <Route path="/login" element={<LoginPage />} />
              <Route path="/register" element={<RegisterPage />} />
              <Route path="/reset/:token" element={<ResetPage />} />
              <Route path="/join/:token" element={<JoinPage />} />
              <Route path="/board/:slug" element={<PublicBoard />} />
              <Route path="/" element={<RequireAuth><HomePage /></RequireAuth>} />
              <Route path="/profile" element={<RequireAuth><ProfilePage /></RequireAuth>} />
              <Route path="/e/:eventId" element={<RequireAuth><EventShell /></RequireAuth>}>
                <Route index element={<RoleHome />} />
                <Route path="org" element={<StaffOnly><OverviewPage /></StaffOnly>} />
                <Route path="org/teams" element={<StaffOnly><TeamsPage /></StaffOnly>} />
                <Route path="org/help" element={<StaffOnly><HelpDeskPage /></StaffOnly>} />
                <Route path="org/messages" element={<StaffOnly><MessagesAdminPage /></StaffOnly>} />
                <Route path="org/evaluations" element={<StaffOnly organizer><EvaluationsPage /></StaffOnly>} />
                <Route path="org/integrity" element={<StaffOnly organizer><IntegrityPage /></StaffOnly>} />
                <Route path="org/rounds" element={<StaffOnly organizer><RoundsPage /></StaffOnly>} />
                <Route path="org/rounds/:roundId" element={<StaffOnly organizer><RoundDetailPage /></StaffOnly>} />
                <Route path="org/standings" element={<StaffOnly organizer><StandingsPage /></StaffOnly>} />
                <Route path="org/problems" element={<StaffOnly organizer><ProblemsPage /></StaffOnly>} />
                <Route path="org/rubrics" element={<StaffOnly organizer><RubricsPage /></StaffOnly>} />
                <Route path="org/people" element={<StaffOnly organizer><PeoplePage /></StaffOnly>} />
                <Route path="org/settings" element={<StaffOnly organizer><SettingsPage /></StaffOnly>} />
                <Route path="org/system" element={<StaffOnly organizer><SystemPage /></StaffOnly>} />
                <Route path="org/audit" element={<StaffOnly organizer><AuditPage /></StaffOnly>} />
                <Route path="judge" element={<RoleOnly role="judge"><JudgeHome /></RoleOnly>} />
                <Route path="judge/:assignmentId" element={<RoleOnly role="judge"><ScorePage /></RoleOnly>} />
                <Route path="team" element={<RoleOnly role="participant"><ParticipantDashboard /></RoleOnly>} />
                <Route path="team/setup" element={<RoleOnly role="participant"><TeamSetupPage /></RoleOnly>} />
                <Route path="team/timeline" element={<RoleOnly role="participant"><TimelinePage /></RoleOnly>} />
                <Route path="team/feedback" element={<RoleOnly role="participant"><FeedbackPage /></RoleOnly>} />
                <Route path="messages" element={<StaffMessages />} />
                <Route path="leaderboard" element={<LeaderboardPage />} />
                <Route path="*" element={<NotFound />} />
              </Route>
              <Route path="*" element={<NotFound />} />
            </Routes>
          </AuthProvider>
        </BrowserRouter>
      </ToastProvider>
    </QueryClientProvider>
  </StrictMode>,
);
