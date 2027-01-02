"use client";

import { AlertTriangle, Inbox } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { Unchecked } from "@/components/review/Unchecked";
import { KIND_LABEL } from "@/components/review/labels";
import { Select, TextArea, TextInput } from "@/components/ui/Fields";
import { PersonPicker } from "@/components/ui/PersonPicker";
import { Button, Card, Empty, ErrorNote, Pill, SkeletonRows } from "@/components/ui/Primitives";
import { ScanNote } from "@/components/ui/ScanNote";
import { api, errorText } from "@/lib/client";
import { fmtDate, fmtDateTime, locatorLabel } from "@/lib/format";
import type { Hint, Mention, Proposal } from "@/lib/types";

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
          setError(errorText(e, "Could not send it for review."));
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
    api<{ proposals: Proposal[] }>("/governance/proposals").then((r) => setProposals(r.proposals), (e) => setError(errorText(e, "Could not load proposals.")));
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
export function ProposalsAndUnchecked() {
  const [round, setRound] = useState(0);
  return <><Proposals key={round} /><Unchecked onProposed={() => setRound((n) => n + 1)} /></>;
}
