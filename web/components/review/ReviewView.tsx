"use client";

import { AlertTriangle, CheckCircle2, BellRing, ClipboardCheck, Download, FileCheck2, FileText, Inbox, Link2, MessageSquare, ShieldCheck, Timer, XCircle } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { Approvals, ChainProgress } from "@/components/review/Approvals";
import { Unchecked } from "@/components/review/Unchecked";
import { useMe } from "@/components/shell/Me";
import { Select, Tabs, TextArea, TextInput } from "@/components/ui/Fields";
import { PersonPicker } from "@/components/ui/PersonPicker";
import { Button, Card, Empty, ErrorNote, PageHeader, Pill, SectionLabel, SkeletonRows, useToast } from "@/components/ui/Primitives";
import { ScanNote } from "@/components/ui/ScanNote";
import { ApiError, api, download } from "@/lib/client";
import { cx, fmtDate, fmtDateTime, locatorLabel, personLabel } from "@/lib/format";
import type { Action, ApprovalAlert, CandidatePreview, ChangeRouting, Finding, Hint, Mention, Proposal, QuestionPreview, QueueItem, Submission, UploadPreview } from "@/lib/types";

const KIND_LABEL: Record<string, string> = {
  rule: "Rule", procedure: "Procedure", definition: "Definition", practice: "Practice", proposed_change: "Proposed change",
};
const REQUIRES_LABEL: Record<string, string> = { any_reviewer: "a reviewer", topic_owner: "the topic owner", workspace_owner: "a process owner" };

const ACTION: Record<Action, string> = {
  publish: "Publish as a new rule",
  replace: "Replace the current rule",
  corroborate: "Same as a current rule: keep that one",
  reject: "Reject",
  practice_tip: "Keep as a practice tip, not a rule",
  owner_decision: "Needs the process owner's decision",
  retire: "Retire the rule from this date",
};

const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

const SIZE_TEXT: Record<ChangeRouting["change_size"], string> = {
  new: "A new rule",
  change: "A change to what the rule says",
  wording: "A wording-only fix",
  retirement: "A retirement",
};

/** Why this change has the approvals it has: its kind, and what that meant for the chain (ADR-120). */
function RoutingNote({ routing }: { routing: ChangeRouting }) {
  const chain = routing.chain_name ? `the "${routing.chain_name}" chain` : "";
  const outcome = routing.routed === "chain" ? `It goes through ${chain} first.`
    : routing.routed === "not_applicable" ? `${chain.charAt(0).toUpperCase() + chain.slice(1)} doesn't apply to these, so your review is the only approval.`
      : "There is no approval chain for it, so your review is the only approval.";
  return (
    <div className="rounded-lg border border-hairline bg-surface p-3 text-sm text-ink" aria-label="How this change is approved">
      <p>{SIZE_TEXT[routing.change_size]}. {outcome}</p>
      {routing.change_size === "wording" && routing.declared_by && (
        <p className="mt-1 text-xs text-pending">
          {routing.declared_by_name ?? routing.declared_by} said only the wording changes. Compare it with the current rule below; reject it if the meaning differs.
        </p>
      )}
    </div>
  );
}

/** One assigned candidate: what it says, the evidence, the recommendation, and the decision. */
function CandidateReview({ id, onDone }: { id: string; onDone: () => void }) {
  const [preview, setPreview] = useState<CandidatePreview | null>(null);
  const [error, setError] = useState("");
  const [rationale, setRationale] = useState("");
  const [busy, setBusy] = useState<"" | "approve" | "reject" | "corroborate">("");
  const [matched, setMatched] = useState("");
  const load = useCallback(() => {
    api<CandidatePreview>(`/governance/candidates/${encodeURIComponent(id)}`).then(
      (r) => {
        setError("");
        setPreview(r);
      },
      (e) => setError(message(e, "Could not load this review.")),
    );
  }, [id]);
  useEffect(load, [load]);

  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!preview) return <SkeletonRows rows={3} height="h-24" />;
  const [, , from, to] = preview.candidate;
  const rec = preview.recommendation;
  const chainOpen = !!preview.chain && preview.chain.status !== "approved";

  // A corroborating candidate restates a current rule: its evidence can be added to that rule instead of publishing a duplicate.
  const current = rec.action === "corroborate"
    ? preview.overlaps.filter((o) => rec.assessments.some((a) => a.version_id === o.version_id && a.status === "current")) : [];
  const target = matched || (current.length === 1 ? current[0].version_id : "");

  const decide = async (kind: "approve" | "reject" | "corroborate") => {
    setBusy(kind);
    setError("");
    try {
      if (kind === "corroborate") {
        await api(`/governance/candidates/${encodeURIComponent(id)}/corroboration`, {
          method: "POST", body: { decision_digest: preview.decision_digest, version_id: target, rationale: rationale.trim() } });
      } else {
        await api(`/governance/candidates/${encodeURIComponent(id)}/decision`, {
          method: "POST", body: { decision_digest: preview.decision_digest, approve: kind === "approve", rationale: rationale.trim() } });
      }
      onDone();
    } catch (e) {
      // A 404 here usually means the evidence or the rules changed since this page loaded.
      setError(e instanceof ApiError && e.status === 404 ? "Something changed since you opened this review. It has been reloaded; check it again." : message(e, "Could not save the decision."));
      setPreview(null);
      load();
    } finally {
      setBusy("");
    }
  };

  return (
    <article className="space-y-6" aria-label="Candidate review">
      <div>
        <p className="eyebrow">{rec.action === "retire" ? "Proposed retirement" : "Proposed rule"}</p>
        <p className={`mt-2 font-serif text-xl font-semibold leading-snug ${rec.action === "retire" ? "text-muted line-through" : ""}`}>{preview.proposed_statement}</p>
        <p className="mt-2 font-mono text-[12px] text-muted">
          {rec.action === "retire" ? `no longer applies from ${fmtDate(from)}; still the answer for earlier dates` : `effective ${fmtDate(from)}${to ? ` – ${fmtDate(to)}` : ""}`}
          {Object.entries(preview.applicability).map(([k, v]) => ` · ${k}: ${v}`).join("")}
        </p>
      </div>

      <div>
        <SectionLabel icon={FileText} count={preview.passages.length}>Evidence</SectionLabel>
        <ul className="mt-3 space-y-2">
          {preview.passages.map((p) => (
            <li key={`${p.source_id}/${p.locator}`}>
              <Card className="p-3">
                <p className="font-mono text-[12px] text-muted">{[p.title ?? p.source_id, p.citation, locatorLabel(p.locator)].filter(Boolean).join(" · ")}</p>
                <p className="mt-1 text-sm text-ink">{p.text ?? "The passage is no longer available."}</p>
                <ScanNote confidence={p.ocr_confidence} />
              </Card>
            </li>
          ))}
        </ul>
      </div>

      {preview.routing && <RoutingNote routing={preview.routing} />}

      <Card className="space-y-2 border-accent-line bg-accent-tint p-4">
        <p className="eyebrow">Recommendation</p>
        <p className="text-[15px] font-semibold text-ink">{ACTION[rec.action]}</p>
        <p className="text-sm text-ink">{rec.reason}</p>
        {rec.conflicts.length > 0 && (
          <ul className="space-y-1 text-sm text-muted">
            {rec.conflicts.map((c) => <li key={c.version_id + c.kind}>{c.reason}</li>)}
          </ul>
        )}
      </Card>

      {preview.overlaps.length > 0 && (
        <div>
          <SectionLabel count={preview.overlaps.length}>Current rules for the same period</SectionLabel>
          <ul className="mt-3 space-y-2">
            {preview.overlaps.map((o) => {
              const assessment = rec.assessments.find((a) => a.version_id === o.version_id);
              return (
                <li key={o.version_id} className="rounded-lg border border-hairline bg-surface p-3 text-sm">
                  <p className="font-serif text-[16px] text-ink">{o.statement}</p>
                  <p className="mt-1 font-mono text-[12px] text-muted">
                    {fmtDate(o.valid_from)}{o.valid_to ? ` – ${fmtDate(o.valid_to)}` : " onwards"}{assessment ? ` · ${assessment.status}: ${assessment.reason}` : ""}
                  </p>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {preview.chain && <ChainProgress chain={preview.chain} candidateId={id} />}
      {preview.chain && preview.chain.status !== "approved" && (
        <div role="alert" className="flex gap-2 rounded-lg border border-hairline bg-fill p-3 text-sm text-ink">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-pending" aria-hidden />
          <span>{preview.chain.status === "rejected" ? "The approval chain rejected this change." : "The approval chain has not finished, so you can't publish yet. You can still reject it."}</span>
        </div>
      )}

      {!preview.policy.allowed && (
        <div role="alert" className="flex gap-2 rounded-lg border border-hairline bg-fill p-3 text-sm text-ink">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-pending" aria-hidden />
          <span>You can&apos;t approve this. {preview.policy.reasons.join(" ")} {preview.policy.requires && `It needs: ${preview.policy.requires}.`} You can still reject it.</span>
        </div>
      )}

      <div className="space-y-3">
        <TextArea label="Why (kept in the audit trail)" value={rationale} onChange={setRationale} required maxLength={2000} />
        {error && <ErrorNote message={error} />}
        {current.length > 1 && (
          <Select label="Which current rule does it match?" value={matched} onChange={setMatched} placeholder="Choose the rule"
            options={current.map((o) => ({ value: o.version_id, label: o.statement }))} />
        )}
        <div className="flex flex-wrap gap-2">
          {current.length > 0 && (
            <Button variant="primary" icon={Link2} busy={busy === "corroborate"} disabled={!rationale.trim() || !target || !preview.policy.allowed || chainOpen || !!busy}
              onClick={() => decide("corroborate")}>Confirm it matches</Button>
          )}
          <Button variant={current.length ? "outline" : "primary"} icon={CheckCircle2} busy={busy === "approve"}
            disabled={!rationale.trim() || !preview.policy.allowed || chainOpen || !!busy} onClick={() => decide("approve")}>
            {current.length ? "Publish as a separate rule" : "Approve"}
          </Button>
          <Button variant="outline" icon={XCircle} busy={busy === "reject"} disabled={!rationale.trim() || !!busy} onClick={() => decide("reject")}>Reject</Button>
        </div>
        {current.length > 0 && (
          <p className="text-xs text-muted">Confirming adds this evidence to the current rule. The rule&apos;s wording and dates stay the same, and nothing new is published.</p>
        )}
      </div>
    </article>
  );
}

/** An escalated question assigned to this expert: answer it (the answer goes to the owner, not straight into the rules) or close it. */
function QuestionReview({ id, onDone }: { id: string; onDone: () => void }) {
  const [question, setQuestion] = useState<QuestionPreview | null>(null);
  const [reply, setReply] = useState("");
  const [closing, setClosing] = useState(false);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<QuestionPreview>(`/governance/questions/${encodeURIComponent(id)}`).then(setQuestion, (e) => setError(message(e, "Could not load this question.")));
  }, [id]);
  if (error && !question) return <ErrorNote message={error} />;
  if (!question) return <SkeletonRows rows={2} />;
  const send = async (path: string, body: unknown) => {
    setBusy(true);
    setError("");
    try {
      await api(path, { method: "POST", body });
      onDone();
    } catch (e) {
      setError(message(e, "Could not save."));
    } finally {
      setBusy(false);
    }
  };
  return (
    <article className="space-y-5" aria-label="Question review">
      <div>
        <p className="eyebrow">Question for you</p>
        <p className="mt-2 font-serif text-xl font-semibold leading-snug">{question.question}</p>
      </div>
      {!closing ? (
        <>
          <TextArea label="Your answer" value={reply} onChange={setReply} rows={5} maxLength={4000} required
            hint="Your answer goes to the process owner. It becomes part of the knowledge base only after the usual review." />
          {error && <ErrorNote message={error} />}
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" busy={busy} disabled={!reply.trim()}
              onClick={() => send(`/governance/questions/${encodeURIComponent(id)}/reply`, { reply: reply.trim() })}>Send answer</Button>
            <Button variant="ghost" disabled={busy} onClick={() => setClosing(true)}>Close without an answer</Button>
          </div>
        </>
      ) : (
        <>
          <TextArea label="Why are you closing it?" value={reason} onChange={setReason} rows={2} required hint="The person who asked sees that it was closed." />
          {error && <ErrorNote message={error} />}
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" busy={busy} disabled={!reason.trim()}
              onClick={() => send(`/governance/questions/${encodeURIComponent(id)}/resolution`, { resolved: false, rationale: reason.trim() })}>Close question</Button>
            <Button variant="ghost" disabled={busy} onClick={() => setClosing(false)}>Back</Button>
          </div>
        </>
      )}
    </article>
  );
}

/** Second-person check of a quarantined document before the owner can release it for processing. */
function UploadReview({ uploadId, receiptId, onDone }: { uploadId: string; receiptId: string; onDone: () => void }) {
  const [doc, setDoc] = useState<UploadPreview | null>(null);
  const [rationale, setRationale] = useState("");
  const [inspected, setInspected] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const base = `/governance/uploads/${encodeURIComponent(uploadId)}/reviews/${encodeURIComponent(receiptId)}`;
  useEffect(() => {
    api<UploadPreview>(base).then(setDoc, (e) => setError(message(e, "Could not load this document.")));
  }, [base]);
  if (error && !doc) return <ErrorNote message={error} />;
  if (!doc) return <SkeletonRows rows={3} />;
  const decide = async (approved: boolean) => {
    setBusy(true);
    setError("");
    try {
      await api(`${base}/decision`, { method: "POST", body: { approved, rationale: rationale.trim(), reviewed_original: doc.binary && inspected } });
      onDone();
    } catch (e) {
      setError(message(e, "Could not save the decision."));
    } finally {
      setBusy(false);
    }
  };
  const ext = doc.media_type.split("/").pop()?.replace(/[^a-z]/g, "").slice(0, 5) || "bin";
  return (
    <article className="space-y-5" aria-label="Document review">
      <div>
        <p className="eyebrow">Document to admit</p>
        <p className="mt-2 font-serif text-xl font-semibold leading-snug">{doc.title}</p>
        <p className="mt-1 font-mono text-[12px] text-muted">{doc.media_type} · {doc.size_bytes.toLocaleString()} bytes · SHA-256 {doc.content_sha256.slice(0, 12)}…</p>
      </div>
      <p className="text-sm text-muted">Check that this document is what it claims to be and that the team may use it. Approving does not publish any rule; it lets the owner send it for processing.</p>
      {doc.binary ? (
        <div className="space-y-3">
          <div role="note" className="flex gap-2 rounded-lg border border-hairline bg-fill p-3 text-sm text-ink">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-pending" aria-hidden />
            <span>Open the original only in your organisation&apos;s approved environment for untrusted files. Screening is not a guarantee that it is safe.</span>
          </div>
          <Button icon={Download} onClick={() => download(`${base}/original`, `review-original.${ext}`).catch((e) => setError(message(e, "Could not download the original.")))}>
            Download the original
          </Button>
          <label className="flex items-center gap-2 text-sm text-ink">
            <input type="checkbox" checked={inspected} onChange={(e) => setInspected(e.target.checked)} className="h-4 w-4 accent-accent" />
            I inspected the original in the approved environment
          </label>
        </div>
      ) : (
        <Card className="max-h-80 overflow-auto p-4"><pre className="whitespace-pre-wrap font-mono text-xs text-ink">{doc.content}</pre></Card>
      )}
      <TextArea label="Why (kept in the audit trail)" value={rationale} onChange={setRationale} required maxLength={2000} />
      {error && <ErrorNote message={error} />}
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" icon={FileCheck2} busy={busy} disabled={!rationale.trim() || (doc.binary && !inspected)} onClick={() => decide(true)}>Approve for release</Button>
        <Button variant="outline" icon={XCircle} disabled={busy || !rationale.trim()} onClick={() => decide(false)}>Reject</Button>
      </div>
    </article>
  );
}

type Item = { kind: "candidate" | "question"; id: string } | { kind: "document"; id: string; receipt: string };

function Assigned() {
  const [items, setItems] = useState<Item[] | null>(null);
  const [selected, setSelected] = useState<Item | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    Promise.all([
      api<{ candidates: string[]; questions: string[] }>("/governance/pending"),
      api<{ reviews: { upload_id: string; receipt_id: string }[] }>("/governance/upload-reviews"),
    ]).then(([p, u]) => {
      const all: Item[] = [...p.candidates.map((id) => ({ kind: "candidate" as const, id })), ...p.questions.map((id) => ({ kind: "question" as const, id })),
        ...u.reviews.map((r) => ({ kind: "document" as const, id: r.upload_id, receipt: r.receipt_id }))];
      setItems(all);
      setSelected((s) => s ?? all[0] ?? null);
    }, (e) => setError(message(e, "Could not load your reviews.")));
  }, []);
  useEffect(load, [load]);
  const done = () => { setSelected(null); load(); };

  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!items) return <SkeletonRows rows={3} />;
  if (!items.length) return <Empty icon={ClipboardCheck} title="Nothing waiting for you">Rules, questions and documents assigned to you appear here.</Empty>;
  const count = { candidate: 0, question: 0, document: 0 };
  const ICON = { candidate: ClipboardCheck, question: MessageSquare, document: FileText };
  const NAME = { candidate: "Rule", question: "Question", document: "Document" };
  return (
    <div className="grid gap-6 lg:grid-cols-[220px_1fr]">
      <ul className="flex gap-2 overflow-x-auto lg:block lg:space-y-1" aria-label="Assigned to you">
        {items.map((item) => {
          const Icon = ICON[item.kind];
          const n = ++count[item.kind];
          const active = selected?.kind === item.kind && selected.id === item.id;
          return (
            <li key={item.kind + item.id} className="shrink-0">
              <button type="button" onClick={() => setSelected(item)} aria-current={active ? "true" : undefined}
                className={cx("flex w-full items-center gap-2 rounded-md px-3 py-2 text-left text-sm", active ? "bg-accent-tint text-accent" : "text-ink hover:bg-fill")}>
                <Icon className="h-4 w-4" aria-hidden />{NAME[item.kind]} {n}
              </button>
            </li>
          );
        })}
      </ul>
      <div>
        {selected?.kind === "candidate" && <CandidateReview key={selected.id} id={selected.id} onDone={done} />}
        {selected?.kind === "question" && <QuestionReview key={selected.id} id={selected.id} onDone={done} />}
        {selected?.kind === "document" && <UploadReview key={selected.id} uploadId={selected.id} receiptId={selected.receipt} onDone={done} />}
      </div>
    </div>
  );
}

const BASIS_TEXT: Record<string, string> = {
  stated: "Date written in the message",
  resolved: "Worked out from the message",
  ambiguous: "Two readings are possible: check it",
  unresolved: "No date in the message: enter one",
};

/** How the effective date was read: the words, when they were written, and how sure the reading is. */
function EffectiveDateNote({ proposal }: { proposal: Proposal }) {
  const basis = proposal.effective_basis ?? (proposal.effective_date_hint ? "stated" : "unresolved");
  return (
    <p className={`text-xs ${basis === "ambiguous" || basis === "unresolved" ? "text-pending" : "text-muted"}`}>
      {BASIS_TEXT[basis]}
      {proposal.effective_phrase ? <> · said &ldquo;{proposal.effective_phrase}&rdquo;</> : null}
      {proposal.effective_reference ? <> on {fmtDateTime(proposal.effective_reference)}</> : null}
      {proposal.effective_note ? <> · {proposal.effective_note}</> : null}
    </p>
  );
}

const RELATION_TEXT: Record<Mention["case_relation"], string> = {
  supports: "Same change",
  restates: "Mentions it",
  contradicts: "Says something different",
};

/** The same change said elsewhere: each mention with its source, and contradictions first. */
function Mentions({ mentions, contradictions }: { mentions: Mention[]; contradictions: number }) {
  const ordered = [...mentions].sort((a, b) => Number(b.case_relation === "contradicts") - Number(a.case_relation === "contradicts"));
  return (
    <div className="mt-3 space-y-2 rounded-md bg-canvas p-3" aria-label="Also said elsewhere">
      <p className="text-xs font-medium text-ink">
        Also said {mentions.length === 1 ? "once more" : `${mentions.length} more times`}
        {contradictions > 0 && <span className="text-correction"> · {contradictions === 1 ? "1 says" : `${contradictions} say`} something different</span>}
      </p>
      <ul className="space-y-1.5">
        {ordered.map((m) => (
          <li key={m.proposal_id} className="text-xs">
            <span className={m.case_relation === "contradicts" ? "font-medium text-correction" : "text-muted"}>{RELATION_TEXT[m.case_relation]}</span>
            <span className="text-muted"> · {m.source_title ?? m.source_id}{m.effective_reference ? ` · ${fmtDateTime(m.effective_reference)}` : ""}</span>
            <p className="mt-0.5 border-l-2 border-hairline pl-2 text-muted">&ldquo;{m.quote}&rdquo;</p>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Owner: turn an extracted proposal into a candidate for an independent reviewer. */
function StageForm({ proposal, onDone }: { proposal: Proposal; onDone: () => void }) {
  const [hints, setHints] = useState<Hint[] | null>(null);
  const [claim, setClaim] = useState("");
  const [topic, setTopic] = useState("");
  const [label, setLabel] = useState("");
  const [statement, setStatement] = useState(proposal.statement);
  // Never default to today: an unread date stays empty, and a date with two readings must be confirmed.
  const [from, setFrom] = useState(proposal.effective_date_hint?.slice(0, 10) ?? "");
  const unsure = proposal.effective_basis === "ambiguous";
  const [dateChecked, setDateChecked] = useState(!unsure);
  const [reviewer, setReviewer] = useState("");
  const [rationale, setRationale] = useState("");
  const [wordingOnly, setWordingOnly] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<{ hints: Hint[] }>(`/governance/proposals/${encodeURIComponent(proposal.proposal_id)}/mapping-hints`).then((r) => setHints(r.hints), () => setHints([]));
  }, [proposal.proposal_id]);
  const isNew = claim === "__new";
  const ready = statement.trim() && from && dateChecked && reviewer && rationale.trim() && (isNew ? topic.trim() && label.trim() : claim);
  return (
    <div className="mt-4 space-y-3 border-t border-hairline pt-4">
      <Select label="Which rule does this set?" value={claim} onChange={setClaim} placeholder={hints === null ? "Loading…" : "Choose a rule"}
        options={[...(hints ?? []).map((h) => ({ value: h.claim_id, label: h.label })), { value: "__new", label: "A new rule…" }]} />
      {isNew && (
        <div className="grid gap-3 sm:grid-cols-2">
          <TextInput label="Topic" value={topic} onChange={setTopic} required />
          <TextInput label="Rule" value={label} onChange={setLabel} required />
        </div>
      )}
      <TextArea label="The rule, as it will be published" value={statement} onChange={setStatement} required />
      <div className="grid gap-3 sm:grid-cols-2">
        <TextInput label="Effective from" type="date" value={from} onChange={(v) => { setFrom(v); setDateChecked(true); }} required />
        <PersonPicker label="Reviewer (someone else)" value={reviewer} onChange={setReviewer} />
      </div>
      <EffectiveDateNote proposal={proposal} />
      {unsure && (
        <label className="flex items-center gap-2 text-sm text-ink">
          <input type="checkbox" checked={dateChecked} onChange={(e) => setDateChecked(e.target.checked)} />
          I have checked the effective date
        </label>
      )}
      {claim && !isNew && (
        <label className="flex items-start gap-2 text-sm text-ink">
          <input type="checkbox" className="mt-1" checked={wordingOnly} onChange={(e) => setWordingOnly(e.target.checked)} />
          <span>
            Only the wording changes: the rule means the same (a typo, clearer words)
            <span className="block text-xs text-muted">
              Ruleledger checks it: refused if any number, amount, unit, &ldquo;over/under&rdquo;-style comparison, &ldquo;not/only/unless&rdquo;,
              &ldquo;must/may&rdquo;, &ldquo;and/or&rdquo;, acronym or name differs, or the end date. High-risk topics always get their full chain.
              The reviewer sees that you said so.
            </span>
          </span>
        </label>
      )}
      <TextArea label="Note for the reviewer" value={rationale} onChange={setRationale} rows={2} required />
      {error && <ErrorNote message={error} />}
      <Button variant="primary" busy={busy} disabled={!ready} onClick={async () => {
        setBusy(true);
        setError("");
        try {
          let claimId = claim;
          if (isNew) claimId = (await api<{ claim_id: string }>("/governance/catalog", { method: "POST", body: { topic: topic.trim(), label: label.trim(), applicability: {} } })).claim_id;
          await api(`/governance/proposals/${encodeURIComponent(proposal.proposal_id)}/candidate`, {
            method: "POST",
            body: { claim_id: claimId, confirmed_statement: statement.trim(), valid_from_date: from, reviewer_id: reviewer, rationale: rationale.trim(),
              ...(wordingOnly && !isNew ? { wording_only: true } : {}) },
          });
          onDone();
        } catch (e) {
          setError(message(e, "Could not send it for review."));
        } finally {
          setBusy(false);
        }
      }}>Send for review</Button>
    </div>
  );
}

function Proposals() {
  const [proposals, setProposals] = useState<Proposal[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<{ proposals: Proposal[] }>("/governance/proposals").then((r) => setProposals(r.proposals), (e) => setError(message(e, "Could not load proposals.")));
  }, []);
  useEffect(() => {
    load();
  }, [load]);
  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!proposals) return <SkeletonRows rows={3} />;
  if (!proposals.length) return <Empty icon={Inbox} title="No proposals waiting">Rules found in new documents and messages appear here.</Empty>;
  return (
    <ul className="space-y-3">
      {proposals.map((p) => (
        <Card as="li" key={p.proposal_id} className="p-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <p className="font-serif text-[17px] text-ink">{p.statement}</p>
            <Pill>{KIND_LABEL[p.kind] ?? p.kind}</Pill>
          </div>
          {p.warnings && p.warnings.length > 0 && (
            <div role="alert" className="mt-2 flex gap-2 rounded-lg border border-pending/40 bg-pending-tint p-3 text-sm text-ink">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-pending" aria-hidden />
              <span>The source reads like instructions to an AI system ({p.warnings.join("; ")}). Check who wrote it before making it a rule;
                it may be an attempt to slip a rule in.</span>
            </div>
          )}
          <p className="mt-2 border-l-2 border-hairline pl-3 text-sm text-muted">&ldquo;{p.quote}&rdquo;</p>
          <ScanNote confidence={p.ocr_confidence} />
          <p className="mt-2 font-mono text-[12px] text-muted">{p.source_title ?? p.source_id} · {locatorLabel(p.locator)}{p.effective_date_hint ? ` · from ${fmtDate(p.effective_date_hint)}` : " · date needed"}{p.effective_basis === "ambiguous" ? " (check)" : ""}</p>
          {p.mentions && p.mentions.length > 0 && <Mentions mentions={p.mentions} contradictions={p.contradictions ?? 0} />}
          {open === p.proposal_id
            ? <StageForm proposal={p} onDone={() => { setOpen(null); load(); }} />
            : <div className="mt-3"><Button variant="accent-outline" onClick={() => setOpen(p.proposal_id)}>Make it a rule</Button></div>}
        </Card>
      ))}
    </ul>
  );
}

/** Proposals, then the items the model could not check; a real change reloads the proposals above. */
function ProposalsAndUnchecked() {
  const [round, setRound] = useState(0);
  return <><Proposals key={round} /><Unchecked onProposed={() => setRound((n) => n + 1)} /></>;
}

const FINDING: Record<Finding["kind"], string> = {
  outdated_source: "Its source was replaced",
  value_disagreement: "Two rules disagree",
};

function RuleLine({ statement, from, to, current }: { statement: string; from: string; to: string | null; current: boolean }) {
  return (
    <div>
      <p className="font-serif text-[17px] text-ink">{statement}</p>
      <p className="font-mono text-[12px] text-muted">
        {current ? "in force" : "changed since"} · from {fmtDate(from)}{to ? ` until ${fmtDate(to)}` : ""}
      </p>
    </div>
  );
}

/** One finding: retire one of its rules (goes to review like any change) or record why it is fine. */
function FindingCard({ finding, onDone }: { finding: Finding; onDone: (note: string) => void }) {
  const pair = finding.kind === "value_disagreement" && finding.other_version_id;
  const [mode, setMode] = useState<"" | "retire" | "dismiss">("");
  const [which, setWhich] = useState(pair ? "" : finding.version_id);
  const [on, setOn] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const send = async () => {
    setBusy(true);
    setError("");
    try {
      if (mode === "retire") {
        await api(`/governance/findings/${encodeURIComponent(finding.id)}/retirement`, { method: "POST",
          body: { version_id: which, retire_on: on, reviewer_id: reviewer, rationale: why.trim() } });
        onDone("Retirement sent for review");
      } else {
        await api(`/governance/findings/${encodeURIComponent(finding.id)}/decision`, { method: "POST", body: { dismiss: true, rationale: why.trim() } });
        onDone("Marked as fine");
      }
    } catch (e) {
      setError(message(e, "Could not save."));
    } finally {
      setBusy(false);
    }
  };
  const ready = why.trim().length >= 3 && (mode === "dismiss" || (which && on && reviewer));
  return (
    <Card as="li" className="space-y-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-semibold text-ink">{finding.label ?? "Rule"}</p>
        <Pill icon={AlertTriangle}>{FINDING[finding.kind]}</Pill>
      </div>
      <RuleLine statement={finding.statement} from={finding.valid_from} to={finding.valid_to} current={finding.current} />
      {pair && finding.other_statement && finding.other_valid_from && (
        <RuleLine statement={finding.other_statement} from={finding.other_valid_from} to={finding.other_valid_to} current={!!finding.other_current} />
      )}
      <p className="text-sm text-muted">{finding.reason}</p>
      <p className="font-mono text-[12px] text-muted">found {fmtDate(finding.first_seen)}</p>
      {!mode && (
        <div className="flex flex-wrap gap-2">
          <Button variant="danger" onClick={() => setMode("retire")}>{pair ? "Retire one of them…" : "Retire this rule…"}</Button>
          <Button variant="ghost" onClick={() => setMode("dismiss")}>It&apos;s fine…</Button>
        </div>
      )}
      {mode && (
        <div className="space-y-3 border-t border-hairline pt-3" role="group" aria-label={mode === "retire" ? "Retire a rule" : "Mark as fine"}>
          {mode === "retire" && pair && (
            <Select label="Which rule ends?" value={which} onChange={setWhich} placeholder="Choose the rule that ends"
              options={[{ value: finding.version_id, label: finding.statement }, { value: finding.other_version_id!, label: finding.other_statement ?? "" }]} />
          )}
          {mode === "retire" && (
            <div className="grid gap-3 sm:grid-cols-2">
              <TextInput label="No longer applies from" type="date" value={on} onChange={setOn} required />
              <PersonPicker label="Reviewer (someone else)" value={reviewer} onChange={setReviewer} />
            </div>
          )}
          <TextArea label={mode === "retire" ? "Why it ends (for the reviewer)" : "Why it is fine"} value={why} onChange={setWhy} rows={2} required />
          {mode === "retire" && <p className="text-xs text-muted">Nothing changes until the reviewer (and any approval chain) agrees. Answers for earlier dates keep using the rule.</p>}
          {error && <ErrorNote message={error} />}
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" busy={busy} disabled={!ready || busy} onClick={send}>{mode === "retire" ? "Send for review" : "Mark as fine"}</Button>
            <Button variant="ghost" disabled={busy} onClick={() => { setMode(""); setError(""); }}>Cancel</Button>
          </div>
        </div>
      )}
    </Card>
  );
}

/** Owner: published rules the background scan flagged as outdated or in disagreement. */
function Health() {
  const [findings, setFindings] = useState<Finding[] | null>(null);
  const [error, setError] = useState("");
  const toast = useToast();
  const load = useCallback(() => {
    api<{ findings: Finding[] }>("/governance/findings").then((r) => { setError(""); setFindings(r.findings); },
      (e) => setError(message(e, "Could not load rule health.")));
  }, []);
  useEffect(() => {
    load();
  }, [load]);
  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!findings) return <SkeletonRows rows={3} />;
  if (!findings.length) return <Empty icon={ShieldCheck} title="No rules need attention">Rules whose source was replaced, or that disagree with another rule, appear here.</Empty>;
  return (
    <ul className="space-y-3" aria-label="Rules that need attention">
      {findings.map((f) => <FindingCard key={f.id} finding={f} onDone={(note) => { toast(note); load(); }} />)}
    </ul>
  );
}

function Submissions() {
  const [items, setItems] = useState<Submission[] | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<{ submissions: Submission[] }>("/governance/submissions").then((r) => setItems(r.submissions), (e) => setError(message(e, "Could not load submissions.")));
  }, []);
  useEffect(load, [load]);
  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!items) return <SkeletonRows rows={2} />;
  if (!items.length) return <Empty icon={MessageSquare} title="Nothing submitted">Expert answers, know-how notes and messages sent from Teams wait here for you.</Empty>;
  return (
    <ul className="space-y-3">
      {items.map((s) => (
        <Card as="li" key={s.submission_id} className="space-y-3 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm font-semibold">{s.title}</p>
            <Pill>{s.kind === "expert_reply" ? "Expert answer" : s.kind === "forwarded_message" ? "From Teams" : s.kind === "meeting_transcript" ? "Meeting transcript" : "Know-how"}</Pill>
          </div>
          {s.messages.map((m, i) => (
            <p key={i} className={cx("whitespace-pre-line text-sm", i === 0 && s.kind === "expert_reply" ? "text-muted" : "text-ink")}>
              {s.kind === "forwarded_message" && i === 1 && <span className="font-semibold">Their note: </span>}
              {m}
            </p>
          ))}
          <p className="font-mono text-[12px] text-muted">from {personLabel(s.author_name, s.author_id)} · {fmtDate(s.submitted_at)}</p>
          <TextArea label="Why" value={notes[s.submission_id] ?? ""} onChange={(v) => setNotes({ ...notes, [s.submission_id]: v })} rows={2} required
            hint="Taking it in sends it through screening and review like any document; nothing changes the rules yet." />
          <div className="flex gap-2">
            {[true, false].map((accept) => (
              <Button key={String(accept)} variant={accept ? "primary" : "outline"} disabled={!(notes[s.submission_id] ?? "").trim()} onClick={async () => {
                try {
                  await api(`/governance/submissions/${encodeURIComponent(s.submission_id)}/decision`, { method: "POST", body: { accept, rationale: notes[s.submission_id].trim() } });
                  load();
                } catch (e) {
                  setError(message(e, "Could not save."));
                }
              }}>{accept ? "Take it in" : "Not needed"}</Button>
            ))}
          </div>
        </Card>
      ))}
    </ul>
  );
}

const ALERT: Record<ApprovalAlert["kind"], string> = { opened: "Asked", reminder: "Reminder", escalation: "Escalated" };

/** Owner: the approval requests, reminders and escalations sent for changes still in their chain. */
function Alerts() {
  const [alerts, setAlerts] = useState<ApprovalAlert[] | null>(null);
  useEffect(() => {
    api<{ alerts: ApprovalAlert[] }>("/governance/approval-alerts").then((r) => setAlerts(r.alerts), () => setAlerts([]));
  }, []);
  if (!alerts?.length) return null;
  return (
    <section className="mt-8">
      <SectionLabel icon={BellRing} count={alerts.length}>Approval requests, reminders and escalations sent</SectionLabel>
      <Card className="mt-3 overflow-hidden">
        <ul aria-label="Approval alerts sent">
          {alerts.map((a) => (
            <li key={`${a.candidate_id}/${a.step}/${a.kind}`} className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline px-4 py-3 text-sm last:border-0">
              <span className="text-ink">
                <span className={a.kind === "escalation" ? "font-semibold text-pending" : "font-semibold"}>{ALERT[a.kind]}</span>
                {" "}· step &ldquo;{a.step}&rdquo; · to {a.notify.join(", ") || "nobody configured"}
              </span>
              <span className="font-mono text-[12px] text-muted">{fmtDateTime(a.raised_at)}{a.due_at ? ` · due ${fmtDateTime(a.due_at)}` : ""}</span>
            </li>
          ))}
        </ul>
      </Card>
    </section>
  );
}

function Queue() {
  const [items, setItems] = useState<QueueItem[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api<{ reviews: QueueItem[] }>("/governance/review-queue").then((r) => setItems(r.reviews), (e) => setError(message(e, "Could not load the queue.")));
  }, []);
  if (error) return <ErrorNote message={error} />;
  if (!items) return <SkeletonRows rows={3} height="h-12" />;
  return <>{items.length ? <QueueList items={items} /> : <Empty icon={Timer} title="No reviews in progress">Assigned reviews and their deadlines appear here.</Empty>}<Alerts /></>;
}

function QueueList({ items }: { items: QueueItem[] }) {
  return (
    <Card className="overflow-hidden">
      {items.map((q) => (
        <div key={q.candidate_id} className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline px-4 py-3 text-sm last:border-0">
          <span className="min-w-0">
            <span className="block font-medium text-ink">{q.topic && q.rule ? `${q.topic}: ${q.rule}` : "A proposed rule change"}</span>
            <span className="block text-muted">With {personLabel(q.reviewer_name, q.reviewer_id)}{!q.reviewer_allowed && <span className="text-correction"> · cannot approve: needs {REQUIRES_LABEL[q.requires] ?? "another reviewer"}</span>}</span>
          </span>
          <span className="flex items-center gap-2">
            {q.risk === "high" && <Pill>High risk</Pill>}
            {q.overdue ? <Pill icon={Timer}>Overdue</Pill> : <span className="font-mono text-[12px] text-muted">due {fmtDate(q.due_at)}</span>}
          </span>
        </div>
      ))}
    </Card>
  );
}

type Tab = "assigned" | "approvals" | "proposals" | "health" | "submissions" | "queue";

export function ReviewView() {
  const { me } = useMe();
  // E-mailed approval reminders link to ?tab=approvals.
  const [tab, setTab] = useState<Tab>(useSearchParams().get("tab") === "approvals" ? "approvals" : "assigned");
  const owner = me?.role === "owner";
  if (me && me.role === "employee") return <div className="w-full px-4 py-6 md:px-10"><Empty icon={ClipboardCheck} title="Reviews are for reviewers and process owners" /></div>;
  return (
    <main className="w-full min-w-0 px-4 py-6 md:px-8 md:py-7">
      <div className="max-w-[1240px]">
        <PageHeader title="Review">Decide what becomes a rule. Every decision is kept with who made it and why.</PageHeader>
        <Tabs value={tab} onChange={setTab} tabs={[
          { value: "assigned", label: "Assigned to you" },
          { value: "approvals", label: "Approvals" },
          ...(owner ? [{ value: "proposals" as Tab, label: "Found in sources" }, { value: "health" as Tab, label: "Rule health" },
            { value: "submissions" as Tab, label: "Answers and know-how" },
            { value: "queue" as Tab, label: "Deadlines" }] : []),
        ]} />
        {tab === "assigned" && <Assigned />}
        {tab === "approvals" && <Approvals />}
        {tab === "proposals" && owner && <ProposalsAndUnchecked />}
        {tab === "health" && owner && <Health />}
        {tab === "submissions" && owner && <Submissions />}
        {tab === "queue" && owner && <Queue />}
      </div>
    </main>
  );
}
