import { cx } from "@/lib/format";

/**
 * The Ruleledger mark, "the switch": a rule's track changes course. The faded track is the rule that was replaced and
 * stops; the point is the rule in force today. Colours come from the theme (currentColor + signal).
 */
export function LogoMark({ className = "h-7 w-7", compact = false }: { className?: string; compact?: boolean }) {
  return (
    <svg viewBox="0 0 100 100" className={className} aria-hidden focusable="false">
      {!compact && <path d="M10 32H68" fill="none" stroke="currentColor" strokeOpacity="0.28" strokeWidth="11" strokeLinecap="round" />}
      <path d="M10 32H32C52 32 50 68 70 68H84" fill="none" stroke="currentColor" strokeWidth={compact ? 15 : 11} strokeLinecap="round" />
      <circle cx="85" cy="68" r={compact ? 12 : 9} className="fill-signal" />
    </svg>
  );
}

/** Mark and name. `onBrand` for the navy app bar. */
export function Wordmark({ onBrand = false, className }: { onBrand?: boolean; className?: string }) {
  return (
    <span className={cx("flex items-center gap-2", onBrand ? "text-brand-on" : "text-accent", className)}>
      <LogoMark className="h-7 w-7" />
      <span className={cx("text-[17px] font-bold tracking-[-0.02em]", onBrand ? "text-brand-on" : "text-ink")}>Ruleledger</span>
    </span>
  );
}
