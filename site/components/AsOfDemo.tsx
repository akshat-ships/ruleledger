"use client";

import { useState } from "react";

import { cx } from "@/lib/cx";

/**
 * The homepage's one moving part: the same question answered for two dates. The rule's track is the logo's switch:
 * the old rule runs on faded until it stops; the rule in force carries the signal dot. An illustration with a made-up
 * client, labelled as such.
 */
const ANSWERS = {
  today: {
    label: "Today",
    value: "3%",
    since: "In force since 1 December 2026",
    source: "Client memo from Northwind, 28 November, paragraph 2",
    approved: "Approved by Asha Mehta, accounts payable process owner",
    before: "Before 1 December it was 5%.",
  },
  earlier: {
    label: "On 15 November",
    value: "5%",
    since: "In force 1 April to 30 November 2026",
    source: "Accounts payable SOP, version 7, section 4.2",
    approved: "Approved by Asha Mehta, accounts payable process owner",
    before: "Replaced by 3% from 1 December.",
  },
} as const;

export function AsOfDemo() {
  const [when, setWhen] = useState<keyof typeof ANSWERS>("today");
  const a = ANSWERS[when];
  const today = when === "today";
  return (
    <figure className="rounded-xl border border-hairline bg-surface p-5 shadow-[0_1px_2px_rgb(var(--c-ink)/0.06),0_8px_24px_rgb(var(--c-ink)/0.06)] md:p-6"
      aria-label="Example: the same question answered for two dates">
      <p className="text-[15px] font-medium text-ink">What is the price tolerance for Northwind invoices?</p>
      <fieldset className="mt-3">
        <legend className="sr-only">Answer as of</legend>
        <div className="inline-flex rounded-lg bg-fill p-1">
          {(Object.keys(ANSWERS) as (keyof typeof ANSWERS)[]).map((k) => (
            <label key={k} className={cx("cursor-pointer rounded-md px-3 py-1.5 text-sm font-medium",
              when === k ? "bg-surface text-ink shadow-sm" : "text-muted hover:text-ink",
              "has-[:focus-visible]:outline has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-accent")}>
              <input type="radio" name="as-of" value={k} checked={when === k} onChange={() => setWhen(k)} className="sr-only" />
              {ANSWERS[k].label}
            </label>
          ))}
        </div>
      </fieldset>

      <div aria-live="polite" className="mt-5">
        <p className="flex items-baseline gap-3">
          <span className="text-[56px] font-bold leading-none tracking-[-0.03em] text-ink">{a.value}</span>
          <span className="text-[15px] text-muted">of the invoice line value</span>
        </p>
        <p className="mt-2 text-sm font-medium text-ink">{a.since}</p>
      </div>

      {/* The switch, drawn as this rule's history: 5% runs until it stops, 3% takes over. The dot marks the answer. */}
      <svg viewBox="0 0 320 80" className="mt-4 w-full text-accent" aria-hidden focusable="false">
        <path d="M8 22H220" fill="none" stroke="currentColor" strokeOpacity="0.25" strokeWidth="6" strokeLinecap="round" />
        <path d="M8 22H120C170 22 164 58 214 58H300" fill="none" stroke="currentColor" strokeWidth="6" strokeLinecap="round" />
        <text x="8" y="12" className="fill-muted text-[13px]">5% from 1 Apr</text>
        <text x="200" y="76" className="fill-muted text-[13px]">3% from 1 Dec</text>
        <circle r="8" className="fill-signal transition-transform duration-500 ease-out"
          style={{ transform: today ? "translate(300px, 58px)" : "translate(86px, 22px)" }} />
      </svg>

      <figcaption className="mt-4 space-y-1 border-t border-hairline pt-4 text-sm">
        <p className="text-ink"><span className="text-muted">Source: </span>{a.source}</p>
        <p className="text-muted">{a.approved}. {a.before}</p>
        <p className="pt-1 text-xs text-muted">An illustration with a made-up client.</p>
      </figcaption>
    </figure>
  );
}
