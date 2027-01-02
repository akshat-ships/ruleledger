"use client";

import { BellRing, Timer } from "lucide-react";
import { useEffect, useState } from "react";

import { REQUIRES_LABEL } from "@/components/review/labels";
import { Card, Empty, ErrorNote, Pill, SectionLabel, SkeletonRows } from "@/components/ui/Primitives";
import { api, errorText } from "@/lib/client";
import { fmtDate, fmtDateTime, personLabel } from "@/lib/format";
import type { ApprovalAlert, QueueItem } from "@/lib/types";

const ALERT: Record<ApprovalAlert["kind"], string> = { opened: "Asked", reminder: "Reminder", escalation: "Escalated" };

/** Owner: the approval requests, reminders and escalations sent for changes still in their chain. */
function Alerts() {
  const [alerts, setAlerts] = useState<ApprovalAlert[] | null>(null);
  useEffect(() => {
    api<{ alerts: ApprovalAlert[] }>("/governance/approval-alerts").then((r) => setAlerts(r.alerts), () => setAlerts([]));
  }, []);
  if (!alerts?.length) return null;
  return (
    <section className="mt-8">
      <SectionLabel icon={BellRing} count={alerts.length}>Approval requests, reminders and escalations sent</SectionLabel>
      <Card className="mt-3 overflow-hidden">
        <ul aria-label="Approval alerts sent">
          {alerts.map((a) => (
            <li key={`${a.candidate_id}/${a.step}/${a.kind}`} className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline px-4 py-3 text-sm last:border-0">
              <span className="text-ink">
                <span className={a.kind === "escalation" ? "font-semibold text-pending" : "font-semibold"}>{ALERT[a.kind]}</span>
                {" "}· step &ldquo;{a.step}&rdquo; · to {a.notify.join(", ") || "nobody configured"}
              </span>
              <span className="font-mono text-[12px] text-muted">{fmtDateTime(a.raised_at)}{a.due_at ? ` · due ${fmtDateTime(a.due_at)}` : ""}</span>
            </li>
          ))}
        </ul>
      </Card>
    </section>
  );
}

export function Queue() {
  const [items, setItems] = useState<QueueItem[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api<{ reviews: QueueItem[] }>("/governance/review-queue").then((r) => setItems(r.reviews), (e) => setError(errorText(e, "Could not load the queue.")));
  }, []);
  if (error) return <ErrorNote message={error} />;
  if (!items) return <SkeletonRows rows={3} height="h-12" />;
  return <>{items.length ? <QueueList items={items} /> : <Empty icon={Timer} title="No reviews in progress">Assigned reviews and their deadlines appear here.</Empty>}<Alerts /></>;
}

function QueueList({ items }: { items: QueueItem[] }) {
  return (
    <Card className="overflow-hidden">
      {items.map((q) => (
        <div key={q.candidate_id} className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline px-4 py-3 text-sm last:border-0">
          <span className="min-w-0">
            <span className="block font-medium text-ink">{q.topic && q.rule ? `${q.topic}: ${q.rule}` : "A proposed rule change"}</span>
            <span className="block text-muted">With {personLabel(q.reviewer_name, q.reviewer_id)}{!q.reviewer_allowed && <span className="text-correction"> · cannot approve: needs {REQUIRES_LABEL[q.requires] ?? "another reviewer"}</span>}</span>
          </span>
          <span className="flex items-center gap-2">
            {q.risk === "high" && <Pill>High risk</Pill>}
            {q.overdue ? <Pill icon={Timer}>Overdue</Pill> : <span className="font-mono text-[12px] text-muted">due {fmtDate(q.due_at)}</span>}
          </span>
        </div>
      ))}
    </Card>
  );
}
