"use client";

import { BookOpen, CheckCircle2, CircleDashed, FileText, Inbox, MessageSquare, Mic, XCircle } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { Empty, ErrorNote, Pill, SectionLabel, SkeletonRows } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { fmtDate } from "@/lib/format";
import { SEEN_EVENT } from "@/lib/updates";
import type { MyProposals as Data, ProposalChange, SentItem } from "@/lib/types";

const KIND = {
  message: { icon: MessageSquare, label: "Teams message" },
  meeting: { icon: Mic, label: "Meeting transcript" },
  expert_reply: { icon: MessageSquare, label: "Your expert answer" },
  know_how: { icon: BookOpen, label: "Know-how" },
  upload: { icon: FileText, label: "Document" },
} as const;

const names = (list: string[]) => list.length <= 2 ? list.join(" and ") : `${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}`;

/** Where one change is, in a sentence the proposer can act on. */
export function stageText(c: ProposalChange): string {
  switch (c.stage) {
    case "waiting_to_send": return "Waiting for the process owner to send it for review.";
    case "in_approval": return `In approval at ${c.step}: waiting on ${names(c.waiting_on)}${c.due_at ? `, due ${fmtDate(c.due_at)}` : ""}.`;
    case "final_review": return `With ${names(c.waiting_on)} for the final review.`;
    case "published": return `Published on ${fmtDate(c.at!)}. It is now the rule people get.`;
    case "not_approved": return `Not approved${c.at ? ` on ${fmtDate(c.at)}` : ""}${c.reason ? `: ${c.reason}` : "."}`;
    case "corroborated": return `It states a rule already in force, so it was added to that rule as evidence${c.at ? ` on ${fmtDate(c.at)}` : ""}. The rule is unchanged.`;
  }
}

const STAGE_PILL: Record<ProposalChange["stage"], { label: string; tone: "neutral" | "pending" | "current" | "struck" }> = {
  waiting_to_send: { label: "Not sent yet", tone: "neutral" },
  in_approval: { label: "In approval", tone: "pending" },
  final_review: { label: "Final review", tone: "pending" },
  published: { label: "Published", tone: "current" },
  not_approved: { label: "Not approved", tone: "struck" },
  corroborated: { label: "Backs a rule", tone: "current" },
};

/** Marks an item whose news the person hasn't seen before this visit. */
function NewMark() {
  return (
    <span className="inline-flex items-center gap-1 align-middle text-xs font-semibold text-signal-ink">
      <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-signal" />Updated
    </span>
  );
}

function Change({ c }: { c: ProposalChange }) {
  const pill = STAGE_PILL[c.stage];
  return (
    <li className="space-y-1 rounded-md border border-hairline bg-canvas p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p className={c.statement ? "text-sm text-ink" : "text-sm text-muted"}>
          {c.statement ?? "A change to a rule. You can't open its source, so its wording isn't shown."}
          {c.retirement && c.statement ? " (retire this rule)" : ""}
        </p>
        <span className="flex items-center gap-1.5">{c.new && <NewMark />}<Pill tone={pill.tone}>{pill.label}</Pill></span>
      </div>
      <p className="text-xs text-muted">{stageText(c)}</p>
    </li>
  );
}

function status(item: SentItem) {
  switch (item.status) {
    case "waiting_owner": return { icon: CircleDashed, text: "Waiting for the process owner to take it in." };
    case "not_taken": return { icon: XCircle,
      text: `Not taken in${item.decided_by_name ? ` by ${item.decided_by_name}` : ""}${item.decided_at ? ` on ${fmtDate(item.decided_at)}` : ""}${item.note ? `: ${item.note}` : "."}` };
    case "checking": return { icon: CircleDashed, text: "Taken in. It's being checked before it's read." };
    case "read": return { icon: CheckCircle2,
      text: item.found_waiting > 0
        ? `Read. ${item.found_waiting} possible ${item.found_waiting === 1 ? "rule is" : "rules are"} waiting for the process owner.`
        : item.changes.length ? "Read."
        : item.extraction === "reading" ? "Read. Ruleledger is looking for rules in it."
        : item.extraction === "done" ? "Read. No rule or rule change was found in it. If it does change how work is done, add it as know-how and say what changed."
        : "Read. No rule change has come out of it so far." };
  }
}

function Sent({ item }: { item: SentItem }) {
  const kind = KIND[item.kind] ?? KIND.upload;
  const s = status(item);
  return (
    <li className="space-y-2 rounded-lg border border-hairline bg-surface p-4">
      <div className="flex items-start gap-2">
        <kind.icon className="mt-0.5 h-4 w-4 shrink-0 text-muted" aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="break-words text-sm font-medium text-ink">{item.title}{item.new && <> <NewMark /></>}</p>
          <p className="text-xs text-muted">{kind.label} · sent {fmtDate(item.sent_at)}</p>
        </div>
      </div>
      <p className="flex items-start gap-1.5 text-sm text-ink">
        <s.icon className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted" aria-hidden />{s.text}
      </p>
      {item.changes.length > 0 && (
        <ul className="space-y-2" aria-label={`Changes from ${item.title}`}>
          {item.changes.map((c) => <Change key={c.candidate_id} c={c} />)}
        </ul>
      )}
    </li>
  );
}

export function MyProposals() {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<Data>("/governance/my-proposals").then((d) => {
      setError(""); setData(d);
      // Looking at the list is seeing the news: clear it (the marks stay for this visit) and the badge with it.
      if (d.unseen) api("/governance/my-proposals/seen", { method: "POST", body: {} }).then(() => window.dispatchEvent(new Event(SEEN_EVENT)), () => undefined);
    }, (e) => setError(e instanceof ApiError ? e.message : "Could not load what you sent."));
  }, []);
  useEffect(load, [load]);
  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!data) return <SkeletonRows rows={3} height="h-20" />;
  if (!data.sent.length && !data.changes.length) {
    return (
      <Empty icon={Inbox} title="Nothing sent in the last 90 days">
        Use &ldquo;Send to Ruleledger&rdquo; on a Teams message, add Ruleledger to a meeting, or write down know-how here. You can follow each one from this page.
      </Empty>
    );
  }
  return (
    <div className="space-y-6">
      <p className="text-sm text-muted">The last {data.days} days. Each item shows where it is and who has it now.
        {data.unseen ? ` ${data.unseen} ${data.unseen === 1 ? "has" : "have"} been updated since you last looked.` : ""}
        {" "}You also hear by email or Teams when something is decided, unless you chose to see updates here only.</p>
      {data.sent.length > 0 && (
        <section className="space-y-3">
          <SectionLabel icon={Inbox} count={data.sent.length}>What you sent in</SectionLabel>
          <ul className="space-y-3" aria-label="What you sent in">{data.sent.map((item) => <Sent key={item.id} item={item} />)}</ul>
        </section>
      )}
      {data.changes.length > 0 && (
        <section className="space-y-3">
          <SectionLabel icon={FileText} count={data.changes.length}>Changes you put forward</SectionLabel>
          <ul className="space-y-2" aria-label="Changes you put forward">{data.changes.map((c) => <Change key={c.candidate_id} c={c} />)}</ul>
        </section>
      )}
    </div>
  );
}
