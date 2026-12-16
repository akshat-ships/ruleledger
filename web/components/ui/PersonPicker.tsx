"use client";

import { Search, X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

import { api } from "@/lib/client";
import { cx } from "@/lib/format";
import type { PersonOption } from "@/lib/types";

/**
 * Choose one person by typing part of their name, email or job title (M38). Built for directories of thousands:
 * the server returns at most 20 matches, people in your own department first, and a department filter narrows it.
 * Never lists the whole organisation in a dropdown.
 */
export function PersonPicker({ label, value, onChange, exclude = [], role = "approver", placeholder = "Type a name", valueLabel, keepOpen = false }: {
  label: string; value: string; onChange: (principalId: string) => void; exclude?: string[]; role?: "approver" | "any"; placeholder?: string;
  /** How to show a value chosen earlier (a saved chain), when this picker did not choose it. */
  valueLabel?: string;
  /** Stay a search box after choosing (adding several people one by one). */
  keepOpen?: boolean;
}) {
  const id = useId();
  const [text, setText] = useState("");
  const [department, setDepartment] = useState("");
  const [open, setOpen] = useState(false);
  const [found, setFound] = useState<PersonOption[] | null>(null);
  const [departments, setDepartments] = useState<string[]>([]);
  const [chosen, setChosen] = useState<PersonOption | null>(null);
  const [failed, setFailed] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const skip = exclude.join(",");

  useEffect(() => {
    if (!open) return;
    const params = new URLSearchParams({ role });
    if (text.trim()) params.set("q", text.trim());
    if (department) params.set("department", department);
    const timer = window.setTimeout(() => {
      api<{ people: PersonOption[]; departments: string[] }>(`/governance/people?${params}`).then((r) => {
        const out = new Set(skip ? skip.split(",") : []);
        setFound(r.people.filter((p) => !out.has(p.principal_id)));
        setDepartments(r.departments);
        setFailed(false);
      }, () => { setFound([]); setFailed(true); });
    }, 200);
    return () => window.clearTimeout(timer);
  }, [open, text, department, role, skip]);

  useEffect(() => {
    if (!open) return;
    const away = (e: PointerEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [open]);

  const shown = value ? (chosen?.principal_id === value ? chosen : valueLabel ? { principal_id: value, role: "", name: valueLabel, department: null, job_title: null } : null) : null;
  if (shown && !keepOpen) {
    return (
      <div className="block text-sm">
        <span className="mb-1 block font-medium text-ink">{label}</span>
        <div className="flex h-9 items-center gap-2 rounded-md border border-hairline bg-surface px-3">
          <span className="min-w-0 flex-1 truncate text-ink">{shown.name ?? shown.principal_id}
            {shown.department && <span className="text-muted">, {shown.department}</span>}</span>
          <button type="button" aria-label={`Clear ${label}`} onClick={() => { setChosen(null); onChange(""); setText(""); setOpen(true); }}
            className="text-muted hover:text-ink"><X className="h-4 w-4" aria-hidden /></button>
        </div>
      </div>
    );
  }
  return (
    <div ref={box} className="relative block text-sm">
      <label htmlFor={id} className="mb-1 block font-medium text-ink">{label}</label>
      <div className="flex gap-2">
        <span className="flex h-9 min-w-0 flex-1 items-center gap-2 rounded-md border border-hairline bg-surface px-3 focus-within:border-accent">
          <Search className="h-4 w-4 shrink-0 text-muted" aria-hidden />
          <input id={id} role="combobox" aria-expanded={open} aria-controls={`${id}-list`} aria-autocomplete="list" autoComplete="off"
            value={text} maxLength={100} placeholder={placeholder} onFocus={() => setOpen(true)}
            onChange={(e) => { setText(e.target.value); setOpen(true); }} onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}
            className="w-full bg-transparent text-ink outline-none placeholder:text-muted" />
        </span>
        {departments.length > 1 && (
          <select aria-label={`${label}: department`} value={department} onChange={(e) => { setDepartment(e.target.value); setOpen(true); }}
            className="h-9 max-w-[12rem] rounded-md border border-hairline bg-surface px-2 text-sm text-ink">
            <option value="">All departments</option>
            {departments.map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
        )}
      </div>
      {open && (
        <ul id={`${id}-list`} role="listbox" aria-label={`${label}: matches`}
          className="absolute left-0 right-0 z-30 mt-1 max-h-72 overflow-y-auto rounded-lg bg-surface p-1 shadow-float dark:border dark:border-hairline">
          {found === null ? <li className="px-3 py-2 text-muted">Searching…</li>
            : failed ? <li className="px-3 py-2 text-muted">Could not search people. Try again.</li>
            : found.length === 0 ? <li className="px-3 py-2 text-muted">Nobody matches. Try another name or department.</li>
            : found.map((p) => (
              <li key={p.principal_id} role="option" aria-selected={value === p.principal_id}>
                <button type="button" onClick={() => { setChosen(p); onChange(p.principal_id); setOpen(false); if (keepOpen) setText(""); }}
                  className={cx("flex w-full flex-col rounded-md px-3 py-2 text-left hover:bg-fill", value === p.principal_id && "bg-accent-tint")}>
                  <span className="text-[14px] font-medium text-ink">{p.name ?? p.principal_id}</span>
                  <span className="text-[12px] text-muted">{[p.job_title, p.department].filter(Boolean).join(", ") || p.principal_id}</span>
                </button>
              </li>
            ))}
        </ul>
      )}
    </div>
  );
}
