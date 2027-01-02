"use client";

import { AlertTriangle, ShieldCheck } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { Select, TextArea, TextInput } from "@/components/ui/Fields";
import { PersonPicker } from "@/components/ui/PersonPicker";
import { Button, Card, Empty, ErrorNote, Pill, SkeletonRows, useToast } from "@/components/ui/Primitives";
import { api, errorText } from "@/lib/client";
import { fmtDate } from "@/lib/format";
import type { Finding } from "@/lib/types";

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
      setError(errorText(e, "Could not save."));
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
export function Health() {
  const [findings, setFindings] = useState<Finding[] | null>(null);
  const [error, setError] = useState("");
  const toast = useToast();
  const load = useCallback(() => {
    api<{ findings: Finding[] }>("/governance/findings").then((r) => { setError(""); setFindings(r.findings); },
      (e) => setError(errorText(e, "Could not load rule health.")));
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
