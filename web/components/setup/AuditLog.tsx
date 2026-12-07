"use client";

import { Download, ScrollText } from "lucide-react";
import { useState } from "react";

import { TextInput } from "@/components/ui/Fields";
import { Button, Card, Empty, ErrorNote, SkeletonRows } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { fmtDateTime } from "@/lib/format";
import type { AuditEntry } from "@/lib/types";

const day = (offset: number) => new Date(Date.now() + offset * 86400000).toISOString().slice(0, 10);

const STREAM: Record<AuditEntry["stream"], string> = { governance: "Setting or decision", review: "Review", publication: "Published" };

function csvCell(value: unknown): string {
  const text = typeof value === "string" ? value : JSON.stringify(value ?? "");
  return /[",\n\r]/.test(text) || /^[=+\-@]/.test(text) ? `"${(/^[=+\-@]/.test(text) ? "'" : "") + text.replaceAll('"', '""')}"` : text;
}

/** Owner: every governance action, review event and publication in a period; viewable and downloadable for auditors. */
export function AuditLog() {
  const [from, setFrom] = useState(day(-30));
  const [to, setTo] = useState(day(0));
  const [entries, setEntries] = useState<AuditEntry[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const load = async () => {
    setBusy(true);
    setError("");
    try {
      const until = new Date(new Date(to + "T00:00:00").getTime() + 86400000).toISOString();
      const since = new Date(from + "T00:00:00").toISOString();
      const r = await api<{ entries: AuditEntry[] }>(`/governance/audit-export?since=${encodeURIComponent(since)}&until=${encodeURIComponent(until)}`);
      setEntries(r.entries);
    } catch (e) {
      setEntries(null);
      setError(e instanceof ApiError ? e.message : "Could not load the audit log.");
    } finally {
      setBusy(false);
    }
  };
  const download = () => {
    if (!entries) return;
    const head = ["recorded_at", "stream", "action", "actor", "subject_type", "subject_id", "details"];
    const rows = entries.map((e) => [e.recorded_at, e.stream, e.action, e.actor, e.subject_type, e.subject_id, e.details].map(csvCell).join(","));
    const url = URL.createObjectURL(new Blob([[head.join(","), ...rows].join("\r\n")], { type: "text/csv" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: `ruleledger-audit-${from}-to-${to}.csv` });
    a.click();
    URL.revokeObjectURL(url);
  };
  return (
    <div className="space-y-4">
      <Card className="flex flex-wrap items-end gap-3 p-4" aria-label="Audit period">
        <div className="w-44"><TextInput label="From" type="date" value={from} onChange={setFrom} required /></div>
        <div className="w-44"><TextInput label="To (inclusive)" type="date" value={to} onChange={setTo} required /></div>
        <Button variant="primary" icon={ScrollText} busy={busy} disabled={!from || !to || from > to} onClick={load}>Show</Button>
        {entries && entries.length > 0 && <Button variant="outline" icon={Download} onClick={download}>Download CSV</Button>}
      </Card>
      <p className="text-xs text-muted">Every setting changed, review decision and publication, with who did it and why. Rule text is not included. Viewing or downloading is itself recorded.</p>
      {error && <ErrorNote message={error} />}
      {busy && <SkeletonRows rows={3} height="h-10" />}
      {!busy && entries?.length === 0 && <Empty icon={ScrollText} title="Nothing recorded in that period" />}
      {!busy && entries && entries.length > 0 && (
        <Card className="overflow-x-auto">
          <table className="w-full text-left text-sm" aria-label="Audit log">
            <thead className="text-xs text-muted">
              <tr className="border-b border-hairline">
                <th className="px-4 py-2 font-normal">When</th><th className="px-4 py-2 font-normal">What</th>
                <th className="px-4 py-2 font-normal">Action</th><th className="px-4 py-2 font-normal">By</th><th className="px-4 py-2 font-normal">Subject</th>
              </tr>
            </thead>
            <tbody>
              {entries.map((e, n) => (
                <tr key={n} className="border-b border-hairline last:border-0">
                  <td className="whitespace-nowrap px-4 py-2 font-mono text-[12px] text-muted">{fmtDateTime(e.recorded_at)}</td>
                  <td className="px-4 py-2 text-muted">{STREAM[e.stream]}</td>
                  <td className="px-4 py-2 text-ink">{e.action.replaceAll("_", " ")}</td>
                  <td className="px-4 py-2 text-ink">{e.actor}</td>
                  <td className="px-4 py-2 font-mono text-[12px] text-muted">{e.subject_type} {e.subject_id.slice(0, 12)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
}
