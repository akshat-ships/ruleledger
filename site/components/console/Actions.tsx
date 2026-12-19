"use client";

import { useRouter } from "next/navigation";
import { useId, useState } from "react";

import { cx } from "@/lib/cx";
import { TENANT_KEYS, type StepKey, type Tenant } from "@/lib/validate";

const BOX = "block w-full rounded-md border border-hairline bg-surface px-3 text-[15px] text-ink focus-visible:border-accent";
const PRIMARY = "rounded-md bg-accent px-4 py-2 text-[15px] font-semibold text-accent-on hover:bg-accent-hover disabled:opacity-60";
const OUTLINE = "rounded-md border border-hairline bg-surface px-4 py-2 text-[15px] font-medium text-ink hover:bg-fill disabled:opacity-60";

async function send(path: string, method: string, body: unknown): Promise<{ ok: boolean; data: Record<string, unknown> }> {
  try {
    const res = await fetch(path, { method, headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
    return { ok: res.ok, data: await res.json().catch(() => ({})) };
  } catch {
    return { ok: false, data: { error: "Couldn't reach the server." } };
  }
}

function Note({ text, tone = "error" }: { text: string; tone?: "error" | "ok" }) {
  return <p role={tone === "error" ? "alert" : "status"} className={cx("rounded-md px-3 py-2 text-sm text-ink", tone === "error" ? "bg-correction-tint" : "bg-ok-tint")}>{text}</p>;
}

export function SignIn() {
  const router = useRouter();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const email = useId(), password = useId();
  return (
    <form className="mt-6 space-y-4" onSubmit={async (e) => {
      e.preventDefault();
      const f = new FormData(e.currentTarget);
      setBusy(true);
      const r = await send("/console/api/sign-in", "POST", { email: f.get("email"), password: f.get("password") });
      setBusy(false);
      if (r.ok) { router.replace("/console/requests"); router.refresh(); }  // refresh: the header shows who is signed in
      else setError(String(r.data.error ?? "That didn't work."));
    }}>
      <div>
        <label htmlFor={email} className="mb-1.5 block text-[15px] font-medium text-ink">Email</label>
        <input id={email} name="email" type="email" autoComplete="username" required className={cx(BOX, "h-11")} />
      </div>
      <div>
        <label htmlFor={password} className="mb-1.5 block text-[15px] font-medium text-ink">Password</label>
        <input id={password} name="password" type="password" autoComplete="current-password" required className={cx(BOX, "h-11")} />
      </div>
      {error && <Note text={error} />}
      <button type="submit" disabled={busy} className={cx(PRIMARY, "w-full py-2.5")}>{busy ? "Signing in…" : "Sign in"}</button>
    </form>
  );
}

export function SignOut() {
  const router = useRouter();
  return (
    <button type="button" className="rounded-md px-2 py-1 text-sm font-medium text-brand-on hover:bg-brand-raised focus-visible:outline-brand-on"
      onClick={async () => { await send("/console/api/sign-out", "POST", {}); router.replace("/console"); router.refresh(); }}>
      Sign out
    </button>
  );
}

export function Decision({ id }: { id: string }) {
  const router = useRouter();
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const noteId = useId();
  const decide = async (approve: boolean) => {
    setBusy(true);
    setError("");
    const r = await send(`/console/api/requests/${id}/decision`, "POST", { approve, note });
    setBusy(false);
    if (r.ok) router.refresh();
    else setError(String(r.data.error ?? "That didn't go through."));
  };
  return (
    <section aria-labelledby="decide" className="space-y-3 rounded-lg border border-hairline bg-surface p-5">
      <h2 id="decide" className="text-[17px] font-semibold text-ink">Decide</h2>
      <p className="text-sm text-muted">Approving starts onboarding. Declining needs a reason for the record; they don&apos;t see it. Either way you write to them yourself.</p>
      <div>
        <label htmlFor={noteId} className="mb-1.5 block text-[15px] font-medium text-ink">Note for the record</label>
        <textarea id={noteId} value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={2000} className={cx(BOX, "py-2")} />
      </div>
      {error && <Note text={error} />}
      <div className="flex flex-wrap gap-3">
        <button type="button" disabled={busy} className={PRIMARY} onClick={() => decide(true)}>Approve and start onboarding</button>
        <button type="button" disabled={busy} className={OUTLINE} onClick={() => decide(false)}>Decline</button>
      </div>
    </section>
  );
}

/** A reply to send from your own mailbox. Nothing is emailed by the site. */
export function Replies({ name, email, company, approved }: { name: string; email: string; company: string; approved: boolean }) {
  const first = name.split(/\s+/)[0];
  const subject = approved ? `Ruleledger for ${company}` : "Your request for Ruleledger";
  const body = approved
    ? `Hi ${first},\n\nThanks for asking about Ruleledger. We'd like to set up a 30-minute call to understand where your rules live and who owns them. Which times next week suit you?\n\nRule Ledger`
    : `Hi ${first},\n\nThanks for asking about Ruleledger. We're working with a small number of teams at the moment and aren't able to take ${company} on right now. We'll keep your details for six months in case that changes, and delete them after that.\n\nRule Ledger`;
  const [copied, setCopied] = useState(false);
  return (
    <details className="mt-4">
      <summary className="cursor-pointer text-sm font-medium text-accent">Reply to {first}</summary>
      <pre className="mt-2 whitespace-pre-wrap rounded-md bg-fill p-3 font-sans text-sm text-ink">{body}</pre>
      <div className="mt-2 flex flex-wrap gap-3">
        <a className={OUTLINE} href={`mailto:${encodeURIComponent(email)}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`}>Open in your email</a>
        <button type="button" className={OUTLINE} onClick={async () => { await navigator.clipboard.writeText(body); setCopied(true); }}>{copied ? "Copied" : "Copy text"}</button>
      </div>
    </details>
  );
}

export function StepRow({ id, number, step, label, hint, done, blocked }: {
  id: string; number: number; step: StepKey; label: string; hint: string; done: { by: string; at: string; note: string | null } | null; blocked: boolean;
}) {
  const router = useRouter();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const toggle = async () => {
    setBusy(true);
    setError("");
    const r = await send(`/console/api/requests/${id}/steps`, "POST", { step, done: !done });
    setBusy(false);
    if (r.ok) router.refresh();
    else setError(String(r.data.error ?? "That didn't go through."));
  };
  return (
    <li className="flex flex-wrap items-start gap-x-4 gap-y-2 px-4 py-3">
      <span aria-hidden className={cx("mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full text-[12px] font-bold",
        done ? "bg-ok text-surface" : "border-2 border-hairline text-muted")}>{done ? "✓" : number}</span>
      <div className="min-w-[14rem] flex-1">
        <p className="font-medium text-ink">{label}{done && <span className="sr-only"> (done)</span>}</p>
        <p className="text-sm text-muted">{done ? `Done by ${done.by}, ${new Date(done.at).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })}` : hint}</p>
        {error && <div className="mt-2"><Note text={error} /></div>}
      </div>
      <button type="button" disabled={busy || (blocked && !done)} className={OUTLINE} onClick={toggle} aria-label={`${done ? "Reopen" : "Mark done"}: ${label}`}>
        {done ? "Reopen" : blocked ? "Needs tenant details" : "Mark done"}
      </button>
    </li>
  );
}

const TENANT_LABELS: Record<keyof Tenant, { label: string; hint: string }> = {
  organization_name: { label: "Organisation name", hint: "As people there call it." },
  workspace_id: { label: "First workspace ID", hint: "Lowercase, like ap or finance-ops. Can't be changed later." },
  workspace_name: { label: "First workspace name", hint: "Like Accounts payable." },
  entra_tenant_id: { label: "Microsoft Entra tenant ID", hint: "Their admin finds it in Entra admin center, Overview." },
  owner_object_id: { label: "First owner's Entra object ID", hint: "From the owner's user profile in Entra. They become the first admin." },
  monthly_budget_usd: { label: "Monthly model budget (USD)", hint: "Up to 10,000. AI calls stop when it's used up." },
  calls_per_minute: { label: "AI calls per minute", hint: "1 to 1,000." },
  extraction_model_id: { label: "Extraction model", hint: "The deployment's extract model: claude-sonnet-5-5 on Foundry, or a Bedrock inference profile." },
};

export function TenantForm({ id, saved, defaults, block }: {
  id: string; saved: Partial<Record<keyof Tenant, string | number>>; defaults: Partial<Record<keyof Tenant, string>>; block: string | null;
}) {
  const router = useRouter();
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(TENANT_KEYS.map((k) => [k, saved[k] !== undefined ? String(saved[k]) : defaults[k] ?? ""])));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [status, setStatus] = useState<{ text: string; tone: "error" | "ok" } | null>(null);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const base = useId();
  const save = async () => {
    setBusy(true);
    setStatus(null);
    const r = await send(`/console/api/requests/${id}/tenant`, "PUT", values);
    setBusy(false);
    if (r.ok) { setErrors({}); setStatus({ text: "Saved.", tone: "ok" }); router.refresh(); }
    else if (r.data.errors) setErrors(r.data.errors as Record<string, string>);
    else setStatus({ text: String(r.data.error ?? "That didn't go through."), tone: "error" });
  };
  return (
    <div className="space-y-4 rounded-lg border border-hairline bg-surface p-5">
      <div>
        <h3 className="text-[17px] font-semibold text-ink">Tenant details</h3>
        <p className="mt-1 text-sm text-muted">What their deployment is created with. Save as details arrive; the block appears when every field is valid.</p>
      </div>
      <div className="grid gap-4 sm:grid-cols-2">
        {TENANT_KEYS.map((k) => (
          <div key={k}>
            <label htmlFor={`${base}-${k}`} className="mb-1.5 block text-[15px] font-medium text-ink">{TENANT_LABELS[k].label}</label>
            <input id={`${base}-${k}`} value={values[k]} onChange={(e) => setValues({ ...values, [k]: e.target.value })} maxLength={200}
              inputMode={k === "monthly_budget_usd" || k === "calls_per_minute" ? "decimal" : undefined}
              aria-invalid={errors[k] ? true : undefined} aria-describedby={`${base}-${k}-note`} className={cx(BOX, "h-10")} />
            <p id={`${base}-${k}-note`} className={cx("mt-1 text-sm", errors[k] ? "text-correction" : "text-muted")}>{errors[k] ?? TENANT_LABELS[k].hint}</p>
          </div>
        ))}
      </div>
      {status && <Note text={status.text} tone={status.tone} />}
      <button type="button" disabled={busy} className={PRIMARY} onClick={save}>{busy ? "Saving…" : "Save tenant details"}</button>
      {block && (
        <div className="border-t border-hairline pt-4">
          <p className="text-[15px] font-medium text-ink">Tenant block for the deployment secret</p>
          <p className="mt-1 text-sm text-muted">Paste it as the &quot;tenant&quot; value when you create their deployment&apos;s secrets. The migration task creates the organisation, workspace and first owner from it.</p>
          <pre aria-label="Tenant block" tabIndex={0} className="mt-2 overflow-x-auto rounded-md bg-fill p-3 font-mono text-[13px] text-ink">{block}</pre>
          <button type="button" className={cx(OUTLINE, "mt-2")} onClick={async () => { await navigator.clipboard.writeText(block); setCopied(true); }}>
            {copied ? "Copied" : "Copy block"}
          </button>
        </div>
      )}
    </div>
  );
}
