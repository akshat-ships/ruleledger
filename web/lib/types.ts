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
