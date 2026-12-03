// A stand-in for the Ruleledger API with synthetic data. It refuses any request without the
// bearer token the web app's proxy must attach, and records what it received at /__calls.
import { createServer } from "node:http";

const TOKEN = "Bearer e2e-dev-token";
const W = "/v1/workspaces/ap";
const calls = [];
const polls = {};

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
  let body = "";
  for await (const chunk of req) body += chunk;
  calls.push({ method: req.method, path: url.pathname + url.search, auth: req.headers.authorization ?? null, body: body ? JSON.parse(body) : null });
  if (req.headers.authorization !== TOKEN) return send(res, 401, { detail: "Not authenticated" });
  const p = url.pathname;
  if (p === `${W}/me`) return send(res, 200, { principal_id: "owner", role: "owner", workspace_id: "ap" });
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
