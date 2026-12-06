"use client";

import { MessageCircleQuestion, Search } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { TextInput } from "@/components/ui/Fields";
import { Card, Empty, ErrorNote, SkeletonRows } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { fmtDateTime } from "@/lib/format";
import type { AskedQuestion } from "@/lib/types";

/** Owner: questions people asked in connected channels and mailboxes. Repeated questions point at missing or unclear rules. */
export function QuestionsAsked() {
  const [items, setItems] = useState<AskedQuestion[] | null>(null);
  const [filter, setFilter] = useState("");
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<{ questions: AskedQuestion[] }>("/governance/questions-asked?limit=200").then((r) => { setError(""); setItems(r.questions); },
      (e) => setError(e instanceof ApiError ? e.message : "Could not load questions."));
  }, []);
  useEffect(load, [load]);
  const shown = useMemo(() => {
    const words = filter.toLowerCase().split(/\s+/).filter(Boolean);
    return (items ?? []).filter((q) => words.every((w) => q.question.toLowerCase().includes(w)));
  }, [items, filter]);
  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!items) return <SkeletonRows rows={4} height="h-14" />;
  if (!items.length) return <Empty icon={MessageCircleQuestion} title="No questions found yet">Questions people ask in connected channels and mailboxes appear here, so you can see which rules are missing or unclear.</Empty>;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <p className="text-sm text-muted">{items.length} questions asked in your sources. The same question asked again and again usually means a rule is missing or unclear.</p>
        <div className="w-full sm:w-64"><TextInput label="Filter" value={filter} onChange={setFilter} maxLength={100} /></div>
      </div>
      {!shown.length ? <Empty icon={Search} title="No question matches that filter" /> : (
        <Card className="overflow-hidden">
          <ul aria-label="Questions asked">
            {shown.map((q) => (
              <li key={`${q.source_id}/${q.revision_id}/${q.unit}`} className="border-b border-hairline px-4 py-3 last:border-0">
                <p className="text-sm text-ink">{q.question}</p>
                <p className="mt-1 font-mono text-[11px] text-muted">{q.title ?? "Connected source"} · {fmtDateTime(q.asked_at)}</p>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
