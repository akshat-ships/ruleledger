"use client";

import { useId } from "react";

import { cx } from "@/lib/format";

const BOX = "w-full rounded-md border border-hairline bg-surface px-3 text-sm text-ink outline-none placeholder:text-muted focus:border-accent focus:ring-2 focus:ring-accent/20";

export function TextArea({ label, value, onChange, rows = 3, maxLength = 2000, required, hint, placeholder }: {
  label: string; value: string; onChange: (v: string) => void; rows?: number; maxLength?: number; required?: boolean; hint?: string; placeholder?: string;
}) {
  const id = useId();
  return (
    <label htmlFor={id} className="block text-sm">
      <span className="mb-1 block font-medium text-ink">{label}{required && <span className="font-normal text-muted"> (required)</span>}</span>
      <textarea id={id} value={value} onChange={(e) => onChange(e.target.value)} rows={rows} maxLength={maxLength} placeholder={placeholder}
        className={cx(BOX, "resize-y py-2")} />
      {hint && <span className="mt-1 block text-xs text-muted">{hint}</span>}
    </label>
  );
}

export function TextInput({ label, value, onChange, type = "text", required, maxLength = 200, min, max }: {
  label: string; value: string; onChange: (v: string) => void; type?: "text" | "date" | "number" | "email"; required?: boolean; maxLength?: number;
  min?: number; max?: number;
}) {
  const id = useId();
  return (
    <label htmlFor={id} className="block text-sm">
      <span className="mb-1 block font-medium text-ink">{label}{required && <span className="font-normal text-muted"> (required)</span>}</span>
      <input id={id} type={type} value={value} onChange={(e) => onChange(e.target.value)} maxLength={type === "number" ? undefined : maxLength}
        min={min} max={max} className={cx(BOX, "h-9")} />
    </label>
  );
}

export function Select({ label, value, onChange, options, placeholder }: {
  label: string; value: string; onChange: (v: string) => void; options: { value: string; label: string }[]; placeholder?: string;
}) {
  const id = useId();
  return (
    <label htmlFor={id} className="block text-sm">
      <span className="mb-1 block font-medium text-ink">{label}</span>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)} className={cx(BOX, "h-9")}>
        {placeholder !== undefined && <option value="">{placeholder}</option>}
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </label>
  );
}

export function Tabs<T extends string>({ value, onChange, tabs }: { value: T; onChange: (v: T) => void; tabs: { value: T; label: string; count?: number }[] }) {
  return (
    <div role="tablist" className="no-scrollbar mb-6 flex gap-4 overflow-x-auto border-b border-hairline">
      {tabs.map((t) => (
        <button key={t.value} type="button" role="tab" aria-selected={value === t.value} onClick={() => onChange(t.value)}
          className={cx("-mb-px inline-flex shrink-0 items-center gap-1.5 border-b-2 pb-2.5 pt-1 text-[14px] font-medium",
            value === t.value ? "border-accent text-ink" : "border-transparent text-muted hover:text-ink")}>
          {t.label}
          {t.count !== undefined && t.count > 0 && <span className="rounded bg-fill px-1.5 font-mono text-[12px] text-muted">{t.count}</span>}
        </button>
      ))}
    </div>
  );
}
