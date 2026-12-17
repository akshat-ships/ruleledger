"use client";

import { ArrowDownRight, ArrowUpRight, Gauge, Pencil, Scale } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { duration } from "@/components/insights/LeadTimeView";
import { Select, TextInput } from "@/components/ui/Fields";
import { Button, Card, ErrorNote, SectionLabel, SkeletonRows, useToast } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { fmtDate } from "@/lib/format";
import type { ValueComparison, ValueReport } from "@/lib/types";

const n = (v: number) => v.toLocaleString("en-IN", { maximumFractionDigits: 2 });

/** The path one message takes, in order; each row's bar is its share of what was read. */
function Funnel({ f }: { f: ValueReport["funnel"] }) {
  const steps = [
    { label: "Messages read", value: f.messages_read, note: f.documents_read ? `and ${n(f.documents_read)} documents` : undefined },
    { label: "Set aside as noise", value: f.set_aside_as_noise, note: "thanks, chatter, auto-replies, spoofed mail" },
    { label: "Possible rule changes", value: f.possible_changes, note: f.questions_in_chat ? `${n(f.questions_in_chat)} more were questions` : undefined },
    { label: "Proposals found", value: f.proposals_found, note: "includes documents" },
    { label: "Sent for review", value: f.sent_for_review },
    { label: "Approved and live", value: f.approved_live, note: f.not_approved ? `${n(f.not_approved)} not approved` : undefined },
  ];
  const top = Math.max(1, ...steps.map((s) => s.value));
  return (
    <Card className="p-4">
      <ol className="space-y-3" aria-label="From messages to live rules">
        {steps.map((s, i) => (
          <li key={s.label} className="space-y-1">
            <div className="flex items-baseline justify-between gap-3">
              <span className="text-sm text-ink">{i + 1}. {s.label}</span>
              <span className="font-mono text-sm text-ink">{n(s.value)}</span>
            </div>
            <div className="h-2 w-full rounded-full bg-fill" aria-hidden>
              <div className="h-2 rounded-full bg-accent" style={{ width: `${s.value ? Math.max(1, (s.value / top) * 100) : 0}%` }} />
            </div>
            {s.note && <p className="text-xs text-muted">{s.note}</p>}
          </li>
        ))}
      </ol>
      <p className="mt-4 border-t border-hairline pt-3 text-sm text-ink">
        Caught on the way: {n(f.conflicts_flagged)} {f.conflicts_flagged === 1 ? "pair" : "pairs"} of rules that disagree,
        {" "}{n(f.outdated_flagged)} {f.outdated_flagged === 1 ? "rule" : "rules"} whose source was replaced.
      </p>
    </Card>
  );
}

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <Card className="p-4">
      <p className="text-xs text-muted">{label}</p>
      <p className="mt-1 font-serif text-2xl font-semibold text-ink">{value}</p>
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </Card>
  );
}

const UNIT: Record<ValueComparison["metric"], string> = {
  lookup_minutes: "min", expert_questions_per_week: "a week", decision_to_live_days: "days", rework_per_month: "a month",
};

function BaselineForm({ row, onDone, onCancel }: { row: ValueComparison; onDone: () => void; onCancel: () => void }) {
  const [before, setBefore] = useState(row.before?.toString() ?? "");
  const [basis, setBasis] = useState(row.basis ?? "");
  const [on, setOn] = useState(row.measured_on ?? "");
  const [now, setNow] = useState(row.now_source === "owner" ? row.now?.toString() ?? "" : "");
  const [nowOn, setNowOn] = useState(row.now_measured_on ?? "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const later = row.metric === "rework_per_month";
  const ready = before !== "" && Number(before) >= 0 && basis.trim() && on && (!now || nowOn);
  return (
    <div className="space-y-3 rounded-md border border-hairline bg-canvas p-3" aria-label={`Baseline for ${row.label}`}>
      <div className="grid gap-3 sm:grid-cols-2">
        <TextInput label={`Before the pilot (${UNIT[row.metric]})`} type="number" min={0} max={100000} value={before} onChange={setBefore} required />
        <TextInput label="Measured on" type="date" value={on} onChange={setOn} required />
      </div>
      <TextInput label="How it was measured" value={basis} onChange={setBasis} maxLength={500} required />
      {later && (
        <div className="grid gap-3 sm:grid-cols-2">
          <TextInput label={`Now (${UNIT[row.metric]}), from your own records`} type="number" min={0} max={100000} value={now} onChange={setNow} />
          <TextInput label="Now measured on" type="date" value={nowOn} onChange={setNowOn} />
        </div>
      )}
      {error && <ErrorNote message={error} />}
      <div className="flex gap-2">
        <Button variant="primary" busy={busy} disabled={!ready} onClick={async () => {
          setBusy(true);
          setError("");
          try {
            await api(`/governance/value/baselines/${row.metric}`, { method: "PUT", body: {
              before: Number(before), basis: basis.trim(), measured_on: on, ...(later && now ? { now_value: Number(now), now_measured_on: nowOn } : {}) } });
            toast("Baseline saved");
            onDone();
          } catch (e) {
            setError(e instanceof ApiError ? e.message : "Could not save the baseline.");
          } finally {
            setBusy(false);
          }
        }}>Save baseline</Button>
        <Button variant="outline" onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}

/** One measure: what the owner measured before, what it is now, and who measured "now". */
function Compare({ row, reload }: { row: ValueComparison; reload: () => void }) {
  const [editing, setEditing] = useState(false);
  const better = row.change !== null && row.change < 0;  // every measure here is better when lower
  return (
    <li className="space-y-2 border-b border-hairline py-3 last:border-b-0">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-sm font-medium text-ink">{row.label}</p>
        {!editing && <Button variant="outline" icon={Pencil} onClick={() => setEditing(true)}>{row.before === null ? "Record the baseline" : "Edit"}</Button>}
      </div>
      {editing ? <BaselineForm row={row} onDone={() => { setEditing(false); reload(); }} onCancel={() => setEditing(false)} /> : (
        <div className="grid gap-2 text-sm sm:grid-cols-3">
          <p><span className="block text-xs text-muted">Before</span>
            {row.before === null ? <span className="text-muted">Not recorded</span> : <span className="text-ink">{n(row.before)} {UNIT[row.metric]}</span>}
            {row.basis && <span className="block text-xs text-muted">{row.basis}, {fmtDate(row.measured_on!)}</span>}
          </p>
          <p><span className="block text-xs text-muted">Now</span>
            {row.now === null ? <span className="text-muted">{row.now_note ?? "No measurement yet"}</span>
              : <span className="text-ink">{n(row.now)} {UNIT[row.metric]}</span>}
            {row.now !== null && <span className="block text-xs text-muted">
              {row.now_source === "ruleledger" ? "Measured by Ruleledger in this period" : `Your own measurement, ${fmtDate(row.now_measured_on!)}`}</span>}
          </p>
          <p><span className="block text-xs text-muted">Difference</span>
            {row.change === null ? <span className="text-muted">Needs both numbers</span> : (
              <span className={better ? "flex items-center gap-1 text-accent" : "flex items-center gap-1 text-correction"}>
                {better ? <ArrowDownRight className="h-3.5 w-3.5" aria-hidden /> : <ArrowUpRight className="h-3.5 w-3.5" aria-hidden />}
                {row.change > 0 ? "+" : ""}{n(row.change)} {UNIT[row.metric]}
              </span>
            )}
            {row.estimate && <span className="block text-xs text-muted">About {n(row.estimate.hours_saved)} hours of looking saved (estimate: {row.estimate.formula}).</span>}
          </p>
        </div>
      )}
    </li>
  );
}

/** Owner: what Ruleledger did for the team, and whether it beat the way they worked before. */
export function ValueView() {
  const [days, setDays] = useState("90");
  const [report, setReport] = useState<ValueReport | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<ValueReport>(`/governance/value?days=${days}`).then((r) => { setError(""); setReport(r); },
      (e) => setError(e instanceof ApiError ? e.message : "Could not load the value report."));
  }, [days]);
  useEffect(load, [load]);
  const o = report?.outcomes;
  return (
    <div className="space-y-6">
      <div className="max-w-[220px]"><Select label="Period" value={days} onChange={setDays}
        options={[{ value: "30", label: "Last 30 days" }, { value: "90", label: "Last 90 days" }, { value: "366", label: "Last year" }]} /></div>
      {error && <ErrorNote message={error} onRetry={load} />}
      {!report && !error && <SkeletonRows rows={4} height="h-16" />}
      {report && o && <>
        <section className="space-y-3">
          <SectionLabel icon={Gauge}>From messages to live rules</SectionLabel>
          <Funnel f={report.funnel} />
        </section>
        <section className="space-y-3">
          <SectionLabel icon={Gauge}>What people got</SectionLabel>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label="Questions answered from the rules" value={n(o.answered_from_rules)} hint="without asking anyone" />
            <Stat label="Questions that needed an expert" value={n(o.sent_to_experts)} hint={o.not_covered ? `${n(o.not_covered)} weren't covered by the rules` : undefined} />
            <Stat label="Answers rated helpful" value={o.helpful_share === null ? "No ratings yet" : `${Math.round(o.helpful_share * 100)}%`}
              hint={o.rated_helpful + o.rated_not_right ? `of ${n(o.rated_helpful + o.rated_not_right)} rated` : undefined} />
            <Stat label="Decision to live rule (median)" value={duration(o.decision_to_live_hours_median)}
              hint={o.live_within_one_day !== null ? `${Math.round(o.live_within_one_day * 100)}% live within a day` : undefined} />
          </div>
        </section>
        <section className="space-y-3">
          <SectionLabel icon={Scale}>Before the pilot and now</SectionLabel>
          <Card className="px-4 py-1">
            <ul aria-label="Before the pilot and now">{report.comparison.map((row) => <Compare key={row.metric} row={row} reload={load} />)}</ul>
          </Card>
          <p className="text-xs text-muted">
            Record each &ldquo;before&rdquo; number before the pilot starts, with how you measured it. Ruleledger measures &ldquo;now&rdquo; itself where it can;
            rework it can&apos;t see, so you record that too. Lower is better for all four.
          </p>
        </section>
      </>}
    </div>
  );
}
