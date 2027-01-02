"use client";

import { AlertTriangle, Download, FileCheck2, XCircle } from "lucide-react";
import { useEffect, useState } from "react";

import { TextArea } from "@/components/ui/Fields";
import { Button, Card, ErrorNote, SkeletonRows } from "@/components/ui/Primitives";
import { api, download, errorText } from "@/lib/client";
import type { UploadPreview } from "@/lib/types";

/** Second-person check of a quarantined document before the owner can release it for processing. */
export function UploadReview({ uploadId, receiptId, onDone }: { uploadId: string; receiptId: string; onDone: () => void }) {
  const [doc, setDoc] = useState<UploadPreview | null>(null);
  const [rationale, setRationale] = useState("");
  const [inspected, setInspected] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const base = `/governance/uploads/${encodeURIComponent(uploadId)}/reviews/${encodeURIComponent(receiptId)}`;
  useEffect(() => {
    api<UploadPreview>(base).then(setDoc, (e) => setError(errorText(e, "Could not load this document.")));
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
      setError(errorText(e, "Could not save the decision."));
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
          <Button icon={Download} onClick={() => download(`${base}/original`, `review-original.${ext}`).catch((e) => setError(errorText(e, "Could not download the original.")))}>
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
