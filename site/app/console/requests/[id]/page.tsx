import Link from "next/link";
import { notFound, redirect } from "next/navigation";

import { Decision, Replies, StepRow, TenantForm } from "@/components/console/Actions";
import { operator } from "@/lib/console";
import { audit, getOnboarding, getRequest } from "@/lib/store";
import { STEPS, checkTenant } from "@/lib/validate";

const when = (t: string) => new Date(t).toLocaleString("en-IN", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  timeZone: "Asia/Kolkata" });
const ACTIONS: Record<string, string> = { approved: "Approved", declined: "Declined", tenant_saved: "Tenant details saved", step_done: "Step done",
  step_undone: "Step reopened" };

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  if (!(await operator())) redirect("/console");
  const { id } = await params;
  const r = await getRequest(id);
  if (!r) notFound();
  const onboarding = r.status === "approved" ? await getOnboarding(id) : null;
  const tenant = onboarding ? checkTenant(onboarding.tenant).tenant : null;
  const trail = await audit(id);
  const done = onboarding ? STEPS.filter((s) => onboarding.steps[s.key]).length : 0;
  return (
    <main className="space-y-8">
      <div>
        <Link href="/console/requests" className="text-sm font-medium text-accent underline-offset-4 hover:underline">All requests</Link>
        <h1 className="mt-2 text-[28px] font-bold tracking-[-0.02em] text-ink">{r.company}</h1>
        <p className="mt-1 text-[15px] text-muted">Asked {when(r.created_at)}</p>
      </div>

      <section aria-labelledby="who" className="rounded-lg border border-hairline bg-surface p-5">
        <h2 id="who" className="sr-only">Request</h2>
        <dl className="grid gap-x-8 gap-y-4 sm:grid-cols-2 lg:grid-cols-3">
          {[["Name", r.name], ["Role", r.role_title], ["Work email", r.work_email], ["Company size", `${r.company_size} people`], ["First team", r.team],
            ["Email and documents", r.suite]].map(([k, v]) => (
            <div key={k}>
              <dt className="text-sm text-muted">{k}</dt>
              <dd className="mt-0.5 break-words text-[15px] font-medium text-ink">{v}</dd>
            </div>
          ))}
        </dl>
        {r.personal_email && <p className="mt-4 rounded-md bg-signal-tint px-3 py-2 text-sm text-ink">Sent from a personal mailbox, not a company domain.</p>}
        {r.suite === "Neither" && <p className="mt-2 rounded-md bg-signal-tint px-3 py-2 text-sm text-ink">Ruleledger signs people in with Microsoft Entra; without Microsoft 365 they can&apos;t sign in yet.</p>}
        <div className="mt-4 border-t border-hairline pt-4">
          <p className="text-sm text-muted">Their message</p>
          <p className="mt-1 whitespace-pre-wrap text-[15px] text-ink">{r.message || "None."}</p>
        </div>
        <p className="mt-4 text-xs text-muted">Agreed to the privacy notice of {r.privacy_version}.</p>
      </section>

      {r.status === "new" ? (
        <Decision id={r.id} />
      ) : (
        <section aria-labelledby="decided" className="rounded-lg border border-hairline bg-surface p-5">
          <h2 id="decided" className="text-[17px] font-semibold text-ink">{r.status === "approved" ? "Approved" : "Declined"}</h2>
          <p className="mt-1 text-sm text-muted">By {r.decided_by}, {when(r.decided_at!)}{r.decision_note ? `: ${r.decision_note}` : "."}</p>
          <Replies name={r.name} email={r.work_email} company={r.company} approved={r.status === "approved"} />
        </section>
      )}

      {onboarding && (
        <section aria-labelledby="onboarding" className="space-y-4">
          <div>
            <h2 id="onboarding" className="text-[22px] font-bold tracking-[-0.01em] text-ink">Onboarding</h2>
            <p className="mt-1 text-[15px] text-muted">{done} of {STEPS.length} steps done. Work through them in order; each records who and when.</p>
          </div>
          <ol aria-label="Onboarding steps" className="divide-y divide-hairline overflow-hidden rounded-lg border border-hairline bg-surface">
            {STEPS.map((s, i) => (
              <StepRow key={s.key} id={r.id} number={i + 1} step={s.key} label={s.label} hint={s.hint} done={onboarding.steps[s.key] ?? null}
                blocked={"needsTenant" in s && !tenant} />
            ))}
          </ol>
          <TenantForm id={r.id} saved={onboarding.tenant} defaults={{ organization_name: r.company, extraction_model_id: "claude-sonnet-5-5" }} block={tenant ? JSON.stringify(tenant, null, 2) : null} />
        </section>
      )}

      <section aria-labelledby="history">
        <h2 id="history" className="text-[17px] font-semibold text-ink">History</h2>
        {trail.length === 0 ? <p className="mt-2 text-sm text-muted">Nothing done yet.</p> : (
          <ul className="mt-2 space-y-1 text-sm text-muted">
            {trail.map((t, i) => (
              <li key={i}>{when(t.at)}: {ACTIONS[t.action] ?? t.action} by {t.operator}
                {typeof t.details.step === "string" ? ` (${STEPS.find((s) => s.key === t.details.step)?.label ?? t.details.step})` : ""}</li>
            ))}
          </ul>
        )}
      </section>
    </main>
  );
}
