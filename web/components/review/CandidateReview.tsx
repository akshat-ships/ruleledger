"use client";

import { AlertTriangle, CheckCircle2, FileText, Link2, XCircle } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { ChainProgress } from "@/components/review/Approvals";
import { Select, TextArea } from "@/components/ui/Fields";
import { Button, Card, ErrorNote, SectionLabel, SkeletonRows } from "@/components/ui/Primitives";
import { ScanNote } from "@/components/ui/ScanNote";
import { ApiError, api, errorText } from "@/lib/client";
import { fmtDate, locatorLabel } from "@/lib/format";
import type { Action, CandidatePreview, ChangeRouting } from "@/lib/types";

const ACTION: Record<Action, string> = {
  publish: "Publish as a new rule",
  replace: "Replace the current rule",
  corroborate: "Same as a current rule: keep that one",
  reject: "Reject",
  practice_tip: "Keep as a practice tip, not a rule",
  owner_decision: "Needs the process owner's decision",
  retire: "Retire the rule from this date",
};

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
export function CandidateReview({ id, onDone }: { id: string; onDone: () => void }) {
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
      (e) => setError(errorText(e, "Could not load this review.")),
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
      setError(e instanceof ApiError && e.status === 404 ? "Something changed since you opened this review. It has been reloaded; check it again." : errorText(e, "Could not save the decision."));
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
