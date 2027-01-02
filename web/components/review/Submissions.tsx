"use client";

import { MessageSquare } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { TextArea } from "@/components/ui/Fields";
import { Button, Card, Empty, ErrorNote, Pill, SkeletonRows } from "@/components/ui/Primitives";
import { api, errorText } from "@/lib/client";
import { cx, fmtDate, personLabel } from "@/lib/format";
import type { Submission } from "@/lib/types";

export function Submissions() {
  const [items, setItems] = useState<Submission[] | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<{ submissions: Submission[] }>("/governance/submissions").then((r) => setItems(r.submissions), (e) => setError(errorText(e, "Could not load submissions.")));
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
                  setError(errorText(e, "Could not save."));
                }
              }}>{accept ? "Take it in" : "Not needed"}</Button>
            ))}
          </div>
        </Card>
      ))}
    </ul>
  );
}
