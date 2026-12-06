import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { invalidateMatching } from "@/api";
import { useToast } from "@/components/toast";
import type { Role } from "@/types";

/** Which cached queries each realtime event makes stale (matched as path fragments). */
const INVALIDATES: Record<string, string[]> = {
  "help.": ["/org/help", "/org/overview", "/org/teams", "/p/dashboard", "/p/help"],
  "message.": ["/messages", "/org/messages", "/p/dashboard"],
  "team.": ["/org/teams", "/org/overview", "/p/dashboard", "/org/members"],
  "repo.": ["/org/teams", "/org/overview", "/p/dashboard", "/p/team/commits", "/p/team/timeline"],
  "timeline.": ["/p/team/timeline", "/org/teams", "/p/dashboard", "/org/overview"],
  "evaluation.": ["/org/evaluations", "/org/overview", "/org/teams"],
  "integrity.": ["/org/integrity", "/org/overview", "/org/teams"],
  "round.": ["/org/rounds", "/judge/assignments", "/org/standings", "/p/dashboard"],
  "standings.": ["/org/standings", "/p/leaderboard", "/p/feedback"],
  "schedule.": ["/p/dashboard"],
  "member.": ["/org/members", "/org/overview"],
  "problems.": ["/problems"],
  "event.": [""],
};

export type StreamState = "connecting" | "live" | "offline";

interface StreamEvent {
  type: string;
  payload: Record<string, any>;
}

function notify(title: string, body?: string) {
  if (typeof Notification !== "undefined" && Notification.permission === "granted" && document.visibilityState !== "visible") {
    try {
      new Notification(title, { body, tag: title });
    } catch {
      /* some browsers only allow notifications from a service worker */
    }
  }
}

export function useEventStream(eventId: string | undefined, role: Role | undefined, teamId?: string | null): StreamState {
  const client = useQueryClient();
  const toast = useToast();
  const [state, setState] = useState<StreamState>("connecting");
  const roleRef = useRef(role);
  roleRef.current = role;

  useEffect(() => {
    if (!eventId) return;
    const source = new EventSource(`/api/events/${eventId}/stream`, { withCredentials: true });
    setState("connecting");
    source.onopen = () => setState("live");
    source.onerror = () => setState(source.readyState === EventSource.CLOSED ? "offline" : "connecting");
    source.onmessage = (message) => {
      let event: StreamEvent;
      try {
        event = JSON.parse(message.data);
      } catch {
        return;
      }
      if (event.type === "hello") {
        setState("live");
        return;
      }
      if (event.type === "resync") {
        invalidateMatching(client, []);
        return;
      }
      if (event.type === "session.expired") {
        window.location.assign("/login");
        return;
      }
      const match = Object.entries(INVALIDATES).find(([prefix]) => event.type.startsWith(prefix));
      if (match) invalidateMatching(client, match[1]);
      const staff = roleRef.current === "organizer" || roleRef.current === "volunteer";
      const p = event.payload ?? {};
      switch (event.type) {
        case "help.created":
          if (staff) {
            const where = p.desk ? ` at desk ${p.desk}` : "";
            toast.show({ title: `${p.team_name ?? "A team"} needs help${where}`, body: p.category, tone: "warn" });
            notify(`${p.team_name ?? "A team"} needs help${where}`, p.category);
          }
          break;
        case "help.escalated":
          if (staff) {
            toast.show({ title: `Still waiting: ${p.team_name ?? "a team"}${p.desk ? ` (${p.desk})` : ""}`, body: "Nobody has picked this request up yet", tone: "warn", sticky: true });
            notify(`Still waiting: ${p.team_name ?? "a team"}`);
          }
          break;
        case "help.updated":
          if (!staff && p.status === "claimed") toast.show({ title: `${p.claimed_by_name ?? "An organizer"} is on the way`, tone: "ok" });
          if (!staff && p.status === "resolved") toast.show({ title: "Help request resolved", tone: "ok" });
          break;
        case "message.created":
          if (!staff) {
            toast.show({ title: p.title, body: p.requires_ack ? "Please acknowledge in Messages" : undefined, tone: p.priority === "urgent" ? "warn" : "info", sticky: p.priority === "urgent" });
            notify(p.title);
          }
          break;
        case "integrity.flag":
          if (staff && p.severity === "critical") toast.show({ title: "Critical integrity flag", body: p.title, tone: "danger" });
          break;
        case "event.status":
          toast.show({ title: STATUS_TOAST[p.status] ?? "The event status changed", tone: "info" });
          break;
        case "standings.published":
          toast.show({ title: "Final results are published", tone: "ok" });
          break;
        default:
          break;
      }
    };
    return () => source.close();
  }, [eventId, teamId, client, toast]); // reconnect when the team changes so team-scoped events arrive

  return state;
}

const STATUS_TOAST: Record<string, string> = {
  registration: "Registration is open",
  live: "Hacking has started",
  submission_closed: "Submissions are closed",
  results_published: "Results are published",
};
