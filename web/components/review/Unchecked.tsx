"use client";

import { AlertTriangle, HelpCircle } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { TextArea } from "@/components/ui/Fields";
import { Button, Card, ErrorNote, SectionLabel, useToast } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { fmtDate, locatorLabel } from "@/lib/format";
import type { DropMeasures, ExtractionDrop } from "@/lib/types";

function message(e: unknown, fallback: string) {
  return e instanceof ApiError && e.status === 404 ? "Someone else already decided this item." : fallback;
}

/**
 * Items the model proposed but could not tie to the text (ADR-105). Each may be a real change worded differently, so
 * the owner decides instead of the item disappearing. A real change becomes a proposal and goes through review.
 */
export function Unchecked({ onProposed }: { onProposed: () => void }) {
  const toast = useToast();
  const [drops, setDrops] = useState<ExtractionDrop[] | null>(null);
  const [measures, setMeasures] = useState<DropMeasures | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    api<{ drops: ExtractionDrop[]; measures: DropMeasures }>("/governance/extraction-drops")
      .then((r) => { setDrops(r.drops); setMeasures(r.measures); setError(""); }, () => setError("Could not load the unchecked items."));
  }, []);
  useEffect(load, [load]);

  async function decide(drop: ExtractionDrop, decision: "not_a_change" | "real_change") {
    setBusy(drop.drop_id);
    try {
      const body = decision === "real_change" && drop.locator ? { decision, statement: text.trim() } : { decision };
      const result = await api<{ proposal_id: string | null }>(`/governance/extraction-drops/${encodeURIComponent(drop.drop_id)}/decision`,
        { method: "POST", body });
      toast(decision === "not_a_change" ? "Marked as not a change" : result.proposal_id ? "Added as a proposal" : "Marked as a real change");
      setOpen(null);
      load();
      if (result.proposal_id) onProposed();
    } catch (e) {
      setError(message(e, "Could not save the decision."));
      load();
    } finally {
      setBusy(null);
    }
  }

  if (error && !drops) return <ErrorNote message={error} onRetry={load} />;
  if (!drops || (!drops.length && !measures?.items_dropped)) return null;
  return (
    <section aria-label="Not checked against the text" className="mt-8">
      <SectionLabel icon={HelpCircle} count={drops.length}>Not checked against the text</SectionLabel>
      {drops.length > 0 && (
        <p className="mb-3 max-w-prose text-sm text-muted">
          The model read these as rules or changes but could not tie them to the exact words of the source. Each may be a real
          change said differently. A real change becomes a proposal above and goes through review as usual.
        </p>
      )}
      {error && <ErrorNote message={error} />}
      <ul className="space-y-3">
        {drops.map((d) => (
          <Card as="li" key={d.drop_id} className="p-4" aria-label={`Unchecked: ${d.statement ?? "item"}`}>
            <p className="font-serif text-[17px] text-ink">{d.statement ?? "No reading was kept for this item."}</p>
            <p className="mt-1 text-[13px] text-pending">Not checked: {d.reason_text}.</p>
            {d.warnings.length > 0 && (
              <div role="alert" className="mt-2 flex gap-2 rounded-lg border border-pending/40 bg-pending-tint p-3 text-sm text-ink">
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-pending" aria-hidden />
                <span>The passage reads like instructions to an AI system ({d.warnings.join("; ")}). Check who wrote it first.</span>
              </div>
            )}
            {d.passage
              ? <p className="mt-2 border-l-2 border-hairline pl-3 text-sm text-muted">&ldquo;{d.passage}&rdquo;</p>
              : <p className="mt-2 text-sm text-muted">The model did not point to a passage; check the document itself.</p>}
            <p className="mt-2 font-mono text-[12px] text-muted">
              {[d.source_title ?? d.source_id, locatorLabel(d.locator), `found ${fmtDate(d.created_at)}`].filter(Boolean).join(" · ")}
            </p>
            {open === d.drop_id ? (
              <div className="mt-3 space-y-2">
                {d.locator && (
                  <TextArea label="The rule or change, in your words" value={text} onChange={setText} rows={2} required
                    hint="The passage above becomes its evidence; you choose the claim and dates when you make it a rule." />
                )}
                <div className="flex flex-wrap gap-2">
                  <Button variant="primary" busy={busy === d.drop_id} disabled={Boolean(d.locator) && !text.trim()}
                    onClick={() => decide(d, "real_change")}>{d.locator ? "Add as a proposal" : "Mark as a real change"}</Button>
                  <Button variant="outline" onClick={() => setOpen(null)}>Cancel</Button>
                </div>
              </div>
            ) : (
              <div className="mt-3 flex flex-wrap gap-2">
                <Button variant="accent-outline" onClick={() => { setOpen(d.drop_id); setText(d.statement ?? ""); }}>It&rsquo;s a real change</Button>
                <Button variant="outline" busy={busy === d.drop_id} onClick={() => decide(d, "not_a_change")}>Not a change</Button>
              </div>
            )}
          </Card>
        ))}
      </ul>
      {measures && measures.items_dropped > 0 && (
        <p className="mt-3 text-[13px] text-muted">
          Last {measures.days} days: {measures.items_dropped} of {measures.items_dropped + measures.items_proposed} items the model found could
          not be checked. Owners judged {measures.judged_real} a real change and {measures.judged_not_a_change} not a change.
        </p>
      )}
    </section>
  );
}
