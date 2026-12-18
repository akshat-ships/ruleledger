import Link from "next/link";
import { redirect } from "next/navigation";

import { operator } from "@/lib/console";
import { cx } from "@/lib/cx";
import { listRequests } from "@/lib/store";

const STATUS = { new: "New", approved: "Approved", declined: "Declined" } as const;
const when = (t: string) => new Date(t).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" });

export default async function Page() {
  if (!(await operator())) redirect("/console");
  const rows = await listRequests();
  const waiting = rows.filter((r) => r.status === "new").length;
  return (
    <main>
      <h1 className="text-[28px] font-bold tracking-[-0.02em] text-ink">Access requests</h1>
      <p className="mt-1 text-[15px] text-muted">
        {waiting ? `${waiting} waiting for a decision.` : "Nothing waiting."} Declined requests are deleted 180 days after the decision, as the privacy notice says.
      </p>
      {rows.length === 0 ? (
        <p className="mt-8 rounded-lg border border-hairline bg-surface p-6 text-[15px] text-muted">No requests yet. They appear here as soon as someone sends the form.</p>
      ) : (
        <ul aria-label="Access requests" className="mt-6 divide-y divide-hairline overflow-hidden rounded-lg border border-hairline bg-surface">
          {rows.map((r) => (
            <li key={r.id}>
              <Link href={`/console/requests/${r.id}`} className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3 hover:bg-fill">
                <span className="min-w-[14rem] flex-1">
                  <span className="block font-medium text-ink">{r.company}</span>
                  <span className="block text-sm text-muted">{r.name}, {r.role_title} · {r.team}</span>
                </span>
                <span className="text-sm text-muted">{r.company_size} people · {r.suite}</span>
                <span className={cx("rounded-full px-2.5 py-0.5 text-[13px] font-medium",
                  r.status === "new" ? "bg-signal-tint text-signal-ink" : r.status === "approved" ? "bg-ok-tint text-ok" : "bg-fill text-muted")}>
                  {STATUS[r.status]}
                </span>
                <span className="w-28 text-right text-sm text-muted">{when(r.created_at)}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}
