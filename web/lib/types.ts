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

/** Why an answer attempt failed (ADR-122). */
export type AnswerFailure = "ai_unavailable" | "ai_busy" | "ai_limit" | "ai_off" | "error";

export interface AnswerService { state: "ok" | "unavailable" | "limit" | "off" | "delayed"; since?: string; waiting_seconds?: number }

export type AnswerPoll =
  | { status: "queued" | "running"; retrying?: AnswerFailure; attempts?: number }
  | { status: "failed"; reason?: AnswerFailure }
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
  kind: "new" | "changed" | "retired";
  approved_by: string;
  approved_by_name?: string | null;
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
  people?: { principal_id: string; relied_on_it: boolean; asked_again_at?: string | null }[];
  /** Did the change land: questions answered from this rule before and since, and who asked again after relying on the old rule. */
  landing?: { days: number; questions_before: number; questions_since: number; days_since: number; relied: number; asked_again_count: number };
}

export type Action = "publish" | "replace" | "corroborate" | "reject" | "practice_tip" | "owner_decision" | "retire";

export interface CandidatePreview {
  decision_digest: string;
  proposed_statement: string;
  candidate: [string, string, string, string | null, ...unknown[]]; // claim_id, statement, valid_from, valid_to, ...
  applicability: Record<string, string>;
  /** ocr_confidence: set when the passage was read from a scan or photo (weakest word, 0-100). */
  passages: { source_id: string; revision_id: string; locator: string; text: string | null; citation: string | null; title: string | null; ocr_confidence?: number | null }[];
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
  chain?: ChainProgress | null;
  routing?: ChangeRouting | null;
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
  source_title?: string | null;
  revision_id: string;
  locator: string;
  quote: string;
  effective_date_hint: string | null;
  /** The words that said when, e.g. "from Monday"; resolved to effective_date_hint against the sent time. */
  effective_phrase?: string | null;
  effective_basis?: "stated" | "resolved" | "ambiguous" | "unresolved";
  effective_note?: string | null;
  effective_reference?: string | null;
  /** Change case: the same change said elsewhere, grouped under this proposal. */
  case_id?: string | null;
  first_mention_at?: string | null;
  mentions?: Mention[];
  contradictions?: number;
  /** Why the source looks like instructions to an AI system; shown to the owner, never a reason to drop it. */
  warnings?: string[];
  /** Set when the quoted passage was read from a scan or photo by OCR: its weakest word's confidence (0-100). */
  ocr_confidence?: number | null;
}

export interface Mention {
  proposal_id: string;
  statement: string;
  source_id: string;
  source_title?: string | null;
  revision_id: string;
  locator: string;
  quote: string;
  case_relation: "supports" | "restates" | "contradicts";
  effective_date_hint: string | null;
  effective_phrase: string | null;
  effective_reference: string | null;
}

export interface Hint {
  claim_id: string;
  label: string;
  score?: number;
}

export interface Reviewer {
  reviewer_id: string;
  role: string;
  name?: string | null;
  department?: string | null;
  job_title?: string | null;
}

/** A person offered by a picker (M38): names, departments and job titles come from Microsoft Entra. */
export interface PersonOption {
  principal_id: string;
  role: string;
  name: string | null;
  department: string | null;
  job_title: string | null;
}

/** How a step chooses its approvers: named people, or from the organisation with the named people as fallback. */
export type MembersFrom = "fixed" | "manager" | "skip_manager" | "department";

export interface Submission {
  submission_id: string;
  kind: "expert_reply" | "know_how" | "forwarded_message" | "meeting_transcript";  // forwarded: "Send to Ruleledger"; transcript: a meeting the app was added to
  job_id: string | null;
  author_id: string;
  author_name?: string | null;
  title: string;
  messages: string[];
  submitted_at: string;
}

export interface QueueItem {
  candidate_id: string;
  topic?: string | null;
  rule?: string | null;
  reviewer_id: string;
  reviewer_name?: string | null;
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
  expert_name?: string | null;
  review_status: string;
  escalated_at: string;
  reply: string;
}

/* ---------------------------------------------------------------- sources (owners) */

export interface Revision {
  source_id: string;
  revision_id: string;
  received_at: string;
  parse_status: string;
  parse_attempts: number;
  error_code: string | null;
  extraction_status: string;
  /** Who may read it: connected sources follow the provider; uploads follow the owner's choice. */
  audience: "connection" | "undecided" | "owners" | "reviewers" | "workspace";
  title?: string | null;  // the upload's title, the connection's name, or the forwarding address
  kind?: string | null;   // Upload, Email, Teams channel, Slack channel, ...
}

export type TriageLabel = "decision" | "proposal" | "practice" | "discussion" | "question" | "noise" | "spoof";

export interface TriageUnit {
  unit: string;
  blocks: number;
  text: string;
  truncated: boolean;
  sender: string | null;
  label: TriageLabel | null;
  reason: string | null;
  question: string | null;
  method: "rule" | "model" | "owner" | null;
  decided_by: string | null;
  extracted: boolean;
}

export interface Upload {
  upload_id: string;
  title: string;
  media_type: string;
  size_bytes: number;
  submitted_at: string;
  status: string;
  screening_status: "pending" | "clean" | "blocked" | "unavailable";
  review_status: "not_assigned" | "assigned" | "approved_for_release" | "rejected";
  receipt_id: string | null;
  scan_job_status: string;
  scan_attempts: number;
}

export interface UploadPreview {
  upload_id: string;
  receipt_id: string;
  title: string;
  media_type: string;
  content: string | null;
  binary: boolean;
  size_bytes: number;
  content_sha256: string;
}

export interface EditDraft {
  change_id: string;
  source_id: string;
  source_title?: string | null;
  revision_id: string;
  locator: string;
  original_text: string;
  proposed_text: string;
  summary: string;
  problems: string[];
  diff: ["equal" | "delete" | "insert", string][];
  created_at: string;
}

/* ---------------------------------------------------------------- setup (owners) */

export type Applicability = "*" | Record<string, string>;

export interface SetupTopic {
  topic_id: string;
  label: string;
  risk: "normal" | "high";
  risk_basis: string;
  rationale: string | null;
  owners: { principal_id: string; principal_name?: string | null; applicability: Applicability }[];
}

export interface Setup {
  topics: SetupTopic[];
  review_targets: { high_risk_days: number; normal_days: number };
  members: { principal_id: string; principal_name?: string | null; role: "employee" | "reviewer" | "owner"; contacts: { channel: string; address: string }[] }[];
}

export interface Entity {
  id: string;
  canonical_name: string;
  aliases: string[];
}

export interface Suggestion {
  parameter: string;
  topic: string;
  label: string;
  proposals: number;
  examples: string[];
  suggested_scope: Record<string, string>;
  existing: { claim_id: string; scope: Record<string, string> }[];
}

/** Approval chains (who must agree before the final reviewer publishes). */
export interface ChainStepProgress {
  position: number;
  name: string;
  status: "waiting" | "active" | "approved" | "rejected";
  required: number;
  approvals: number;
  members: string[];
  external: boolean;
  delegates: Record<string, string>;
  /** M38: how this step chose its approvers, and for this change whether the organisation or the fallback named them. */
  members_from?: MembersFrom;
  resolved_from?: "structure" | "fallback" | null;
  due_at?: string | null;
  overdue?: boolean;
  votes: { principal_id: string; approve: boolean; at: string; on_behalf_of: string | null; via?: "app" | "link" | "shared_link" }[];
}

export interface ChainProgress {
  chain_id: string;
  status: "in_progress" | "approved" | "rejected";
  started_at: string;
  /** Names by principal ID: people from the directory, client approvers as "Name (Company)". */
  people?: Record<string, string>;
  steps: ChainStepProgress[];
}

export interface ApprovalItem {
  candidate_id: string;
  step: string;
  acting_for: string | null;
  due_at: string | null;
  overdue: boolean;
}

export interface ApprovalPreview {
  candidate_id: string;
  step: string;
  acting_for: string | null;
  statement: string;
  valid_from: string;
  valid_to: string | null;
  submitted_by: string;
  applicability: Record<string, string>;
  passages: CandidatePreview["passages"];
  chain: ChainProgress;
  decision_digest: string;
}

export interface ChainStepDefinition {
  position: number;
  name: string;
  members: string[];
  required: number;
  deadline_days: number;
  escalate_to: string | null;
  external: boolean;
  share_evidence: boolean;
  members_from?: MembersFrom;
}

export interface ChainDefinition {
  chain_id: string;
  risk: "normal" | "high";
  name: string;
  created_by: string;
  created_at: string;
  people?: Record<string, string>;
  steps: ChainStepDefinition[];
  applies_to?: ChangeSize[];
}

/** The kinds of change a chain can apply to (ADR-120). "wording" is only ever an owner's declaration. */
export type ChangeSize = "new" | "change" | "wording" | "retirement";

export interface ChangeRouting {
  change_size: ChangeSize;
  declared_by: string | null;
  declared_by_name?: string;
  chain_id: string | null;
  chain_name: string | null;
  risk: "normal" | "high" | null;
  routed: "chain" | "not_applicable" | "no_chain";
}

export interface ClientApprover {
  principal_id: string;
  display_name: string;
  company: string;
  email: string;
  added_at: string;
}

/** What a client approver sees through their link. */
export interface LinkPreview {
  approver: string;
  company: string;
  step: string;
  due_at: string | null;
  expires_at: string;
  statement: string;
  valid_from: string;
  valid_to: string | null;
  applicability: Record<string, string>;
  passages: CandidatePreview["passages"];
  evidence_shared: boolean;
  decision_digest: string;
}

/** Lead time per rule change (owner report). Hours are calendar hours. */
export interface LeadTimeChange {
  change_id: string;
  statement: string;
  said_at: string;
  noticed_at: string | null;
  staged_at: string;
  published_at: string;
  lead_hours: number;
  waited_longest: string | null;
  segments: { name: string; hours: number | null }[];
  notified: number;
  acknowledged: number;
  adopted_at: string | null;
}

export interface LeadTimeReport {
  days: number;
  since: string;
  summary: {
    published: number;
    lead_hours_median: number | null;
    lead_hours_p90: number | null;
    within_one_day: number | null;
    segment_hours_median: Record<string, number>;
    waited_longest: Record<string, number>;
    adopted_share: number | null;
  };
  changes: LeadTimeChange[];
  in_flight: { candidate_id: string; statement: string; said_at: string; age_hours: number; waiting_on: string[] }[];
  not_yet_proposed: { open_cases: number; oldest_said_at: string | null };
}

/** A published rule the background scan thinks needs the owner: its sources were replaced, or it disagrees with another rule. */
export interface Finding {
  id: string;
  kind: "outdated_source" | "value_disagreement";
  reason: string;
  first_seen: string;
  label: string | null;
  version_id: string;
  statement: string;
  valid_from: string;
  valid_to: string | null;
  current: boolean;
  other_version_id: string | null;
  other_statement: string | null;
  other_valid_from: string | null;
  other_valid_to: string | null;
  other_current: boolean | null;
}

/** A question someone asked in a connected channel or mailbox (owner view; input for filling gaps). */
export interface AskedQuestion { source_id: string; revision_id: string; unit: string; question: string; asked_at: string; title: string | null }

/** One of my own notifications: a change, or a recall when an answer I got relied on the earlier rule. */
export interface MyNotification extends Omit<Change, "acknowledged_at"> {
  notification_id: string;
  notification_kind: "change" | "recall";
  notified_at: string;
  delivery: string;
  your_question?: string;
}

export interface AuditEntry { recorded_at: string; stream: "governance" | "review" | "publication"; action: string; actor: string;
  subject_type: string; subject_id: string; details: Record<string, unknown> }

export interface ApprovalAlert { candidate_id: string; step: string; kind: "opened" | "reminder" | "escalation"; due_at: string | null;
  raised_at: string; notify: string[] }

/* ---------------------------------------------------------------- organization administration (M23) */

export interface AdminAccount {
  kind: "teams" | "slack" | "google" | "entra" | "other";
  scope: string | null;  // Teams tenant or Slack workspace ID
  subject: string;
  active: boolean;
}

export interface AdminPerson {
  principal_id: string;
  name?: string | null;
  active: boolean;
  suspended: boolean;
  suspension_reason: string | null;
  suspended_at: string | null;
  admin: boolean;
  provisioned: boolean;
  workspaces: { workspace_id: string; workspace_name?: string; role: "employee" | "reviewer" | "owner"; active: boolean }[];
  accounts: AdminAccount[];
}

export interface AdminGroups {
  workspaces: string[];
  workspace_names?: Record<string, string>;
  groups: { group_id: string; name: string; members: number; mappings: { workspace_id: string; role: "employee" | "reviewer" | "owner" }[] }[];
}

/** One connection or forwarding address, and how long what came in through it and never became part of a rule is kept (M55). */
export interface SourceRetention {
  kind: "connection" | "forwarding_address";
  target_id: string;
  workspace_id: string;
  workspace_name?: string;
  label: string;
  source_kind: string;
  active: boolean;
  unused_days: number | null;  // null: keep everything
  set_by: string | null;
  set_by_name?: string | null;
  set_at: string | null;
}

export interface RetentionPolicy {
  answer_days: number;
  notification_days: number;
  rejected_upload_days: number;
  set_by: string;
  set_by_name?: string | null;
  set_at: string;
}

export type Operations = Record<string, number | null>;

/** Which model each AI step used recently, its provider and where it was processed, from metered calls (ADR-127). */
export interface AiProcessing {
  days: number;
  models: { stage: "embedding" | "rerank" | "generate" | "verify" | "extract"; model_id: string; calls: number; failed: number;
    last_used_at: string; provider: string | null; location: string | null }[];
}

/** An item the model proposed that could not be checked against the text (ADR-105). */
export interface ExtractionDrop {
  drop_id: string;
  source_id: string;
  source_title?: string | null;
  revision_id: string;
  locator: string | null;
  kind: string | null;
  statement: string | null;
  reason: string;
  reason_text: string;
  created_at: string;
  passage: string | null;
  warnings: string[];
}

export interface DropMeasures {
  days: number;
  items_proposed: number;
  items_dropped: number;
  surfaced: number;
  judged_real: number;
  judged_not_a_change: number;
}

/** Owner measures of answer trust (ADR-107). Counts only. */
export interface AnswerTrustWeek {
  week_start: string;
  answered: number;
  helpful: number;
  not_right: number;
  published: number;
  not_right_share: number | null;
}

export interface AnswerTrust {
  days: number;
  answers: { answered: number; not_covered: number; failed: number; not_covered_share: number | null };
  feedback: { helpful: number; not_right: number; rated_share: number | null; not_right_share: number | null };
  experts: { replied: number; median_hours: number | null; p90_hours: number | null; waiting: number; oldest_waiting_hours: number | null };
  weeks: AnswerTrustWeek[];
}

/** People from Microsoft Entra (directory sync, M37). */
export interface DirectoryRun {
  run_id: string;
  trigger: "schedule" | "admin";
  actor: string;
  started_at: string;
  finished_at: string | null;
  status: "running" | "succeeded" | "failed";
  users_seen: number;
  users_added: number;
  users_updated: number;
  users_retired: number;
  groups_synced: number;
  error: string | null;
}

export interface DirectoryStatus {
  configured: boolean;
  runs: DirectoryRun[];
  people: number;
  active: number;
  health: { no_department: number; no_manager: number; no_email: number };
  departments: { name: string; people: number }[];
  groups: { entra_group_id: string; name: string; members: number; synced_as: string | null }[];
}

export interface DirectoryPerson {
  principal_id: string;
  name: string;
  email: string | null;
  department: string | null;
  job_title: string | null;
  active: boolean;
  source: "scim" | "directory";
  manager: string | null;
}

/** M49: what happened to what I sent in, and to the changes I put forward. */
export type ProposalStage = "waiting_to_send" | "in_approval" | "final_review" | "published" | "not_approved" | "corroborated";

export interface ProposalChange {
  candidate_id: string;
  statement: string | null;  // null when the person can't open the source behind it
  retirement: boolean;
  size: ChangeSize | null;
  proposed_at: string;
  stage: ProposalStage;
  step?: string;
  waiting_on: string[];  // names
  due_at: string | null;
  reason: string | null;
  at: string | null;
  new?: boolean;  // has news the person hasn't looked at yet
}

export interface SentItem {
  id: string;
  kind: "message" | "meeting" | "expert_reply" | "know_how" | "upload";
  title: string;
  sent_at: string;
  status: "waiting_owner" | "not_taken" | "checking" | "read";
  decided_by: string | null;
  decided_by_name?: string;
  decided_at: string | null;
  note: string | null;
  found_waiting: number;
  extraction?: "reading" | "done" | null;  // whether finding rules in it is still going on (M58)
  changes: ProposalChange[];
  new?: boolean;
}

export interface MyProposals { days: number; sent: SentItem[]; changes: ProposalChange[]; unseen?: number }

/** M50: the Value page. */
export type ValueMetric = "lookup_minutes" | "expert_questions_per_week" | "decision_to_live_days" | "rework_per_month";

export interface ValueComparison {
  metric: ValueMetric;
  label: string;
  before: number | null;
  basis: string | null;
  measured_on: string | null;
  now: number | null;
  now_source: "ruleledger" | "owner" | null;
  now_measured_on: string | null;
  change: number | null;
  now_note?: string;
  estimate?: { hours_saved: number; formula: string };
}

export interface ValueReport {
  days: number;
  since: string;
  until: string;
  funnel: {
    messages_read: number; documents_read: number; set_aside_as_noise: number; possible_changes: number; questions_in_chat: number;
    proposals_found: number; sent_for_review: number; approved_live: number; not_approved: number; conflicts_flagged: number; outdated_flagged: number;
  };
  outcomes: {
    answered_from_rules: number; not_covered: number; sent_to_experts: number; rated_helpful: number; rated_not_right: number;
    helpful_share: number | null; published_with_timeline: number; decision_to_live_hours_median: number | null; live_within_one_day: number | null;
  };
  comparison: ValueComparison[];
}
