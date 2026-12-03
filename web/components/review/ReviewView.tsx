"use client";

import { AlertTriangle, CheckCircle2, ClipboardCheck, FileText, Inbox, MessageSquare, Timer, XCircle } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { useMe } from "@/components/shell/Me";
import { Select, Tabs, TextArea, TextInput } from "@/components/ui/Fields";
import { Button, Card, Empty, ErrorNote, PageHeader, Pill, SectionLabel, SkeletonRows } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { cx, fmtDate } from "@/lib/format";
import type { Action, CandidatePreview, Hint, Proposal, QuestionPreview, QueueItem, Reviewer, Submission } from "@/lib/types";

const ACTION: Record<Action, string> = {
  publish: "Publish as a new rule",
  replace: "Replace the current rule",
  corroborate: "Same as a current rule: keep that one",
  reject: "Reject",
  practice_tip: "Keep as a practice tip, not a rule",
  owner_decision: "Needs the process owner's decision",
};

const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

/** One assigned candidate: what it says, the evidence, the recommendation, and the decision. */
function CandidateReview({ id, onDone }: { id: string; onDone: () => void }) {
  const [preview, setPreview] = useState<CandidatePreview | null>(null);
  const [error, setError] = useState("");
  const [rationale, setRationale] = useState("");
  const [busy, setBusy] = useState<"" | "approve" | "reject">("");
  const load = useCallback(() => {
    setError("");
    api<CandidatePreview>(`/governance/candidates/${encodeURIComponent(id)}`).then(setPreview, (e) => setError(message(e, "Could not load this review.")));
  }, [id]);
  useEffect(load, [load]);

  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!preview) return <SkeletonRows rows={3} height="h-24" />;
  const [, , from, to] = preview.candidate;
  const rec = preview.recommendation;

  const decide = async (approve: boolean) => {
    setBusy(approve ? "approve" : "reject");
    setError("");
    try {
      await api(`/governance/candidates/${encodeURIComponent(id)}/decision`, {
        method: "POST", body: { decision_digest: preview.decision_digest, approve, rationale: rationale.trim() } });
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
        <p className="eyebrow">Proposed rule</p>
        <p className="mt-2 font-display text-xl font-semibold leading-snug">{preview.proposed_statement}</p>
        <p className="mt-2 font-mono text-[11px] text-muted">
          effective {fmtDate(from)}{to ? ` – ${fmtDate(to)}` : ""}
          {Object.entries(preview.applicability).map(([k, v]) => ` · ${k}: ${v}`).join("")}
        </p>
      </div>

      <div>
        <SectionLabel icon={FileText} count={preview.passages.length}>Evidence</SectionLabel>
        <ul className="mt-3 space-y-2">
          {preview.passages.map((p) => (
            <li key={`${p.source_id}/${p.locator}`}>
              <Card className="p-3">
                <p className="font-mono text-[11px] text-muted">{[p.title ?? p.source_id, p.citation, p.locator].filter(Boolean).join(" · ")}</p>
                <p className="mt-1 text-sm text-ink">{p.text ?? "The passage is no longer available."}</p>
              </Card>
            </li>
          ))}
        </ul>
      </div>

      <Card className="space-y-2 border-rose-line bg-rose-tint p-4">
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
                <li key={o.version_id} className="rounded-2xl border border-hairline bg-surface p-3 text-sm">
                  <p className="text-ink">{o.statement}</p>
                  <p className="mt-1 font-mono text-[11px] text-muted">
                    {fmtDate(o.valid_from)}{o.valid_to ? ` – ${fmtDate(o.valid_to)}` : " onwards"}{assessment ? ` · ${assessment.status}: ${assessment.reason}` : ""}
                  </p>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {!preview.policy.allowed && (
        <div role="alert" className="flex gap-2 rounded-2xl border border-hairline bg-fill p-3 text-sm text-ink">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose" aria-hidden />
          <span>You can&apos;t approve this. {preview.policy.reasons.join(" ")} {preview.policy.requires && `It needs: ${preview.policy.requires}.`} You can still reject it.</span>
        </div>
      )}

      <div className="space-y-3">
        <TextArea label="Why (kept in the audit trail)" value={rationale} onChange={setRationale} required maxLength={2000} />
        {error && <ErrorNote message={error} />}
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" icon={CheckCircle2} busy={busy === "approve"} disabled={!rationale.trim() || !preview.policy.allowed || !!busy}
            onClick={() => decide(true)}>Approve</Button>
          <Button variant="outline" icon={XCircle} busy={busy === "reject"} disabled={!rationale.trim() || !!busy} onClick={() => decide(false)}>Reject</Button>
        </div>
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
        <p className="mt-2 font-display text-xl font-semibold leading-snug">{question.question}</p>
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

function Assigned() {
  const [pending, setPending] = useState<{ candidates: string[]; questions: string[] } | null>(null);
  const [selected, setSelected] = useState<{ kind: "candidate" | "question"; id: string } | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<{ candidates: string[]; questions: string[] }>("/governance/pending").then((p) => {
      setPending(p);
      setSelected((s) => s ?? (p.candidates[0] ? { kind: "candidate", id: p.candidates[0] } : p.questions[0] ? { kind: "question", id: p.questions[0] } : null));
    }, (e) => setError(message(e, "Could not load your reviews.")));
  }, []);
  useEffect(load, [load]);
  const done = () => { setSelected(null); load(); };

  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!pending) return <SkeletonRows rows={3} />;
  const items = [...pending.candidates.map((id) => ({ kind: "candidate" as const, id })), ...pending.questions.map((id) => ({ kind: "question" as const, id }))];
  if (!items.length) return <Empty icon={ClipboardCheck} title="Nothing waiting for you">Rules and questions assigned to you appear here.</Empty>;
  return (
    <div className="grid gap-6 lg:grid-cols-[220px_1fr]">
      <ul className="flex gap-2 overflow-x-auto lg:block lg:space-y-1" aria-label="Assigned to you">
        {items.map((item, i) => (
          <li key={item.kind + item.id} className="shrink-0">
            <button type="button" onClick={() => setSelected(item)} aria-current={selected?.id === item.id ? "true" : undefined}
              className={cx("flex w-full items-center gap-2 rounded-xl px-3 py-2 text-left text-sm",
                selected?.id === item.id ? "bg-ink text-surface" : "text-ink hover:bg-fill")}>
              {item.kind === "candidate" ? <ClipboardCheck className="h-4 w-4" aria-hidden /> : <MessageSquare className="h-4 w-4" aria-hidden />}
              {item.kind === "candidate" ? `Rule ${i + 1}` : `Question ${i - pending.candidates.length + 1}`}
            </button>
          </li>
        ))}
      </ul>
      <div>
        {selected?.kind === "candidate" && <CandidateReview key={selected.id} id={selected.id} onDone={done} />}
        {selected?.kind === "question" && <QuestionReview key={selected.id} id={selected.id} onDone={done} />}
      </div>
    </div>
  );
}

/** Owner: turn an extracted proposal into a candidate for an independent reviewer. */
function StageForm({ proposal, reviewers, onDone }: { proposal: Proposal; reviewers: Reviewer[]; onDone: () => void }) {
  const [hints, setHints] = useState<Hint[] | null>(null);
  const [claim, setClaim] = useState("");
  const [topic, setTopic] = useState("");
  const [label, setLabel] = useState("");
  const [statement, setStatement] = useState(proposal.statement);
  const [from, setFrom] = useState((proposal.effective_date_hint ?? new Date().toISOString()).slice(0, 10));
  const [reviewer, setReviewer] = useState("");
  const [rationale, setRationale] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<{ hints: Hint[] }>(`/governance/proposals/${encodeURIComponent(proposal.proposal_id)}/mapping-hints`).then((r) => setHints(r.hints), () => setHints([]));
  }, [proposal.proposal_id]);
  const isNew = claim === "__new";
  const ready = statement.trim() && from && reviewer && rationale.trim() && (isNew ? topic.trim() && label.trim() : claim);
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
        <TextInput label="Effective from" type="date" value={from} onChange={setFrom} required />
        <Select label="Reviewer (someone else)" value={reviewer} onChange={setReviewer} placeholder="Choose a reviewer"
          options={reviewers.map((r) => ({ value: r.reviewer_id, label: `${r.reviewer_id} · ${r.role}` }))} />
      </div>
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
            body: { claim_id: claimId, confirmed_statement: statement.trim(), valid_from: new Date(`${from}T00:00:00Z`).toISOString(), reviewer_id: reviewer, rationale: rationale.trim() },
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
  const [reviewers, setReviewers] = useState<Reviewer[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<{ proposals: Proposal[] }>("/governance/proposals").then((r) => setProposals(r.proposals), (e) => setError(message(e, "Could not load proposals.")));
  }, []);
  useEffect(() => {
    load();
    api<{ reviewers: Reviewer[] }>("/governance/reviewers").then((r) => setReviewers(r.reviewers), () => setReviewers([]));
  }, [load]);
  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!proposals) return <SkeletonRows rows={3} />;
  if (!proposals.length) return <Empty icon={Inbox} title="No proposals waiting">Rules found in new documents and messages appear here.</Empty>;
  return (
    <ul className="space-y-3">
      {proposals.map((p) => (
        <Card as="li" key={p.proposal_id} className="p-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <p className="text-[15px] text-ink">{p.statement}</p>
            <Pill>{p.kind}</Pill>
          </div>
          <p className="mt-2 border-l-2 border-hairline pl-3 text-sm text-muted">&ldquo;{p.quote}&rdquo;</p>
          <p className="mt-2 font-mono text-[11px] text-muted">{p.source_id} · {p.locator}{p.effective_date_hint ? ` · from ${fmtDate(p.effective_date_hint)}` : ""}</p>
          {open === p.proposal_id
            ? <StageForm proposal={p} reviewers={reviewers} onDone={() => { setOpen(null); load(); }} />
            : <div className="mt-3"><Button variant="rose-outline" onClick={() => setOpen(p.proposal_id)}>Make it a rule</Button></div>}
        </Card>
      ))}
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
  if (!items.length) return <Empty icon={MessageSquare} title="Nothing submitted">Expert answers and know-how notes wait here for you.</Empty>;
  return (
    <ul className="space-y-3">
      {items.map((s) => (
        <Card as="li" key={s.submission_id} className="space-y-3 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm font-semibold">{s.title}</p>
            <Pill>{s.kind === "expert_reply" ? "Expert answer" : "Know-how"}</Pill>
          </div>
          {s.messages.map((m, i) => (
            <p key={i} className={cx("whitespace-pre-line text-sm", i === 0 && s.kind === "expert_reply" ? "text-muted" : "text-ink")}>{m}</p>
          ))}
          <p className="font-mono text-[11px] text-muted">from {s.author_id} · {fmtDate(s.submitted_at)}</p>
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

function Queue() {
  const [items, setItems] = useState<QueueItem[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api<{ reviews: QueueItem[] }>("/governance/review-queue").then((r) => setItems(r.reviews), (e) => setError(message(e, "Could not load the queue.")));
  }, []);
  if (error) return <ErrorNote message={error} />;
  if (!items) return <SkeletonRows rows={3} height="h-12" />;
  if (!items.length) return <Empty icon={Timer} title="No reviews in progress">Assigned reviews and their deadlines appear here.</Empty>;
  return (
    <Card className="overflow-hidden">
      {items.map((q) => (
        <div key={q.candidate_id} className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline px-4 py-3 text-sm last:border-0">
          <span className="text-ink">{q.reviewer_id}{!q.reviewer_allowed && <span className="text-rose"> · cannot approve ({q.requires})</span>}</span>
          <span className="flex items-center gap-2">
            {q.risk === "high" && <Pill>High risk</Pill>}
            {q.overdue ? <Pill icon={Timer}>Overdue</Pill> : <span className="font-mono text-[11px] text-muted">due {fmtDate(q.due_at)}</span>}
          </span>
        </div>
      ))}
    </Card>
  );
}

type Tab = "assigned" | "proposals" | "submissions" | "queue";

export function ReviewView() {
  const { me } = useMe();
  const [tab, setTab] = useState<Tab>("assigned");
  const owner = me?.role === "owner";
  if (me && me.role === "employee") return <div className="w-full px-4 py-6 md:px-10"><Empty icon={ClipboardCheck} title="Reviews are for reviewers and process owners" /></div>;
  return (
    <main className="w-full min-w-0 px-4 py-6 md:px-10 md:py-8">
      <div className="mx-auto max-w-[960px]">
        <PageHeader eyebrow="Review" title="Decide what becomes a rule" />
        <Tabs value={tab} onChange={setTab} tabs={[
          { value: "assigned", label: "Assigned to you" },
          ...(owner ? [{ value: "proposals" as Tab, label: "Found in sources" }, { value: "submissions" as Tab, label: "Answers and know-how" },
            { value: "queue" as Tab, label: "Deadlines" }] : []),
        ]} />
        {tab === "assigned" && <Assigned />}
        {tab === "proposals" && owner && <Proposals />}
        {tab === "submissions" && owner && <Submissions />}
        {tab === "queue" && owner && <Queue />}
      </div>
    </main>
  );
}
