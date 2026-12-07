"use client";

import { Building2, Plus } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { TextInput } from "@/components/ui/Fields";
import { Button, Card, Empty, ErrorNote, SkeletonRows, useToast } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import type { ClientApprover } from "@/lib/types";

const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

function Row({ approver, reload }: { approver: ClientApprover; reload: () => void }) {
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const toast = useToast();
  const remove = async () => {
    setBusy(true);
    setError("");
    try {
      await api(`/governance/client-approvers/${encodeURIComponent(approver.principal_id)}/removal`, { method: "POST", body: { rationale: why.trim() } });
      toast("Client approver removed");
      reload();
    } catch (e) {
      setError(message(e, "Could not remove them."));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card as="li" className="space-y-3 p-4">
      <div>
        <p className="text-sm font-semibold text-ink">{approver.display_name} · {approver.company}</p>
        <p className="mt-1 font-mono text-[12px] text-muted">{approver.email}</p>
      </div>
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-[220px] flex-1"><TextInput label={`Why remove ${approver.display_name}`} value={why} onChange={setWhy} /></div>
        <Button variant="outline" busy={busy} disabled={!why.trim()} onClick={remove}>Remove</Button>
      </div>
      {error && <ErrorNote message={error} />}
    </Card>
  );
}

/** Owner: people at a client who approve changes by link, without an account. */
export function ClientApprovers() {
  const [list, setList] = useState<ClientApprover[] | null>(null);
  const [error, setError] = useState("");
  const [form, setForm] = useState({ display_name: "", company: "", email: "" });
  const [busy, setBusy] = useState(false);
  const [saveError, setSaveError] = useState("");
  const toast = useToast();
  const load = useCallback(() => {
    api<{ approvers: ClientApprover[] }>("/governance/client-approvers").then((r) => { setError(""); setList(r.approvers); },
      (e) => setError(message(e, "Could not load the client approvers.")));
  }, []);
  useEffect(load, [load]);
  const add = async () => {
    setBusy(true);
    setSaveError("");
    try {
      await api("/governance/client-approvers", { method: "POST", body: { display_name: form.display_name.trim(), company: form.company.trim(), email: form.email.trim() } });
      toast("Client approver added");
      setForm({ display_name: "", company: "", email: "" });
      load();
    } catch (e) {
      setSaveError(message(e, "Could not add them."));
    } finally {
      setBusy(false);
    }
  };
  const ready = form.display_name.trim() && form.company.trim() && /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(form.email.trim());
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted">
        People at a client who sign off changes. They get no account: when a change reaches their step, Ruleledger e-mails them a link for that
        one change, which works once and expires. Their e-mail address is used for nothing else.
      </p>
      <Card className="space-y-3 p-4" aria-label="Add a client approver">
        <div className="grid gap-3 sm:grid-cols-3">
          <TextInput label="Name" value={form.display_name} onChange={(v) => setForm({ ...form, display_name: v })} maxLength={120} required />
          <TextInput label="Company" value={form.company} onChange={(v) => setForm({ ...form, company: v })} maxLength={120} required />
          <TextInput label="E-mail" type="email" value={form.email} onChange={(v) => setForm({ ...form, email: v })} maxLength={320} required />
        </div>
        {saveError && <ErrorNote message={saveError} />}
        <Button variant="primary" icon={Plus} busy={busy} disabled={!ready} onClick={add}>Add client approver</Button>
      </Card>
      {error ? <ErrorNote message={error} onRetry={load} /> : !list ? <SkeletonRows rows={2} /> : !list.length
        ? <Empty icon={Building2} title="No client approvers yet">Add the people at your clients who approve rule changes.</Empty>
        : <ul className="space-y-2">{list.map((a) => <Row key={a.principal_id} approver={a} reload={load} />)}</ul>}
    </div>
  );
}
