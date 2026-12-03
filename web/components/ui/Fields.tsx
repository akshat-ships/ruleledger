"use client";

import { useId } from "react";

import { cx } from "@/lib/format";

const BOX = "w-full rounded-xl border border-hairline bg-surface px-3 text-sm text-ink outline-none focus:border-muted";

export function TextArea({ label, value, onChange, rows = 3, maxLength = 2000, required, hint, placeholder }: {
  label: string; value: string; onChange: (v: string) => void; rows?: number; maxLength?: number; required?: boolean; hint?: string; placeholder?: string;
}) {
  const id = useId();
  return (
    <label htmlFor={id} className="block text-sm">
      <span className="mb-1 block text-muted">{label}{required && <span className="text-rose"> *</span>}</span>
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
      <span className="mb-1 block text-muted">{label}{required && <span className="text-rose"> *</span>}</span>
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
      <span className="mb-1 block text-muted">{label}</span>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)} className={cx(BOX, "h-9")}>
        {placeholder !== undefined && <option value="">{placeholder}</option>}
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </label>
  );
}

export function Tabs<T extends string>({ value, onChange, tabs }: { value: T; onChange: (v: T) => void; tabs: { value: T; label: string; count?: number }[] }) {
  return (
    <div role="tablist" className="no-scrollbar -mx-1 mb-6 flex gap-1 overflow-x-auto px-1">
      {tabs.map((t) => (
        <button key={t.value} type="button" role="tab" aria-selected={value === t.value} onClick={() => onChange(t.value)}
          className={cx("inline-flex shrink-0 items-center gap-1.5 rounded-full px-3.5 py-1.5 text-[13px] font-medium",
            value === t.value ? "bg-ink text-surface" : "text-muted hover:bg-fill")}>
          {t.label}
          {t.count !== undefined && t.count > 0 && <span className={cx("font-mono text-[11px]", value === t.value ? "text-surface" : "text-rose")}>{t.count}</span>}
        </button>
      ))}
    </div>
  );
}
