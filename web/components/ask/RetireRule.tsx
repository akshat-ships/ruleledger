"use client";

import { useEffect, useState } from "react";

import { Select, TextArea, TextInput } from "@/components/ui/Fields";
import { Button, ErrorNote, useToast } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { roleName } from "@/lib/format";

interface Reviewer { reviewer_id: string; role: string }

/** Owner: end a rule seen in an answer's sources. It becomes a retirement candidate; nothing changes until review. */
export function RetireRule({ versionId, statement }: { versionId: string; statement: string }) {
  const toast = useToast();
  const [open, setOpen] = useState(false);
  const [reviewers, setReviewers] = useState<Reviewer[]>([]);
  const [on, setOn] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [sent, setSent] = useState(false);
  useEffect(() => {
    if (open) api<{ reviewers: Reviewer[] }>("/governance/reviewers").then((r) => setReviewers(r.reviewers), () => setReviewers([]));
  }, [open]);
  if (sent) return <p className="px-1 text-xs text-muted">Retirement sent for review.</p>;
  if (!open) {
    return (
      <button type="button" onClick={() => setOpen(true)} className="px-1 text-xs text-muted underline-offset-2 hover:text-ink hover:underline">
        Retire this rule…
      </button>
    );
  }
  const send = async () => {
    setBusy(true);
    setError("");
    try {
      await api("/governance/rules/retirement", { method: "POST", body: { version_id: versionId, retire_on: on, reviewer_id: reviewer, rationale: why.trim() } });
      toast("Retirement sent for review");
      setSent(true);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not send the retirement.");
    } finally {
      setBusy(false);
    }
  };
  return (
    <div role="group" aria-label="Retire a rule" className="space-y-3 rounded-lg border border-hairline bg-surface p-3">
      <p className="line-clamp-2 font-serif text-[15px] text-ink">{statement}</p>
      <TextInput label="No longer applies from" type="date" value={on} onChange={setOn} required />
      <Select label="Reviewer (someone else)" value={reviewer} onChange={setReviewer} placeholder="Choose a reviewer"
        options={reviewers.map((r) => ({ value: r.reviewer_id, label: `${r.reviewer_id} · ${roleName(r.role)}` }))} />
      <TextArea label="Why it ends (for the reviewer)" value={why} onChange={setWhy} rows={2} required />
      <p className="text-xs text-muted">Nothing changes until the reviewer (and any approval chain) agrees. Answers for earlier dates keep using the rule.</p>
      {error && <ErrorNote message={error} />}
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" busy={busy} disabled={busy || !on || !reviewer || why.trim().length < 3} onClick={send}>Send for review</Button>
        <Button variant="ghost" disabled={busy} onClick={() => { setOpen(false); setError(""); }}>Cancel</Button>
      </div>
    </div>
  );
}
