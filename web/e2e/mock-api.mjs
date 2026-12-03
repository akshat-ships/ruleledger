// A stand-in for the Ruleledger API with synthetic data. It refuses any request without the
// bearer token the web app's proxy must attach, and records what it received at /__calls.
import { createServer } from "node:http";

const TOKEN = "Bearer e2e-dev-token";
const W = "/v1/workspaces/ap";
const calls = [];
const polls = {};
let role = "owner";
const decided = new Set();

const preview = (id) => ({
  decision_digest: id === "cand-1" ? "a".repeat(64) : "b".repeat(64),
  proposed_statement: id === "cand-1" ? "Price tolerance is 2% of line value." : "Vendor bank changes need a call-back to the number on file.",
  candidate: [id === "cand-1" ? "claim-1" : "claim-2", "x", "2026-05-01T00:00:00+00:00", null],
  applicability: {},
  passages: [{ source_id: "manual:memo", revision_id: "r1", locator: "line:3", title: "AP Controller memo", citation: null,
               text: "From 1 May 2026 the price tolerance is 2% of line value." }],
  source_ranks: [["manual:memo", 2]],
  overlaps: id === "cand-1" ? [{ version_id: "v0", statement: "Price tolerance is 1% of line value.", valid_from: "2026-01-01T00:00:00+00:00", valid_to: null, relation: "unclear" }] : [],
  recommendation: id === "cand-1"
    ? { action: "replace", reason: "A more authoritative source states a newer rule for the same period.", replaces_version_id: "v0",
        assessments: [{ version_id: "v0", status: "superseded", reason: "Replaced by the memo from 1 May 2026." }], conflicts: [] }
    : { action: "owner_decision", reason: "High-risk topic.", replaces_version_id: null, assessments: [], conflicts: [] },
  policy: id === "cand-1" ? { allowed: true, requires: "any_reviewer", risk: "normal", reasons: [] }
    : { allowed: false, requires: "topic_owner", risk: "high", reasons: ["Vendor bank details is a high-risk topic owned by priya."] },
});

const citation = (n, statement, citationLabel, title) => ({
  n, version_id: `v${n}`, statement, citation: citationLabel, title, locator: `line:${n * 4}`, source_id: `manual:${title}`,
  sources: 1, scope: n === 2 ? { client: "Northwind" } : {}, valid_from: "2026-05-01T00:00:00+00:00", valid_to: null,
});

const answered = (question) => ({
  status: "answered",
  answer: {
    card: {
      kind: question.includes("check") ? "calculation" : "answer", question, as_of: new Date().toISOString(), known_at: new Date().toISOString(),
      rule_text: question.includes("check") ? "Within tolerance [1]" : "Price tolerance is 2% of line value. [1] Northwind has its own cap. [2]",
      citations: [citation(1, "Price tolerance is 2% of line value.", "§5.2 Price tolerance", "AP-SOP"),
                  citation(2, "Northwind cap is Rs 800 per line.", "§2 Client terms", "Northwind-memo")],
      older_sources: [{ version_id: "v0", statement: "Price tolerance is 1% of line value.", citation: "§5.2 Price tolerance", title: "AP-SOP-v3",
        valid_from: "2025-01-01", valid_to: "2026-05-01T00:00:00+00:00", superseded_by: "v1", label: "No longer applies from 2026-05-01; replaced by [1]" }],
      calculation: question.includes("check") ? { family: "price", decision: "Within tolerance", passed: true, exception_code: null, next_owner: null,
        working: [{ label: "Excess on line", value: "₹400" }, { label: "Limit (lower of the two)", value: "₹500" }], result: {}, notes: [], calculation_id: "c1" } : null,
      route: null,
    },
  },
});

const changes = [
  { change_id: "pub-2", claim_id: "c1", topic: "Price tolerance", label: "percent of line value", applicability: "{}", version_id: "v1",
    statement: "Price tolerance is 2% of line value.", effective_from: "2026-05-01T00:00:00+00:00", effective_to: null,
    previous_statement: "Price tolerance is 1% of line value.", kind: "changed", approved_by: "priya", published_at: "2026-04-20T10:00:00+00:00",
    risk: "high", acknowledged_at: null },
  { change_id: "pub-1", claim_id: "c2", topic: "Payments", label: "run days", applicability: "{}", version_id: "v9",
    statement: "Payments run on Fridays.", effective_from: "2026-01-01T00:00:00+00:00", effective_to: null, previous_statement: null,
    kind: "new", approved_by: "priya", published_at: "2026-01-02T10:00:00+00:00", risk: "normal", acknowledged_at: "2026-01-03T10:00:00+00:00" },
];

function send(res, status, body) {
  res.writeHead(status, { "Content-Type": "application/json" });
  res.end(JSON.stringify(body));
}

createServer(async (req, res) => {
  const url = new URL(req.url, "http://mock");
  if (url.pathname === "/__calls") return send(res, 200, calls);
  if (url.pathname === "/__reset") { decided.clear(); role = "owner"; calls.length = 0; return send(res, 200, {}); }
  if (url.pathname === "/__role") { role = url.searchParams.get("role") ?? "owner"; return send(res, 200, { role }); }
  let body = "";
  for await (const chunk of req) body += chunk;
  calls.push({ method: req.method, path: url.pathname + url.search, auth: req.headers.authorization ?? null, body: body ? JSON.parse(body) : null });
  if (req.headers.authorization !== TOKEN) return send(res, 401, { detail: "Not authenticated" });
  const p = url.pathname;
  if (p === `${W}/me`) return send(res, 200, { principal_id: role === "owner" ? "owner" : "ravi", role, workspace_id: "ap" });
  if (p === `${W}/governance/pending`) return send(res, 200, { candidates: ["cand-1", "cand-2"].filter((c) => !decided.has(c)), questions: decided.has("q-1") ? [] : ["q-1"] });
  const cand = /\/governance\/candidates\/([^/]+)(\/decision)?$/.exec(p);
  if (cand) {
    if (!cand[2]) return send(res, 200, preview(cand[1]));
    const b = JSON.parse(body);
    if (b.decision_digest !== preview(cand[1]).decision_digest || (b.approve && !preview(cand[1]).policy.allowed)) return send(res, 404, { detail: "Governance action unavailable" });
    decided.add(cand[1]);
    return send(res, 200, { status: b.approve ? "approved" : "rejected", publication_id: b.approve ? "pub-9" : null });
  }
  if (p === `${W}/governance/questions/q-1`) return send(res, 200, { question: "Does the 2% tolerance apply to Contoso?", valid_at: "x", known_at: "x", context: {} });
  if (/\/governance\/questions\/q-1\/(reply|resolution)$/.test(p)) { decided.add("q-1"); return send(res, 201, { submission_id: "s-9" }); }
  if (p === `${W}/governance/proposals`) return send(res, 200, { proposals: [{ proposal_id: "prop-1", kind: "rule", statement: "Payments run on Fridays.",
    source_id: "manual:sop", revision_id: "r1", locator: "line:12", quote: "Payments are released in the Friday run.", effective_date_hint: "2026-06-01" }] });
  if (p === `${W}/governance/proposals/prop-1/mapping-hints`) return send(res, 200, { hints: [{ claim_id: "claim-pay", label: "run days", score: 0.5 }] });
  if (p === `${W}/governance/catalog`) return send(res, 201, { claim_id: "claim-new" });
  if (p === `${W}/governance/proposals/prop-1/candidate`) return send(res, 201, { candidate_id: "cand-9" });
  if (p === `${W}/governance/submissions` && req.method === "GET") return send(res, 200, { submissions: [{ submission_id: "sub-1", kind: "expert_reply", job_id: "j",
    author_id: "priya", title: "Expert reply: Does the 2% apply to Contoso?", messages: ["Does the 2% apply to Contoso?", "Yes, there is no client exception."],
    submitted_at: "2026-12-01T10:00:00+00:00" }] });
  if (/\/governance\/submissions\/sub-1\/decision$/.test(p)) return send(res, 200, { status: "accepted", upload_id: "up-1" });
  if (p === `${W}/governance/review-queue`) return send(res, 200, { reviews: [{ candidate_id: "cand-2", reviewer_id: "ravi", risk: "high", requires: "topic_owner",
    reviewer_allowed: false, due_at: "2026-11-28T10:00:00+00:00", overdue: true, waiting_hours: 90 }] });
  if (p === `${W}/capture/questions`) return send(res, 200, { questions: [
    { key: "subject", label: "About", ask: "Who or what is this about?", required: true },
    { key: "habit", label: "Habit", ask: "What do they do that a newcomer would not expect?", required: true },
    { key: "trigger", label: "How to spot it", ask: "How do you spot it?", required: false },
    { key: "what_to_do", label: "What to do", ask: "What should someone do when they see it?", required: true },
    { key: "evidence", label: "How you know", ask: "How do you know, and since when?", required: false }] });
  if (p === `${W}/capture/know-how`) return send(res, 201, { submission_id: "s-1", status: "waiting for owner" });
  if (p === `${W}/questions/escalated`) return send(res, 200, { questions: [{ job_id: "j", question: "Is TDS deducted on Contoso freight?", expert_id: "priya",
    review_status: "resolved", escalated_at: "2026-12-01T10:00:00+00:00", reply: "waiting for owner" }] });
  if (p === `${W}/answers` && req.method === "POST") {
    const id = `job-${calls.length}`;
    polls[id] = { question: JSON.parse(body).question, seen: 0 };
    return send(res, 202, { job_id: id });
  }
  const poll = /^\/v1\/workspaces\/ap\/answers\/([^/]+)$/.exec(p);
  if (poll && polls[poll[1]]) {
    const job = polls[poll[1]];
    if (job.seen++ < 1) return send(res, 200, { status: "running" });
    if (job.question.includes("Contoso")) {
      return send(res, 200, { status: "needs_review", not_covered: { kind: "not_covered", question: job.question, as_of: new Date().toISOString(),
        message: "No approved rule in this workspace answers this question.", detail: null, route: { role: "Tax Desk", reason: "Tax questions go to the Tax Desk." } } });
    }
    return send(res, 200, answered(job.question));
  }
  if (p === `${W}/governance/reviewers`) return send(res, 200, { reviewers: [{ reviewer_id: "priya", role: "reviewer" }] });
  if (/\/governance\/questions\/[^/]+\/escalation$/.test(p)) return send(res, 201, { status: "assigned" });
  if (p === `${W}/changes`) return send(res, 200, { changes });
  if (/^\/v1\/workspaces\/ap\/changes\/[^/]+\/acknowledgement$/.test(p)) return send(res, 200, { status: "acknowledged" });
  if (/\/governance\/changes\/[^/]+\/acknowledgements$/.test(p)) {
    return send(res, 200, { change_id: "pub-2", risk: "high", notified: 4, acknowledged: 1, outstanding: ["meena", "ravi", "arjun"] });
  }
  if (p === `${W}/notification-preferences`) {
    return req.method === "GET" ? send(res, 200, { mode: "daily_digest", channel: "email", following: [], contacts: [] }) : send(res, 200, JSON.parse(body));
  }
  if (p === `${W}/subscriptions`) return send(res, 200, JSON.parse(body));
  return send(res, 404, { detail: "Not found" });
}).listen(Number(process.env.MOCK_PORT ?? 4010), "127.0.0.1");
