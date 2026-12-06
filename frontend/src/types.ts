export type Role = "organizer" | "volunteer" | "judge" | "participant";
export type EventStatus = "draft" | "registration" | "live" | "submission_closed" | "results_published" | "archived";

export interface User {
  id: string;
  email: string;
  full_name: string;
  phone: string | null;
  institution: string | null;
  program: string | null;
  graduation_year: number | null;
  github_username: string | null;
  is_platform_admin: boolean;
}

export interface Membership {
  event_id: string;
  slug: string;
  name: string;
  status: EventStatus;
  role: Role;
  is_owner: boolean;
  team_id: string | null;
  hack_starts_at: string | null;
  hack_ends_at: string | null;
  via_admin?: boolean;
}

export interface EventInfo {
  id: string;
  slug: string;
  name: string;
  tagline: string | null;
  description: string | null;
  external_url: string | null;
  venue: string | null;
  timezone: string;
  status: EventStatus;
  hack_starts_at: string | null;
  hack_ends_at: string | null;
  went_live_at: string | null;
  frozen_at: string | null;
  published_at: string | null;
  team_min_size: number;
  team_max_size: number;
  help_quota: number;
  help_cooldown_minutes: number;
  timeline_interval_minutes: number;
  required_profile_fields: string[];
  leaderboard_enabled: boolean;
  public_leaderboard: boolean;
  lock_teams_on_live: boolean;
  lock_ps_on_live: boolean;
  freeze_grace_seconds: number;
  // organizer-only
  help_escalate_minutes?: number;
  auto_freeze?: boolean;
  require_allowlist?: boolean;
  share_judge_feedback?: boolean;
  share_ai_report?: boolean;
  show_repo_health?: boolean;
  judges_see_ai_scores?: boolean;
  tie_breakers?: string[];
  eval_depth?: "quick" | "standard" | "deep";
  checkpoint_evals?: boolean;
  checkpoint_interval_minutes?: number;
  baseline_repo_urls?: string[];
  eval_model?: string | null;
  eval_model_digest?: string | null;
}

export interface EventDetail {
  event: EventInfo;
  role: Role;
  is_owner: boolean;
  team_id: string | null;
}

export interface HelpRequest {
  id: string;
  team_id: string;
  team_name: string | null;
  desk: string | null;
  category: string;
  message: string | null;
  status: "open" | "claimed" | "resolved" | "cancelled";
  created_at: string;
  claimed_by_name: string | null;
  claimed_at: string | null;
  resolved_at: string | null;
  resolution: string | null;
  counts_against_quota: boolean;
  escalated_at: string | null;
}

export interface TimelineEntry {
  id: string;
  kind: "update" | "system";
  title: string;
  body: string;
  author_name: string | null;
  slot_index: number | null;
  commit_count: number;
  additions: number;
  deletions: number;
  commit_to: string | null;
  created_at: string;
}

export interface CommitInfo {
  sha: string;
  author_name: string;
  message: string;
  authored_at: string;
  first_seen_at: string;
  additions: number;
  deletions: number;
  counted_additions: number;
  files_changed: number;
  is_merge: boolean;
  is_member: boolean;
}

export interface InboxMessage {
  id: string;
  kind: "announcement" | "review_call" | "direct";
  priority: "info" | "important" | "urgent";
  audience: string;
  title: string;
  body: string;
  requires_ack: boolean;
  created_at: string;
  sender_name: string | null;
  read: boolean;
  acked: boolean;
  acked_by: string | null;
}

export interface StandingsRow {
  team_id: string;
  team_name: string;
  status: string;
  score: number | null;
  rank: number | null;
  stage: number;
  eliminated_in: string | null;
  by_round: Record<string, number | null>;
  judge_total: number | null;
  ai_total: number | null;
}

export interface Standings {
  rounds: { id: string; name: string; kind: string; weight: number; status: string; published: boolean; advance_count: number | null }[];
  rows: StandingsRow[];
  tie_breakers: string[];
  computed_at: string;
  provisional: boolean;
  version?: number;
  published_at?: string;
}

export interface Criterion {
  id?: string;
  key: string;
  title: string;
  description: string;
  weight: number;
  method: string;
  anchors: string[];
}

export interface Rubric {
  id: string;
  name: string;
  kind: "ai" | "judge";
  description: string | null;
  scale_min: number;
  scale_max: number;
  locked: boolean;
  criteria: Criterion[];
}

export interface Round {
  id: string;
  name: string;
  kind: "ai" | "judge";
  position: number;
  weight: number;
  rubric_id: string | null;
  status: "draft" | "open" | "closed" | "finalized";
  opens_at: string | null;
  closes_at: string | null;
  assignment_mode: "all" | "per_team" | "panel";
  judges_per_team: number;
  slot_minutes: number | null;
  schedule_start_at: string | null;
  normalization: "none" | "zscore" | "bias";
  advance_count: number | null;
  advance_basis: "round" | "cumulative";
  results_published: boolean;
  computed_at: string | null;
  stats: Record<string, any> | null;
  progress?: { total: number; submitted: number };
}

export interface Problem {
  id: string;
  code: string;
  title: string;
  description: string;
  track: string | null;
  max_teams: number | null;
  is_active?: boolean;
  required_paths: string[];
  expected_stack: string[];
  evaluator_notes?: string | null;
  teams: number;
  full?: boolean;
  features: { id?: string; title: string; description: string; weight: number; hints?: string[] }[];
}

export interface Flag {
  id: string;
  team_id: string | null;
  team_name: string | null;
  other_team_id: string | null;
  other_team_name: string | null;
  kind: string;
  severity: "info" | "warning" | "critical";
  title: string;
  details: Record<string, any>;
  status: "open" | "dismissed" | "confirmed";
  review_note: string | null;
  created_at: string;
}
