import { cx } from "@/lib/cx";

/**
 * The Ruleledger mark, "the switch" (the same drawing as web/components/shell/Logo.tsx): a rule's track changes course.
 * The faded track is the rule that was replaced and stops; the point is the rule in force today.
 */
export function LogoMark({ className = "h-7 w-7" }: { className?: string }) {
  return (
    <svg viewBox="0 0 100 100" className={className} aria-hidden focusable="false">
      <path d="M10 32H68" fill="none" stroke="currentColor" strokeOpacity="0.28" strokeWidth="11" strokeLinecap="round" />
      <path d="M10 32H32C52 32 50 68 70 68H84" fill="none" stroke="currentColor" strokeWidth={11} strokeLinecap="round" />
      <circle cx="85" cy="68" r={9} className="fill-signal" />
    </svg>
  );
}

export function Wordmark({ className, onBrand = false }: { className?: string; onBrand?: boolean }) {
  return (
    <span className={cx("flex items-center gap-2", onBrand ? "text-brand-on" : "text-accent", className)}>
      <LogoMark />
      <span className={cx("text-[18px] font-bold tracking-[-0.02em]", onBrand ? "text-brand-on" : "text-ink")}>Ruleledger</span>
    </span>
  );
}
