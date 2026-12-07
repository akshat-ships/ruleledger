/** The Ruleledger mark: a ruled ledger page with its margin line. Colours come from the theme. */
export function LogoMark({ className = "h-7 w-7" }: { className?: string }) {
  return (
    <svg viewBox="0 0 28 28" className={className} aria-hidden focusable="false">
      <rect x="1" y="1" width="26" height="26" rx="5" className="fill-accent" />
      <path d="M9 4v20" className="stroke-accent-on" strokeWidth="1.6" opacity="0.55" />
      <path d="M12 9.5h10M12 14h10M12 18.5h6" className="stroke-accent-on" strokeWidth="1.8" strokeLinecap="round" />
    </svg>
  );
}

export function Wordmark() {
  return (
    <span className="flex items-center gap-2.5">
      <LogoMark />
      <span className="font-serif text-[19px] font-semibold tracking-[-0.01em] text-ink">Ruleledger</span>
    </span>
  );
}
