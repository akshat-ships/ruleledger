"use client";

import { Hourglass, Timer } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { useMe } from "@/components/shell/Me";
import { Select } from "@/components/ui/Fields";
import { Card, Empty, ErrorNote, PageHeader, SectionLabel, SkeletonRows } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { cx, fmtDate } from "@/lib/format";
import type { LeadTimeChange, LeadTimeReport } from "@/lib/types";

/** "3 h", "2.5 days": hours below two days, days above. */
export function duration(hours: number | null | undefined): string {
  if (hours === null || hours === undefined) return "not yet";
  if (hours < 1) return `${Math.max(1, Math.round(hours * 60))} min`;
  if (hours < 48) return `${Math.round(hours * 10) / 10} h`;
  return `${Math.round((hours / 24) * 10) / 10} days`;
}

const SEGMENT = (name: string) =>
  name === "pickup" ? "turning it into a proposed rule" : name === "final" ? "final review" : name === "adoption" ? "people acknowledging"
    : name.startsWith("step:") ? `approval step "${name.slice(5)}"` : name;

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <Card className="p-4">
      <p className="text-xs text-muted">{label}</p>
      <p className="mt-1 font-serif text-2xl font-semibold text-ink">{value}</p>
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </Card>
  );
}

function ChangeRow({ change, longest }: { change: LeadTimeChange; longest: number }) {
  const before = change.segments.filter((s) => s.name !== "adoption");
  const adoption = change.segments.find((s) => s.name === "adoption");
  const width = longest > 0 ? Math.max(2, Math.round((change.lead_hours / longest) * 100)) : 0;
  return (
    <Card as="li" className="space-y-2 p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="font-serif text-[16px] text-ink">{change.statement}</p>
        <p className="font-serif text-lg font-semibold text-ink">{duration(change.lead_hours)}</p>
      </div>
      <div className="h-2 w-full rounded-full bg-fill" aria-hidden>
        <div className="h-2 rounded-full bg-accent" style={{ width: `${width}%` }} />
      </div>
      <p className="text-xs text-muted">
        Said {fmtDate(change.said_at)}, published {fmtDate(change.published_at)}.
        {change.waited_longest ? ` Waited longest on ${SEGMENT(change.waited_longest)}.` : ""}
      </p>
      <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink" aria-label="Where the time went">
        {before.map((s) => (
          <li key={s.name} className={cx(s.name === change.waited_longest && "font-semibold")}>{SEGMENT(s.name)}: {duration(s.hours)}</li>
        ))}
        <li className="text-muted">
          acknowledged by {change.acknowledged} of {change.notified}{adoption?.hours !== null && adoption?.hours !== undefined ? `, 80% after ${duration(adoption.hours)}` : ""}
        </li>
      </ul>
    </Card>
  );
}

/** Owner: how long rule changes take from being said to being published, and where they wait. */
export function LeadTimeView({ embedded = false }: { embedded?: boolean }) {
  const { me } = useMe();
  const [days, setDays] = useState("90");
  const [report, setReport] = useState<LeadTimeReport | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<LeadTimeReport>(`/governance/lead-times?days=${days}`).then((r) => { setError(""); setReport(r); },
      (e) => setError(e instanceof ApiError ? e.message : "Could not load lead times."));
  }, [days]);
  useEffect(load, [load]);
  if (me && me.role !== "owner") return <Empty icon={Timer} title="For process owners">Lead times are shown to process owners.</Empty>;
  const s = report?.summary;
  const longest = Math.max(0, ...(report?.changes ?? []).map((c) => c.lead_hours));
  return (
    <div>
      {(() => {
        const period = <div className="w-40"><Select label="Period" value={days} onChange={(v) => { setReport(null); setDays(v); }}
          options={[{ value: "30", label: "Last 30 days" }, { value: "90", label: "Last 90 days" }, { value: "366", label: "Last year" }]} /></div>;
        return embedded ? <div className="mb-4 flex justify-end">{period}</div> : <PageHeader title="Lead time" actions={period}>How long rule changes take, from first message to published.</PageHeader>;
      })()}
      {error && <ErrorNote message={error} onRetry={load} />}
      {!report && !error && <SkeletonRows rows={3} height="h-24" />}
      {report && s && (
        <div className="space-y-8">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4" aria-label="Summary">
            <Stat label="Typical change, said to published" value={duration(s.lead_hours_median)} hint={`median of ${s.published} published`} />
            <Stat label="Slowest 1 in 10" value={duration(s.lead_hours_p90)} hint="90th percentile" />
            <Stat label="Published within a day" value={s.within_one_day === null ? "—" : `${Math.round(s.within_one_day * 100)}%`} hint="the target" />
            <Stat label="Acknowledged by 80% of people told" value={s.adopted_share === null ? "—" : `${Math.round(s.adopted_share * 100)}%`} hint="of changes" />
          </div>
          {report.in_flight.length > 0 && (
            <section>
              <SectionLabel icon={Hourglass} count={report.in_flight.length}>Still waiting</SectionLabel>
              <ul className="mt-3 space-y-2" aria-label="Still waiting">
                {report.in_flight.map((c) => (
                  <Card as="li" key={c.candidate_id} className="flex flex-wrap items-baseline justify-between gap-2 p-3">
                    <span className="font-serif text-[15px] text-ink">{c.statement}</span>
                    <span className="text-xs text-muted">waiting on {c.waiting_on.join(", ")} · {duration(c.age_hours)} since it was said</span>
                  </Card>
                ))}
              </ul>
            </section>
          )}
          {report.not_yet_proposed.open_cases > 0 && (
            <p className="text-sm text-muted">
              {report.not_yet_proposed.open_cases} more {report.not_yet_proposed.open_cases === 1 ? "change was" : "changes were"} found in conversations
              and {report.not_yet_proposed.open_cases === 1 ? "is" : "are"} not yet proposed as a rule
              {report.not_yet_proposed.oldest_said_at ? `, the oldest said ${fmtDate(report.not_yet_proposed.oldest_said_at)}` : ""}.
            </p>
          )}
          <section>
            <SectionLabel icon={Timer} count={report.changes.length}>Published changes, slowest first</SectionLabel>
            {report.changes.length === 0
              ? <div className="mt-3"><Empty icon={Timer} title="Nothing published in this period">Published changes and their timings appear here.</Empty></div>
              : <ul className="mt-3 space-y-2" aria-label="Published changes">{report.changes.map((c) => <ChangeRow key={c.change_id} change={c} longest={longest} />)}</ul>}
          </section>
          <p className="text-xs text-muted">Calendar time. The clock starts at the first message that said the change and stops when it is published;
            acknowledgement is shown separately.</p>
        </div>
      )}
    </div>
  );
}
