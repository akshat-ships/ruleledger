"use client";

import { AlertTriangle, CheckCircle2, Clock, Plug, ShieldCheck, XCircle } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { Select, TextInput } from "@/components/ui/Fields";
import { Button, Card, Empty, ErrorNote, Pill, SectionLabel, SkeletonRows, useToast } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { fmtDate, fmtDateTime } from "@/lib/format";

type Provider = "microsoft-teams-channel" | "slack-channel" | "microsoft-mailbox" | "microsoft-drive" | "microsoft-teams-transcripts";

interface Connection {
  request_id: string;
  provider: Provider;
  kind: string;
  label: string;
  status: string;
  requested_by: string;
  requested_at: string;
  reviewed_at: string | null;
  sources: number;
  last_sync_at: string | null;
  failures: number;
  last_error: string | null;
  blocked_until: string | null;
}

interface AdminRequest { request_id: string; collection_id: string; requested_by: string; requested_at: string; provider: Provider; label: string | null }

const KINDS: { value: Provider; label: string; how: string; byLink: boolean }[] = [
  { value: "microsoft-teams-channel", label: "Teams channel", byLink: true,
    how: "In Teams, open the channel's ⋯ menu, choose Get link to channel, and paste it here." },
  { value: "slack-channel", label: "Slack channel", byLink: true,
    how: "Open the channel in Slack in a web browser and paste the address (app.slack.com/client/T…/C…). Your Slack admin must add the Ruleledger app to it." },
  { value: "microsoft-mailbox", label: "Shared mailbox folder", byLink: false, how: "Ask your Microsoft administrator for the folder's identifier." },
  { value: "microsoft-drive", label: "SharePoint or OneDrive library", byLink: false, how: "Ask your Microsoft administrator for the library's identifier." },
  { value: "microsoft-teams-transcripts", label: "Meeting transcripts", byLink: false, how: "The meeting organizer's identifier, from your Microsoft administrator." },
];

const STATUS: Record<string, { text: string; icon: typeof Clock }> = {
  awaiting_admin_validation: { text: "Waiting for an administrator", icon: Clock },
  awaiting_broker_validation: { text: "Approved; being switched on", icon: Clock },
  rejected: { text: "Not approved", icon: XCircle },
  active: { text: "Live", icon: CheckCircle2 },
  degraded: { text: "Live, with problems", icon: AlertTriangle },
  disconnected: { text: "Disconnected", icon: XCircle },
};

const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

function RequestForm({ onDone }: { onDone: () => void }) {
  const [provider, setProvider] = useState<Provider>("microsoft-teams-channel");
  const [label, setLabel] = useState("");
  const [target, setTarget] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const toast = useToast();
  const kind = KINDS.find((k) => k.value === provider)!;
  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      await api("/governance/connections", { method: "POST", body: {
        provider, label: label.trim(), authorized: true, ...(kind.byLink ? { link: target.trim() } : { collection_id: target.trim() }) } });
      toast("Requested; an administrator will review it");
      setLabel("");
      setTarget("");
      onDone();
    } catch (e) {
      setError(e instanceof ApiError && e.status === 422 ? "Check the link or identifier: it does not name a channel or folder." : message(e, "Could not send the request."));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card className="space-y-3 p-4" aria-label="Connect a source">
      <div className="grid gap-3 sm:grid-cols-[220px_1fr]">
        <Select label="What to connect" value={provider} onChange={(v) => { setProvider(v as Provider); setTarget(""); }}
          options={KINDS.map((k) => ({ value: k.value, label: k.label }))} />
        <TextInput label="Name it" value={label} onChange={setLabel} maxLength={80} required />
      </div>
      <TextInput label={kind.byLink ? "Link" : "Identifier"} value={target} onChange={setTarget} maxLength={2000} required />
      <p className="text-xs text-muted">{kind.how}</p>
      <p className="text-xs text-muted">Nothing is read until a different administrator approves the request. Afterwards, people see a message only if they can see it there.</p>
      {error && <ErrorNote message={error} />}
      <Button variant="primary" icon={Plug} busy={busy} disabled={!label.trim() || !target.trim()} onClick={submit}>Request this connection</Button>
    </Card>
  );
}

function AdminQueue() {
  const [queue, setQueue] = useState<{ enabled: boolean; requests: AdminRequest[] } | null>(null);
  const [checks, setChecks] = useState<Record<string, boolean[]>>({});
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const toast = useToast();
  const load = useCallback(() => {
    api<{ enabled: boolean; requests: AdminRequest[] }>("/governance/microsoft-admin-reviews").then(setQueue, () => setQueue({ enabled: false, requests: [] }));
  }, []);
  useEffect(load, [load]);
  if (!queue?.enabled || !queue.requests.length) return null;
  const decide = async (r: AdminRequest, approved: boolean) => {
    const [consent, collection, identity] = checks[r.request_id] ?? [false, false, false];
    setBusy(r.request_id + approved);
    setError("");
    try {
      await api(`/governance/microsoft-admin-reviews/${encodeURIComponent(r.request_id)}`, { method: "POST",
        body: { approved, consent_verified: consent, collection_verified: collection, identity_mapping_verified: identity } });
      toast(approved ? "Approved" : "Not approved");
      load();
    } catch (e) {
      setError(message(e, "Could not record the decision."));
    } finally {
      setBusy("");
    }
  };
  const CHECKS = ["The app's access is limited to what this needs", "This is the right channel, folder or library", "People are mapped to their accounts"];
  return (
    <section aria-label="Waiting for your approval">
      <SectionLabel icon={ShieldCheck} count={queue.requests.length}>Waiting for your approval (administrator)</SectionLabel>
      <ul className="mt-3 space-y-2">
        {queue.requests.map((r) => {
          const ticked = checks[r.request_id] ?? [false, false, false];
          return (
            <Card as="li" key={r.request_id} className="space-y-2 p-4">
              <p className="text-sm font-semibold text-ink">{r.label ?? r.collection_id} <span className="font-normal text-muted">· {KINDS.find((k) => k.value === r.provider)?.label}</span></p>
              <p className="font-mono text-[11px] text-muted">{r.collection_id} · asked by {r.requested_by} on {fmtDate(r.requested_at)}</p>
              <fieldset className="space-y-1">
                <legend className="sr-only">Checks before approving</legend>
                {CHECKS.map((c, n) => (
                  <label key={c} className="flex items-center gap-2 text-sm text-ink">
                    <input type="checkbox" checked={ticked[n]} onChange={(e) => setChecks({ ...checks, [r.request_id]: ticked.map((v, i) => (i === n ? e.target.checked : v)) })} />{c}
                  </label>
                ))}
              </fieldset>
              <div className="flex flex-wrap gap-2">
                <Button variant="primary" busy={busy === r.request_id + "true"} disabled={!ticked.every(Boolean) || !!busy} onClick={() => decide(r, true)}>Approve</Button>
                <Button variant="outline" busy={busy === r.request_id + "false"} disabled={!!busy} onClick={() => decide(r, false)}>Do not approve</Button>
              </div>
            </Card>
          );
        })}
      </ul>
      {error && <ErrorNote message={error} />}
    </section>
  );
}

/** Owner: connect Teams channels, Slack channels, mailboxes and libraries, and see whether each is live and fresh. */
export function Connections() {
  const [list, setList] = useState<Connection[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<{ connections: Connection[] }>("/governance/connections").then((r) => { setError(""); setList(r.connections); },
      (e) => setError(message(e, "Could not load connections.")));
  }, []);
  useEffect(load, [load]);
  return (
    <div className="space-y-6">
      <AdminQueue />
      <RequestForm onDone={load} />
      {error ? <ErrorNote message={error} onRetry={load} /> : !list ? <SkeletonRows rows={2} /> : !list.length
        ? <Empty icon={Plug} title="Nothing connected yet">Connect the channels and mailboxes where your team agrees rule changes.</Empty>
        : (
          <ul className="space-y-2" aria-label="Connections">
            {list.map((c) => {
              const s = STATUS[c.status] ?? { text: c.status, icon: Clock };
              const Icon = s.icon;
              const live = c.status === "active" || c.status === "degraded";
              return (
                <Card as="li" key={c.request_id} className="space-y-1 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-sm font-semibold text-ink">{c.label} <span className="font-normal text-muted">· {c.kind}</span></p>
                    <Pill><Icon className="mr-1 inline h-3 w-3" aria-hidden />{s.text}</Pill>
                  </div>
                  <p className="text-xs text-muted">
                    {live ? `${c.sources} ${c.sources === 1 ? "thread or item" : "threads or items"} · last checked ${c.last_sync_at ? fmtDateTime(c.last_sync_at) : "not yet"}`
                      : `Asked by ${c.requested_by} on ${fmtDate(c.requested_at)}`}
                  </p>
                  {live && c.failures > 0 && (
                    <p role="alert" className="flex items-center gap-1 text-xs text-rose">
                      <AlertTriangle className="h-3 w-3" aria-hidden />
                      {c.failures} failed {c.failures === 1 ? "attempt" : "attempts"}
                      {c.last_error === "throttled" ? " (the provider asked us to slow down)" : c.last_error === "provider_error" ? " (the provider refused or was unavailable)" : ""}
                      {c.blocked_until ? `; trying again after ${fmtDateTime(c.blocked_until)}` : ""}
                    </p>
                  )}
                </Card>
              );
            })}
          </ul>
        )}
    </div>
  );
}
