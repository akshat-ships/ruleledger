"use client";

import { ClipboardCheck, FileText, MessageSquare } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { CandidateReview } from "@/components/review/CandidateReview";
import { QuestionReview } from "@/components/review/QuestionReview";
import { UploadReview } from "@/components/review/UploadReview";
import { Empty, ErrorNote, SkeletonRows } from "@/components/ui/Primitives";
import { api, errorText } from "@/lib/client";
import { cx } from "@/lib/format";

type Item = { kind: "candidate" | "question"; id: string } | { kind: "document"; id: string; receipt: string };

export function Assigned() {
  const [items, setItems] = useState<Item[] | null>(null);
  const [selected, setSelected] = useState<Item | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    Promise.all([
      api<{ candidates: string[]; questions: string[] }>("/governance/pending"),
      api<{ reviews: { upload_id: string; receipt_id: string }[] }>("/governance/upload-reviews"),
    ]).then(([p, u]) => {
      const all: Item[] = [...p.candidates.map((id) => ({ kind: "candidate" as const, id })), ...p.questions.map((id) => ({ kind: "question" as const, id })),
        ...u.reviews.map((r) => ({ kind: "document" as const, id: r.upload_id, receipt: r.receipt_id }))];
      setItems(all);
      setSelected((s) => s ?? all[0] ?? null);
    }, (e) => setError(errorText(e, "Could not load your reviews.")));
  }, []);
  useEffect(load, [load]);
  const done = () => { setSelected(null); load(); };

  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!items) return <SkeletonRows rows={3} />;
  if (!items.length) return <Empty icon={ClipboardCheck} title="Nothing waiting for you">Rules, questions and documents assigned to you appear here.</Empty>;
  const count = { candidate: 0, question: 0, document: 0 };
  const ICON = { candidate: ClipboardCheck, question: MessageSquare, document: FileText };
  const NAME = { candidate: "Rule", question: "Question", document: "Document" };
  return (
    <div className="grid gap-6 lg:grid-cols-[220px_1fr]">
      <ul className="flex gap-2 overflow-x-auto lg:block lg:space-y-1" aria-label="Assigned to you">
        {items.map((item) => {
          const Icon = ICON[item.kind];
          const n = ++count[item.kind];
          const active = selected?.kind === item.kind && selected.id === item.id;
          return (
            <li key={item.kind + item.id} className="shrink-0">
              <button type="button" onClick={() => setSelected(item)} aria-current={active ? "true" : undefined}
                className={cx("flex w-full items-center gap-2 rounded-md px-3 py-2 text-left text-sm", active ? "bg-accent-tint text-accent" : "text-ink hover:bg-fill")}>
                <Icon className="h-4 w-4" aria-hidden />{NAME[item.kind]} {n}
              </button>
            </li>
          );
        })}
      </ul>
      <div>
        {selected?.kind === "candidate" && <CandidateReview key={selected.id} id={selected.id} onDone={done} />}
        {selected?.kind === "question" && <QuestionReview key={selected.id} id={selected.id} onDone={done} />}
        {selected?.kind === "document" && <UploadReview key={selected.id} uploadId={selected.id} receiptId={selected.receipt} onDone={done} />}
      </div>
    </div>
  );
}
