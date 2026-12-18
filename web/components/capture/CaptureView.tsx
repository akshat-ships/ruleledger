"use client";

import { BookOpen, CheckCircle2, MessageSquare } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { PageColumns } from "@/components/shell/PageColumns";
import { MyProposals } from "@/components/capture/MyProposals";
import { Tabs, TextArea, TextInput } from "@/components/ui/Fields";
import { Button, Empty, ErrorNote, PageHeader, Pill, SectionLabel, SkeletonRows } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { fmtDate, personLabel } from "@/lib/format";
import { useUnseen } from "@/lib/updates";
import type { CaptureQuestion, Escalated } from "@/lib/types";

const REPLY_LABEL: Record<string, string> = {
  none: "Waiting for the expert",
  "waiting for owner": "Answered; waiting for the process owner",
  "being reviewed into the knowledge base": "Answered; being reviewed into the rules",
  "not taken in": "Answered; not taken into the rules",
};

function MyQuestions() {
  const [items, setItems] = useState<Escalated[] | null>(null);
  useEffect(() => {
    api<{ questions: Escalated[] }>("/questions/escalated").then((r) => setItems(r.questions), () => setItems([]));
  }, []);
  return (
    <div>
      <SectionLabel icon={MessageSquare} count={items?.length}>Questions you sent to experts</SectionLabel>
      <div className="mt-3">
        {!items && <SkeletonRows rows={2} height="h-12" />}
        {items?.length === 0 && <p className="text-sm text-muted">When the rules don&apos;t cover a question, you can send it to an expert from Ask.</p>}
        <ul className="space-y-2">
          {items?.map((q) => (
            <li key={q.job_id} className="rounded-lg border border-hairline bg-surface p-3">
              <p className="text-sm text-ink">{q.question}</p>
              <p className="mt-1 font-mono text-[12px] text-muted">to {personLabel(q.expert_name, q.expert_id)} · {fmtDate(q.escalated_at)}</p>
              <p className="mt-1 text-xs text-ink">{q.review_status === "dismissed" ? "Closed by the expert" : REPLY_LABEL[q.reply] ?? q.reply}</p>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

export function CaptureView() {
  const [questions, setQuestions] = useState<CaptureQuestion[] | null>(null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [state, setState] = useState<"idle" | "sending" | "sent">("idle");
  const [error, setError] = useState("");
  // Updates about what someone sent link to ?tab=sent.
  const [tab, setTab] = useState<"write" | "sent">(useSearchParams().get("tab") === "sent" ? "sent" : "write");
  const news = useUnseen("/capture", true);
  const load = useCallback(() => {
    api<{ questions: CaptureQuestion[] }>("/capture/questions").then((r) => setQuestions(r.questions), (e) => setError(e instanceof ApiError ? e.message : "Could not load the form."));
  }, []);
  useEffect(load, [load]);
  const ready = questions?.every((q) => !q.required || (answers[q.key] ?? "").trim());

  const main = (
    <div>
      <PageHeader title="Capture">Write down what you know: a supplier&apos;s habit, a client quirk, a workaround. The process owner reviews it before it is used.</PageHeader>
      <Tabs value={tab} onChange={setTab} tabs={[{ value: "write", label: "Write down know-how" }, { value: "sent", label: news && tab !== "sent" ? `What you sent (${news} new)` : "What you sent" }]} />
      {tab === "sent" ? <MyProposals /> : <>
      {error && <ErrorNote message={error} onRetry={load} />}
      {!questions && !error && <SkeletonRows rows={5} height="h-14" />}
      {state === "sent" ? (
        <Empty icon={CheckCircle2} title="Thank you">Your note is waiting for the process owner.
          <div className="mt-3"><Button onClick={() => { setAnswers({}); setState("idle"); }}>Write another</Button></div>
        </Empty>
      ) : questions && (
        <form className="space-y-4" onSubmit={async (e) => {
          e.preventDefault();
          setState("sending");
          setError("");
          try {
            const filled = Object.fromEntries(Object.entries(answers).filter(([, v]) => v.trim()).map(([k, v]) => [k, v.trim()]));
            await api("/capture/know-how", { method: "POST", body: { answers: filled } });
            setState("sent");
          } catch (err) {
            setError(err instanceof ApiError ? err.message : "Could not send your note.");
            setState("idle");
          }
        }}>
          {questions.map((q) => q.key === "subject"
            ? <TextInput key={q.key} label={q.ask} value={answers[q.key] ?? ""} onChange={(v) => setAnswers({ ...answers, [q.key]: v })} required={q.required} />
            : <TextArea key={q.key} label={q.ask} value={answers[q.key] ?? ""} onChange={(v) => setAnswers({ ...answers, [q.key]: v })} required={q.required} rows={2} />)}
          <div className="flex items-center gap-3">
            <Button type="submit" variant="primary" icon={BookOpen} busy={state === "sending"} disabled={!ready}>Send to the process owner</Button>
            <Pill>Reviewed before it is used</Pill>
          </div>
        </form>
      )}
      </>}
    </div>
  );
  return <PageColumns main={main} rail={<MyQuestions />} railLabel="Your questions" />;
}
