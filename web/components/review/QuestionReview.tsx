"use client";

import { useEffect, useState } from "react";

import { TextArea } from "@/components/ui/Fields";
import { Button, ErrorNote, SkeletonRows } from "@/components/ui/Primitives";
import { api, errorText } from "@/lib/client";
import type { QuestionPreview } from "@/lib/types";

/** An escalated question assigned to this expert: answer it (the answer goes to the owner, not straight into the rules) or close it. */
export function QuestionReview({ id, onDone }: { id: string; onDone: () => void }) {
  const [question, setQuestion] = useState<QuestionPreview | null>(null);
  const [reply, setReply] = useState("");
  const [closing, setClosing] = useState(false);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api<QuestionPreview>(`/governance/questions/${encodeURIComponent(id)}`).then(setQuestion, (e) => setError(errorText(e, "Could not load this question.")));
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
      setError(errorText(e, "Could not save."));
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
