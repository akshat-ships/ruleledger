"use client";

import { AlertTriangle, MessageSquareWarning } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { duration } from "@/components/insights/LeadTimeView";
import { Select } from "@/components/ui/Fields";
import { Card, ErrorNote, SectionLabel, SkeletonRows } from "@/components/ui/Primitives";
import { api } from "@/lib/client";
import { cx, fmtDate } from "@/lib/format";
import type { AnswerTrust, AnswerTrustWeek } from "@/lib/types";

function pct(share: number | null | undefined): string {
  return share === null || share === undefined ? "—" : `${Math.round(share * 100)}%`;
}

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <Card className="p-4">
      <p className="text-xs text-muted">{label}</p>
      <p className="mt-1 font-serif text-2xl font-semibold tabular-nums text-ink">{value}</p>
      {hint && <p className="mt-1 text-xs text-muted">{hint}</p>}
    </Card>
  );
}

/** A week whose "not right" share rose while changes were being published: worth checking what was published. */
function rose(weeks: AnswerTrustWeek[], i: number): boolean {
  const now = weeks[i].not_right_share, before = i > 0 ? weeks[i - 1].not_right_share : null;
  return now !== null && before !== null && now > before && weeks[i].published + weeks[i - 1].published > 0;
}

/** Owner: can people trust the answers? Not-covered share, "not right" feedback by week, how long experts take. */
export function AnswerTrustView() {
  const [days, setDays] = useState("90");
  const [report, setReport] = useState<AnswerTrust | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<AnswerTrust>(`/governance/answer-trust?days=${days}`).then((r) => { setError(""); setReport(r); },
      () => setError("Could not load the answer measures."));
  }, [days]);
  useEffect(load, [load]);

  const period = <div className="w-40"><Select label="Period" value={days} onChange={(v) => { setReport(null); setDays(v); }}
    options={[{ value: "30", label: "Last 30 days" }, { value: "90", label: "Last 90 days" }, { value: "366", label: "Last year" }]} /></div>;
  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!report) return <SkeletonRows rows={3} />;
  const { answers, feedback, experts } = report;
  const weeks = report.weeks.filter((w) => w.answered || w.helpful || w.not_right || w.published);
  return (
    <div className="space-y-6">
      <div className="flex justify-end">{period}</div>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Questions answered" value={String(answers.answered)}
          hint={answers.failed ? `${answers.failed} could not be answered because of an error` : undefined} />
        <Stat label="Not covered by a rule" value={pct(answers.not_covered_share)} hint={`${answers.not_covered} questions sent on or left open`} />
        <Stat label="Marked “not right”" value={pct(feedback.not_right_share)}
          hint={`${feedback.not_right} of ${feedback.helpful + feedback.not_right} rated; ${pct(feedback.rated_share)} of answers were rated`} />
        <Stat label="Expert reply, typical" value={experts.median_hours === null ? "—" : duration(experts.median_hours)}
          hint={experts.waiting ? `${experts.waiting} waiting, oldest ${duration(experts.oldest_waiting_hours)}`
            : experts.p90_hours !== null ? `slowest 1 in 10: ${duration(experts.p90_hours)}` : "no questions sent to experts"} />
      </div>

      <section aria-label="Answers week by week">
        <SectionLabel icon={MessageSquareWarning}>Week by week</SectionLabel>
        {weeks.length === 0 ? <p className="text-sm text-muted">No answers, ratings or published changes in this period.</p> : (
          <Card className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-hairline text-left text-xs text-muted">
                  <th scope="col" className="px-4 py-2 font-medium">Week of</th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">Answered</th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">Marked “not right”</th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">Changes published</th>
                </tr>
              </thead>
              <tbody>
                {weeks.map((w) => {
                  const flag = rose(weeks, weeks.indexOf(w));
                  return (
                    <tr key={w.week_start} className={cx("border-b border-hairline last:border-0", flag && "bg-pending-tint")}>
                      <th scope="row" className="px-4 py-2 text-left font-normal text-ink">{fmtDate(w.week_start)}</th>
                      <td className="px-4 py-2 text-right tabular-nums">{w.answered}</td>
                      <td className="px-4 py-2 text-right tabular-nums">
                        {flag && <AlertTriangle className="mr-1 inline h-3.5 w-3.5 text-pending" aria-label="Rose after changes were published" />}
                        {pct(w.not_right_share)} <span className="text-muted">({w.not_right} of {w.helpful + w.not_right})</span>
                      </td>
                      <td className="px-4 py-2 text-right tabular-nums">{w.published}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </Card>
        )}
        <p className="mt-2 text-xs text-muted">
          A week is highlighted when the share marked &ldquo;not right&rdquo; rose while changes were being published: check what was published.
          Counts only; who rated what is not shown.
        </p>
      </section>
    </div>
  );
}
