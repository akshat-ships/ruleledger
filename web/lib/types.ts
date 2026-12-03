/** Shapes the Ruleledger API returns as open objects (see backend domain/answer_card.py and persistence/changes.py). */

export interface Citation {
  n: number;
  version_id: string;
  statement: string;
  citation: string | null; // "§5.2 Price tolerance"
  title: string | null;
  locator: string | null;
  source_id: string | null;
  sources: number;
  scope: Record<string, string>;
  valid_from: string | null;
  valid_to: string | null;
}

export interface OlderSource {
  version_id: string;
  statement: string;
  citation: string | null;
  title: string | null;
  valid_from: string | null;
  valid_to: string | null;
  superseded_by: string;
  label: string;
}

export interface Calculation {
  family: string;
  decision: string;
  passed: boolean;
  exception_code: string | null;
  next_owner: string | null;
  working: { label: string; value: string }[];
  result: Record<string, unknown>;
  notes: string[];
  calculation_id: string;
}

export interface Route {
  role: string;
  reason?: string;
}

export interface AnswerCard {
  kind: "answer" | "calculation";
  question: string;
  as_of: string;
  known_at: string;
  rule_text: string;
  citations: Citation[];
  older_sources: OlderSource[];
  calculation: Calculation | null;
  route: Route | null;
}

export interface NotCoveredCard {
  kind: "not_covered";
  question: string;
  as_of: string;
  message: string;
  detail: string | null;
  route: Route | null;
}

export type AnswerPoll =
  | { status: "queued" | "running" | "failed" }
  | { status: "answered"; answer: { card: AnswerCard } }
  | { status: "needs_review"; not_covered: NotCoveredCard };

export interface Me {
  principal_id: string;
  role: "employee" | "reviewer" | "owner";
  workspace_id: string;
}

export interface Change {
  change_id: string;
  claim_id: string;
  topic: string;
  label: string;
  applicability: string;
  version_id: string;
  statement: string;
  effective_from: string;
  effective_to: string | null;
  previous_statement: string | null;
  previous_hidden?: boolean;
  kind: "new" | "changed";
  approved_by: string;
  published_at: string;
  risk: "normal" | "high";
  acknowledged_at: string | null;
}

export interface AcknowledgementReport {
  change_id: string;
  risk: string;
  notified: number;
  acknowledged: number;
  outstanding: string[];
}

export type Action = "publish" | "replace" | "corroborate" | "reject" | "practice_tip" | "owner_decision";

export interface CandidatePreview {
  decision_digest: string;
  proposed_statement: string;
  candidate: [string, string, string, string | null, ...unknown[]]; // claim_id, statement, valid_from, valid_to, ...
  applicability: Record<string, string>;
  passages: { source_id: string; revision_id: string; locator: string; text: string | null; citation: string | null; title: string | null }[];
  source_ranks: [string, number | null][];
  overlaps: { version_id: string; statement: string; valid_from: string; valid_to: string | null; relation: string }[];
  recommendation: {
    action: Action;
    reason: string;
    replaces_version_id: string | null;
    assessments: { version_id: string; status: string; reason: string }[];
    conflicts: { kind: string; version_id: string; reason: string; authoritative: string }[];
  };
  policy: { allowed: boolean; requires: string; risk: string; reasons: string[] };
}

export interface QuestionPreview {
  job_id?: string;
  question: string;
  [key: string]: unknown;
}

export interface Proposal {
  proposal_id: string;
  kind: string;
  statement: string;
  source_id: string;
  revision_id: string;
  locator: string;
  quote: string;
  effective_date_hint: string | null;
}

export interface Hint {
  claim_id: string;
  label: string;
  score?: number;
}

export interface Reviewer {
  reviewer_id: string;
  role: string;
}

export interface Submission {
  submission_id: string;
  kind: "expert_reply" | "know_how";
  job_id: string | null;
  author_id: string;
  title: string;
  messages: string[];
  submitted_at: string;
}

export interface QueueItem {
  candidate_id: string;
  reviewer_id: string;
  risk: string;
  requires: string;
  reviewer_allowed: boolean;
  due_at: string;
  overdue: boolean;
  waiting_hours: number;
}

export interface CaptureQuestion {
  key: "subject" | "habit" | "trigger" | "what_to_do" | "evidence";
  label: string;
  ask: string;
  required: boolean;
}

export interface Escalated {
  job_id: string;
  question: string;
  expert_id: string;
  review_status: string;
  escalated_at: string;
  reply: string;
}
