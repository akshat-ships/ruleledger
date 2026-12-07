"use client";

import { Plus, Stamp, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { Select, TextInput } from "@/components/ui/Fields";
import { Button, Card, ErrorNote, Pill, SkeletonRows, useToast } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { fmtDate } from "@/lib/format";
import type { ChainDefinition, ChainStepDefinition, ClientApprover, Setup } from "@/lib/types";

const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);
const RISKS = [{ risk: "normal" as const, title: "Normal changes" }, { risk: "high" as const, title: "High-risk changes" }];
const blank = (position: number): ChainStepDefinition =>
  ({ position, name: "", members: [], required: 1, deadline_days: 1, escalate_to: null, external: false, share_evidence: false });
type Person = { id: string; label: string; client: boolean };

function StepEditor({ step, index, count, people, onChange, onRemove }: {
  step: ChainStepDefinition; index: number; count: number; people: Person[];
  onChange: (s: ChainStepDefinition) => void; onRemove: () => void;
}) {
  const staff = people.filter((p) => !p.client);
  const shown = step.external ? people : staff;
  const toggle = (p: string) => onChange({ ...step, members: step.members.includes(p) ? step.members.filter((m) => m !== p) : [...step.members, p],
    required: Math.min(step.required, Math.max(1, step.members.length + (step.members.includes(p) ? -1 : 1))) });
  return (
    <Card as="li" className="space-y-3 p-3" aria-label={`Step ${index + 1}`}>
      <div className="grid gap-3 sm:grid-cols-[110px_1fr_auto]">
        <Select label="Order" value={String(step.position)} onChange={(v) => onChange({ ...step, position: Number(v) })}
          options={Array.from({ length: count }, (_, n) => ({ value: String(n + 1), label: n + 1 === 1 ? "1st" : `${n + 1}` }))} />
        <TextInput label="Step name" value={step.name} onChange={(v) => onChange({ ...step, name: v })} maxLength={60} required />
        <div className="flex items-end"><Button variant="outline" icon={Trash2} onClick={onRemove}>Remove</Button></div>
      </div>
      <fieldset>
        <legend className="text-sm text-ink">Who approves</legend>
        <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1">
          {shown.map((p) => (
            <label key={p.id} className="flex items-center gap-1.5 text-sm text-ink">
              <input type="checkbox" checked={step.members.includes(p.id)} onChange={() => toggle(p.id)} />{p.label}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="grid gap-3 sm:grid-cols-4">
        <TextInput label="Approvals needed" type="number" min={1} max={Math.max(1, step.members.length)} value={String(step.required)}
          onChange={(v) => onChange({ ...step, required: Math.max(1, Number(v) || 1) })} />
        <TextInput label="Deadline (working days)" type="number" min={1} max={30} value={String(step.deadline_days)}
          onChange={(v) => onChange({ ...step, deadline_days: Math.min(30, Math.max(1, Number(v) || 1)) })} />
        <Select label="If late, escalate to" value={step.escalate_to ?? ""} onChange={(v) => onChange({ ...step, escalate_to: v || null })}
          placeholder="Nobody" options={[{ value: "", label: "Nobody" }, ...staff.map((p) => ({ value: p.id, label: p.label }))]} />
        <label className="flex items-end gap-1.5 pb-2 text-sm text-ink">
          <input type="checkbox" checked={step.external} onChange={(e) => onChange({ ...step, external: e.target.checked, share_evidence: false,
            members: e.target.checked ? step.members : step.members.filter((m) => staff.some((p) => p.id === m)) })} />Client step
        </label>
      </div>
      {step.external && (
        <label className="flex items-center gap-1.5 text-sm text-ink">
          <input type="checkbox" checked={step.share_evidence} onChange={(e) => onChange({ ...step, share_evidence: e.target.checked })} />
          Let client approvers read the source passages (otherwise they see the rule, its dates and scope only)
        </label>
      )}
    </Card>
  );
}

function ChainEditor({ risk, title, current, people, reload }: {
  risk: "normal" | "high"; title: string; current: ChainDefinition | undefined; people: Person[]; reload: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(current?.name ?? `${title} chain`);
  const [steps, setSteps] = useState<ChainStepDefinition[]>(current?.steps ?? [blank(1)]);
  const [why, setWhy] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const run = async (fn: () => Promise<unknown>, done: string) => {
    setBusy(true);
    setError("");
    try {
      await fn();
      toast(done);
      setEditing(false);
      reload();
    } catch (e) {
      setError(message(e, "Could not save the chain."));
    } finally {
      setBusy(false);
    }
  };
  const ready = name.trim() && steps.every((s) => s.name.trim() && s.members.length && s.required <= s.members.length);
  return (
    <Card className="space-y-3 p-4" aria-label={title}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-semibold text-ink">{title}</p>
        {current ? <span className="font-mono text-[12px] text-muted">{current.name} · since {fmtDate(current.created_at)} by {current.created_by}</span>
          : <Pill>No chain: the final reviewer decides alone</Pill>}
      </div>
      {current && !editing && (
        <ol className="space-y-1 text-sm text-ink">
          {current.steps.map((s) => (
            <li key={s.name}>
              {s.position}. {s.name}{s.external ? " (client)" : ""}: {s.required} of {s.members.map((m) => current.people?.[m] ?? m).join(", ")} · {s.deadline_days} working day{s.deadline_days > 1 ? "s" : ""}
              {s.share_evidence ? " · sees the sources" : ""}
              {s.escalate_to ? ` · late goes to ${s.escalate_to}` : ""}
            </li>
          ))}
        </ol>
      )}
      {editing ? (
        <div className="space-y-3">
          <TextInput label="Chain name" value={name} onChange={setName} maxLength={80} required />
          <ul className="space-y-2">
            {steps.map((s, i) => (
              <StepEditor key={i} step={s} index={i} count={steps.length} people={people}
                onChange={(next) => setSteps(steps.map((x, j) => (j === i ? next : x)))}
                onRemove={() => setSteps(steps.filter((_, j) => j !== i))} />
            ))}
          </ul>
          <p className="text-xs text-muted">Steps with the same order run at the same time. The person who proposed a change never approves it, and nobody approves two steps. A late step is escalated, never approved.</p>
          {error && <ErrorNote message={error} />}
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" icon={Plus} disabled={steps.length >= 8} onClick={() => setSteps([...steps, blank(Math.min(8, steps.length + 1))])}>Add a step</Button>
            <Button variant="primary" busy={busy} disabled={!ready || !steps.length} onClick={() => run(() => api(`/governance/approval-chains/${risk}`, {
              method: "PUT", body: { name: name.trim(), steps: steps.map((s) => ({ ...s, name: s.name.trim() })) } }), "Chain saved")}>Save as the new chain</Button>
            <Button variant="outline" onClick={() => setEditing(false)}>Cancel</Button>
          </div>
          <p className="text-xs text-muted">Changes already in progress keep the chain they started with.</p>
        </div>
      ) : (
        <div className="flex flex-wrap items-end gap-2">
          <Button variant="accent-outline" icon={Stamp} onClick={() => setEditing(true)}>{current ? "Change this chain" : "Set up a chain"}</Button>
          {current && (
            <>
              <div className="min-w-[220px] flex-1"><TextInput label="Why remove it" value={why} onChange={setWhy} /></div>
              <Button variant="outline" busy={busy} disabled={!why.trim()} onClick={() => run(() => api(`/governance/approval-chains/${risk}/retirement`, {
                method: "POST", body: { rationale: why.trim() } }), "Chain removed")}>Remove chain</Button>
            </>
          )}
          {error && <ErrorNote message={error} />}
        </div>
      )}
    </Card>
  );
}

/** Owner: who must agree before a change can be published, for normal and high-risk changes. */
export function ApprovalChains({ setup }: { setup: Setup }) {
  const [chains, setChains] = useState<ChainDefinition[] | null>(null);
  const [clients, setClients] = useState<ClientApprover[]>([]);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<{ chains: ChainDefinition[] }>("/governance/approval-chains").then((r) => setChains(r.chains), (e) => setError(message(e, "Could not load the chains.")));
    api<{ approvers: ClientApprover[] }>("/governance/client-approvers").then((r) => setClients(r.approvers), () => setClients([]));
  }, []);
  useEffect(load, [load]);
  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!chains) return <SkeletonRows rows={2} height="h-24" />;
  const people: Person[] = [
    ...setup.members.filter((m) => m.role !== "employee").map((m) => ({ id: m.principal_id, label: m.principal_id, client: false })),
    ...clients.map((c) => ({ id: c.principal_id, label: `${c.display_name} (${c.company})`, client: true })),
  ];
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted">Each step must approve, in order, before the final reviewer can publish. Use a client step for the client&apos;s
        sign-off: people at the client approve through a link sent to them, without an account. Add them under Client approvers.</p>
      {RISKS.map(({ risk, title }) => {
        const current = chains.find((c) => c.risk === risk);
        return <ChainEditor key={`${risk}:${current?.chain_id ?? "none"}`} risk={risk} title={title} current={current} people={people} reload={load} />;
      })}
    </div>
  );
}
