"use client";

import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";

import { cx } from "@/lib/cx";
import { SIZES, SUITES, TEAMS } from "@/lib/validate";

const BOX = "block w-full rounded-md border border-hairline bg-surface px-3 text-[15px] text-ink placeholder:text-muted focus-visible:border-accent";

function Field({ name, label, error, hint, children }: { name: string; label: string; error?: string; hint?: string;
  children: (props: { id: string; "aria-invalid"?: true; "aria-describedby"?: string }) => React.ReactNode }) {
  const id = useId();
  const note = `${id}-note`;
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-[15px] font-medium text-ink">{label}</label>
      {children({ id, ...(error ? { "aria-invalid": true } : {}), ...(error || hint ? { "aria-describedby": note } : {}) })}
      {(error || hint) && <p id={note} className={cx("mt-1.5 text-sm", error ? "text-correction" : "text-muted")} data-field={name}>{error ?? hint}</p>}
    </div>
  );
}

type State = { status: "idle" | "sending" | "sent" | "failed"; errors: Record<string, string>; message?: string };

export function RequestForm() {
  const [state, setState] = useState<State>({ status: "idle", errors: {} });
  const e = state.errors;
  // Focus the first answer to fix once React has drawn the messages (a timer can run before that commit).
  const focusFirstError = useRef(false);
  useEffect(() => {
    if (!focusFirstError.current) return;
    focusFirstError.current = false;
    document.querySelector<HTMLElement>("[aria-invalid=true]")?.focus();
  }, [state.errors]);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const body = Object.fromEntries([...form.entries()].map(([k, v]) => [k, typeof v === "string" ? v : ""]));
    setState({ status: "sending", errors: {} });
    try {
      const res = await fetch("/api/requests", { method: "POST", headers: { "content-type": "application/json" },
        body: JSON.stringify({ ...body, privacy: form.get("privacy") === "on" }) });
      const data = await res.json().catch(() => ({}));
      if (res.ok) return setState({ status: "sent", errors: {} });
      if (res.status === 422 && data.errors) {
        focusFirstError.current = true;
        setState({ status: "idle", errors: data.errors });
        return;
      }
      setState({ status: "failed", errors: {}, message: data.error ?? "That didn't go through. Please try again." });
    } catch {
      setState({ status: "failed", errors: {}, message: "We couldn't reach the server. Check your connection and try again." });
    }
  }

  if (state.status === "sent") {
    return (
      <div role="status" className="self-start rounded-xl border border-hairline bg-surface p-6 md:p-8">
        <h2 className="text-[22px] font-bold text-ink">Thanks, we have your request</h2>
        <p className="mt-3 text-[15px] leading-[1.6] text-muted">
          We&apos;ll reply to the email address you gave. If you don&apos;t hear from us within a week, your request may not have reached us; please send it again.
        </p>
        <Link href="/" className="mt-5 inline-block text-[15px] font-medium text-accent underline-offset-4 hover:underline">Back to the homepage</Link>
      </div>
    );
  }

  const count = Object.keys(e).length;
  return (
    <form onSubmit={submit} noValidate className="space-y-5 rounded-xl border border-hairline bg-surface p-6 md:p-8" aria-label="Request access">
      {count > 0 && (
        <p role="alert" className="rounded-md bg-correction-tint px-3 py-2 text-sm text-ink">
          {count === 1 ? "One answer needs fixing." : `${count} answers need fixing.`} They&apos;re marked below.
        </p>
      )}
      <div className="grid gap-5 sm:grid-cols-2">
        <Field name="name" label="Your name" error={e.name}>{(p) => <input {...p} name="name" autoComplete="name" maxLength={120} className={cx(BOX, "h-11")} />}</Field>
        <Field name="work_email" label="Work email" error={e.work_email}>
          {(p) => <input {...p} name="work_email" type="email" autoComplete="email" maxLength={254} className={cx(BOX, "h-11")} />}
        </Field>
        <Field name="company" label="Company" error={e.company}>{(p) => <input {...p} name="company" autoComplete="organization" maxLength={160} className={cx(BOX, "h-11")} />}</Field>
        <Field name="role_title" label="Your role" error={e.role_title}>
          {(p) => <input {...p} name="role_title" autoComplete="organization-title" maxLength={120} className={cx(BOX, "h-11")} />}
        </Field>
        <Field name="company_size" label="Company size" error={e.company_size}>
          {(p) => (
            <select {...p} name="company_size" defaultValue="" className={cx(BOX, "h-11")}>
              <option value="" disabled>Choose</option>
              {SIZES.map((s) => <option key={s} value={s}>{s} people</option>)}
            </select>
          )}
        </Field>
        <Field name="team" label="Team that would use it first" error={e.team}>
          {(p) => (
            <select {...p} name="team" defaultValue="" className={cx(BOX, "h-11")}>
              <option value="" disabled>Choose</option>
              {TEAMS.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          )}
        </Field>
      </div>
      <Field name="suite" label="Email and documents are in" error={e.suite}>
        {(p) => (
          <select {...p} name="suite" defaultValue="" className={cx(BOX, "h-11")}>
            <option value="" disabled>Choose</option>
            {SUITES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        )}
      </Field>
      <Field name="message" label="Where do your rules live, and how do they change? (optional)" error={e.message}>
        {(p) => <textarea {...p} name="message" rows={4} maxLength={2000} className={cx(BOX, "py-2.5 leading-6")} />}
      </Field>
      {/* Not for people: bots fill every field they find. Hidden from screen readers and the tab order. */}
      <div aria-hidden className="absolute -left-[9999px] h-px w-px overflow-hidden">
        <label>Website <input name="website" tabIndex={-1} autoComplete="off" /></label>
      </div>
      <div>
        <label className="flex items-start gap-3 text-[15px] text-ink">
          <input type="checkbox" name="privacy" className="mt-1 h-4 w-4 accent-accent" aria-invalid={e.privacy ? true : undefined}
            aria-describedby={e.privacy ? "privacy-error" : undefined} />
          <span>I&apos;ve read <Link href="/privacy" className="font-medium text-accent underline underline-offset-4" target="_blank">how Rule Ledger uses these details</Link>.</span>
        </label>
        {e.privacy && <p id="privacy-error" className="mt-1.5 text-sm text-correction">{e.privacy}</p>}
      </div>
      {state.status === "failed" && <p role="alert" className="rounded-md bg-correction-tint px-3 py-2 text-sm text-ink">{state.message}</p>}
      <button type="submit" disabled={state.status === "sending"}
        className="w-full rounded-md bg-accent px-5 py-3 text-[16px] font-semibold text-accent-on hover:bg-accent-hover disabled:opacity-60 sm:w-auto">
        {state.status === "sending" ? "Sending…" : "Send request"}
      </button>
    </form>
  );
}
