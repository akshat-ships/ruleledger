"use client";

import { CheckCircle2, FileText, ShieldCheck, XCircle } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { Brand } from "@/components/shell/AppShell";
import { TextArea } from "@/components/ui/Fields";
import { Button, Card, ErrorNote, SectionLabel, SkeletonRows } from "@/components/ui/Primitives";
import { ScanNote } from "@/components/ui/ScanNote";
import { conflictDetail } from "@/lib/client";
import { fmtDate, fmtDateTime } from "@/lib/format";
import type { LinkPreview } from "@/lib/types";

const TOKEN = /^[A-Za-z0-9_-]{43}$/;
const GONE = "This approval link is not valid any more. Ask the person who sent it for a new one.";

async function call<T>(action: "preview" | "decision", body: unknown): Promise<T> {
  const response = await fetch(`/api/approval-link/${action}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), cache: "no-store",
  });
  if (response.ok) return (await response.json()) as T;
  if (response.status === 404) throw new Error(GONE);
  throw new Error((await conflictDetail(response)) ?? "Ruleledger is unavailable right now. Try again in a few minutes.");
}

/** The page a client approver opens from their e-mail: one change, read it, approve or reject with a reason. No account. */
export function ApproveView() {
  const token = useRef<string | null>(null);  // null: not read yet; "": no usable token
  const [preview, setPreview] = useState<LinkPreview | null>(null);
  const [error, setError] = useState("");
  const [rationale, setRationale] = useState("");
  const [busy, setBusy] = useState<"" | "approve" | "reject">("");
  const [done, setDone] = useState<"" | "approved" | "rejected">("");

  const load = useCallback(() => {
    const ask = token.current ? call<LinkPreview>("preview", { token: token.current }) : Promise.reject(new Error(GONE));
    ask.then((p) => { setError(""); setPreview(p); }, (e: Error) => setError(e.message));
  }, []);
  useEffect(() => {
    // The token arrives after '#', which browsers never send to a server; take it out of the address bar and history too.
    // Read once: in development React runs effects twice, and the second run finds the fragment already removed.
    if (token.current === null) {
      const found = new URLSearchParams(window.location.hash.slice(1)).get("t");
      window.history.replaceState(null, "", window.location.pathname);
      token.current = found && TOKEN.test(found) ? found : "";
    }
    load();
  }, [load]);

  const decide = async (approve: boolean) => {
    if (!token.current || !preview) return;
    setBusy(approve ? "approve" : "reject");
    setError("");
    try {
      await call("decision", { token: token.current, decision_digest: preview.decision_digest, approve, rationale: rationale.trim() });
      setDone(approve ? "approved" : "rejected");
    } catch (e) {
      setError((e as Error).message);
      if ((e as Error).message !== GONE) { setPreview(null); load(); }  // edited meanwhile: show the new version
    } finally {
      setBusy("");
    }
  };

  return (
    <main className="min-h-screen bg-canvas px-4 py-8 md:py-12">
      <div className="mx-auto max-w-[720px] space-y-6">
        <header className="flex items-center gap-3">
          <Brand />
          <div>
            <p className="eyebrow">Ruleledger</p>
            <h1 className="font-display text-xl font-semibold text-ink">Approve a rule change</h1>
          </div>
        </header>
        {done ? (
          <Card className="space-y-2 p-6" role="status">
            <p className="flex items-center gap-2 font-display text-lg font-semibold text-ink">
              {done === "approved" ? <CheckCircle2 className="h-5 w-5 text-rose" aria-hidden /> : <XCircle className="h-5 w-5 text-rose" aria-hidden />}
              {done === "approved" ? "Thank you. Your approval is recorded." : "Thank you. Your rejection is recorded."}
            </p>
            <p className="text-sm text-muted">The team has been told. This link no longer works; you can close this page.</p>
          </Card>
        ) : error && !preview ? (
          <ErrorNote message={error} onRetry={error === GONE ? undefined : load} />
        ) : !preview ? (
          <SkeletonRows rows={3} height="h-24" />
        ) : (
          <article className="space-y-6" aria-label="Change to approve">
            <Card className="space-y-3 p-6">
              <p className="text-sm text-muted">Dear {preview.approver}, this change for {preview.company} is waiting for your approval at &ldquo;{preview.step}&rdquo;
                {preview.due_at ? `, due ${fmtDateTime(preview.due_at)}` : ""}.</p>
              <p className="font-display text-xl font-semibold leading-snug text-ink">{preview.statement}</p>
              <p className="font-mono text-[11px] text-muted">
                effective {fmtDate(preview.valid_from)}{preview.valid_to ? ` – ${fmtDate(preview.valid_to)}` : ""}
                {Object.entries(preview.applicability).map(([k, v]) => ` · ${k}: ${v}`).join("")}
              </p>
            </Card>
            {preview.evidence_shared && (
              <div>
                <SectionLabel icon={FileText} count={preview.passages.length}>Where this comes from</SectionLabel>
                <ul className="mt-3 space-y-2">
                  {preview.passages.map((p) => (
                    <li key={`${p.source_id}/${p.locator}`}>
                      <Card className="p-3">
                        <p className="font-mono text-[11px] text-muted">{[p.title ?? p.source_id, p.citation].filter(Boolean).join(" · ")}</p>
                        <p className="mt-1 text-sm text-ink">{p.text ?? "The passage is no longer available."}</p>
                        <ScanNote confidence={p.ocr_confidence} />
                      </Card>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <Card className="space-y-3 p-6">
              <TextArea label="Your reason (kept with your decision)" value={rationale} onChange={setRationale} required maxLength={2000} />
              {error && <ErrorNote message={error} />}
              <div className="flex flex-wrap gap-2">
                <Button variant="primary" icon={CheckCircle2} busy={busy === "approve"} disabled={!rationale.trim() || !!busy} onClick={() => decide(true)}>Approve</Button>
                <Button variant="outline" icon={XCircle} busy={busy === "reject"} disabled={!rationale.trim() || !!busy} onClick={() => decide(false)}>Reject</Button>
              </div>
            </Card>
            <p className="flex items-start gap-2 text-xs text-muted">
              <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden />
              This link is for you only, works once and expires {fmtDateTime(preview.expires_at)}. Nothing changes until the people who
              must approve have done so.
            </p>
          </article>
        )}
      </div>
    </main>
  );
}
