"use client";

import { AlertTriangle, CheckCircle2, Clock, Mail, Pause, Play, Plug, PlugZap, ShieldCheck, XCircle } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { ForwardingAddresses } from "@/components/sources/ForwardingAddresses";
import { Select, TextArea, TextInput } from "@/components/ui/Fields";
import { Button, Card, Empty, ErrorNote, Pill, SectionLabel, SkeletonRows, useToast } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { fmtAgo, fmtDate, fmtDateTime, personLabel } from "@/lib/format";

type Provider = "microsoft-teams-channel" | "slack-channel" | "microsoft-mailbox" | "microsoft-drive" | "microsoft-teams-transcripts" | "google-drive"
  | "gmail-label";

interface Connection {
  request_id: string;
  provider: Provider;
  kind: string;
  label: string;
  status: string;
  requested_by: string;
  requested_by_name?: string | null;
  requested_at: string;
  reviewed_at: string | null;
  sources: number;
  last_sync_at: string | null;
  failures: number;
  last_error: string | null;
  blocked_until: string | null;
  paused_at: string | null;
  readers: string | null;  // who can read what it brings in: channel members, an Entra group's members, or consenting people
  sender_domains: string[] | null;  // mailboxes only: read mail from these domains; empty = every sender
  collection_id: string;  // the exact channel, folder, library or label it reads
  next_sync_at: string | null;
  last_change_at: string | null;  // when it last saw a new or changed item
  changed_7d: number;
  waiting: number;  // items read but not yet processed
  triage_30d: Triage | null;  // how the noise filter sorted its messages in the last 30 days; null until live
}

interface Triage { kept: number; questions: number; discussion: number; dropped: number }

interface Impact { request_id: string; sources: number; rules: number; examples: string[] }

interface AdminRequest { request_id: string; collection_id: string; requested_by: string; requested_by_name?: string | null; requested_at: string; provider: Provider; label: string | null;
  sender_domains: string[] | null }

/** What each kind of connection reads, in the words an owner would use. */
const READS: Record<Provider, string> = {
  "microsoft-teams-channel": "New and edited messages in this channel's threads",
  "slack-channel": "New and edited messages in this channel and its threads",
  "microsoft-mailbox": "Mail arriving in this shared mailbox folder",
  "microsoft-drive": "Files added or changed in this library",
  "microsoft-teams-transcripts": "Transcripts of this organizer's meetings",
  "google-drive": "Files added or changed in this shared drive",
  "gmail-label": "Mail with this label in the shared account",
};

/** A healthy connection checks for changes every minute; ten minutes without a check means it has fallen behind. */
const BEHIND_MS = 10 * 60 * 1000;

export function isBehind(c: Pick<Connection, "status" | "paused_at" | "last_sync_at" | "blocked_until">, now = Date.now()): boolean {
  if (!(c.status === "active" || c.status === "degraded") || c.paused_at) return false;
  if (c.blocked_until && new Date(c.blocked_until).getTime() > now) return false;  // waiting for the provider, shown separately
  return !c.last_sync_at || now - new Date(c.last_sync_at).getTime() > BEHIND_MS;
}

const plural = (n: number, one: string, many: string) => `${n.toLocaleString("en-IN")} ${n === 1 ? one : many}`;

const KINDS: { value: Provider; label: string; how: string; byLink: boolean }[] = [
  { value: "microsoft-teams-channel", label: "Teams channel", byLink: true,
    how: "In Teams, open the channel's ⋯ menu, choose Get link to channel, and paste it here. The Ruleledger app must be added to the team; everyone in the channel will be able to see what it brings in." },
  { value: "slack-channel", label: "Slack channel", byLink: true,
    how: "Open the channel in Slack in a web browser and paste the address (app.slack.com/client/T…/C…). Your Slack admin must add the Ruleledger app to it." },
  { value: "microsoft-mailbox", label: "Shared mailbox folder", byLink: false, how: "Ask your Microsoft administrator for the folder's identifier." },
  { value: "microsoft-drive", label: "SharePoint or OneDrive library", byLink: false, how: "Ask your Microsoft administrator for the library's identifier." },
  { value: "microsoft-teams-transcripts", label: "Meeting transcripts", byLink: false, how: "The meeting organizer's identifier, from your Microsoft administrator." },
  { value: "google-drive", label: "Google shared drive", byLink: true,
    how: "Open the shared drive in Google Drive in a browser and copy the address (drive.google.com/drive/folders/…)." },
  { value: "gmail-label", label: "Gmail label of a shared account", byLink: false,
    how: "Ask your Google administrator for the label's identifier (written as mailbox!domain!!label)." },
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

const MAIL: Provider[] = ["microsoft-mailbox", "gmail-label"];
const DOMAIN = /^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;

/** "Client-A.com, @b.example" → ["b.example", "client-a.com"]; `bad` lists what is not a domain. */
export function parseDomains(text: string): { domains: string[]; bad: string[] } {
  const items = text.split(/[\s,;]+/).map((d) => d.trim().toLowerCase().replace(/^@/, "").replace(/\.$/, "")).filter(Boolean);
  const unique = Array.from(new Set(items)).sort();
  return { domains: unique.filter((d) => DOMAIN.test(d)), bad: unique.filter((d) => !DOMAIN.test(d)) };
}

const DOMAIN_HINT = "Separate with commas, like client-a.com, client-b.com. Subdomains are included.";

function RequestForm({ onDone }: { onDone: () => void }) {
  const [provider, setProvider] = useState<Provider>("microsoft-teams-channel");
  const [label, setLabel] = useState("");
  const [target, setTarget] = useState("");
  const [senders, setSenders] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const toast = useToast();
  const kind = KINDS.find((k) => k.value === provider)!;
  const mail = MAIL.includes(provider);
  const parsed = parseDomains(senders);
  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      await api("/governance/connections", { method: "POST", body: {
        provider, label: label.trim(), authorized: true, ...(kind.byLink ? { link: target.trim() } : { collection_id: target.trim() }),
        ...(mail && parsed.domains.length ? { sender_domains: parsed.domains } : {}) } });
      toast("Requested; an administrator will review it");
      setLabel("");
      setTarget("");
      setSenders("");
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
      {mail && (
        <div className="space-y-1">
          <TextInput label="Only read mail from these domains (optional)" value={senders} onChange={setSenders} maxLength={2000} />
          <p className="text-xs text-muted">
            {DOMAIN_HINT} Mail from anyone else in the folder is never downloaded. Leave empty to read all of it.
          </p>
          {parsed.bad.length > 0 && <p role="alert" className="text-xs text-correction">Not a domain: {parsed.bad.join(", ")}. Use the part after @.</p>}
        </div>
      )}
      <p className="text-xs text-muted">Nothing is read until a different administrator approves the request. Afterwards, people see a message only if they can see it there.</p>
      {error && <ErrorNote message={error} />}
      <Button variant="primary" icon={Plug} busy={busy} disabled={!label.trim() || !target.trim() || (mail && parsed.bad.length > 0)} onClick={submit}>
        Request this connection
      </Button>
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
              <p className="text-xs text-muted">{READS[r.provider]}</p>
              <p className="font-mono text-[12px] text-muted">{r.collection_id} · asked by {personLabel(r.requested_by_name, r.requested_by)} on {fmtDate(r.requested_at)}</p>
              {MAIL.includes(r.provider) && (
                <p className="flex items-center gap-1 text-xs text-muted">
                  <Mail className="h-3 w-3" aria-hidden />
                  Mail read from: <span className="text-ink">{r.sender_domains?.length ? r.sender_domains.join(", ") : "all senders in the folder"}</span>
                </p>
              )}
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

/** Mailboxes: whose mail is read. Owners narrow it to client domains; mail from anyone else is never downloaded. */
function SenderFilter({ c, live, onDone }: { c: Connection; live: boolean; onDone: () => void }) {
  const current = c.sender_domains ?? [];
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const toast = useToast();
  const parsed = parseDomains(text);
  // Narrowing retires mail already read; widening (or reading everyone again) takes nothing away.
  const narrowed = !parsed.domains.length ? "" : !current.length ? "senders outside these domains"
    : current.filter((d) => !parsed.domains.includes(d)).join(", ");
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      await api(`/governance/connections/${encodeURIComponent(c.request_id)}/sender-domains`, { method: "PUT", body: { domains: parsed.domains } });
      toast(parsed.domains.length ? "Saved: only mail from these domains is read" : "Saved: all mail in the folder is read");
      setEditing(false);
      onDone();
    } catch (e) {
      setError(message(e, "Could not save the domains."));
    } finally {
      setBusy(false);
    }
  };
  if (!editing)
    return (
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
        <Mail className="h-3 w-3" aria-hidden />
        <span>Mail read from: <span className="text-ink">{current.length ? current.join(", ") : "all senders"}</span></span>
        <Button variant="ghost" onClick={() => { setText(current.join(", ")); setEditing(true); }}>Change</Button>
      </div>
    );
  return (
    <div className="space-y-2 rounded-lg border border-hairline p-3" role="group" aria-label="Whose mail is read">
      <TextInput label="Only read mail from these domains" value={text} onChange={setText} maxLength={2000} />
      <p className="text-xs text-muted">{DOMAIN_HINT} Leave empty to read all mail in the folder.</p>
      {parsed.bad.length > 0 && <p role="alert" className="text-xs text-correction">Not a domain: {parsed.bad.join(", ")}. Use the part after @.</p>}
      {live && narrowed && (
        <p className="flex items-start gap-1 text-xs text-correction">
          <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" aria-hidden />
          Mail already read from {narrowed} stops being used, and rules that quote it stop being answered.
        </p>
      )}
      {error && <ErrorNote message={error} />}
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" busy={busy} disabled={parsed.bad.length > 0} onClick={save}>Save</Button>
        <Button variant="ghost" disabled={busy} onClick={() => setEditing(false)}>Cancel</Button>
      </div>
    </div>
  );
}

/** Is it keeping up: when it last checked, when it last saw something new, and anything waiting to be processed. */
function Freshness({ c }: { c: Connection }) {
  const behind = isBehind(c);
  return (
    <div className="space-y-0.5 text-xs text-muted">
      {behind ? (
        <p role="alert" className="flex items-center gap-1 text-correction">
          <AlertTriangle className="h-3 w-3" aria-hidden />
          Behind schedule: {c.last_sync_at ? `last checked ${fmtAgo(c.last_sync_at)}` : "not checked yet"}. It normally checks every minute.
        </p>
      ) : (
        <p>{c.last_sync_at ? `Checked ${fmtAgo(c.last_sync_at)}` : "Not checked yet"}{c.paused_at ? "" : " · checks every minute"}</p>
      )}
      <p>
        {c.last_change_at ? `Last new or changed item ${fmtAgo(c.last_change_at)}` : "Nothing new seen yet"}
        {c.changed_7d > 0 ? ` · ${plural(c.changed_7d, "item", "items")} this week` : ""}
        {" · "}{plural(c.sources, "item", "items")} in all
      </p>
      {c.waiting > 0 && <p>{plural(c.waiting, "item is", "items are")} waiting to be processed.</p>}
    </div>
  );
}

/** How the noise filter sorted this source's messages: what reached review and what was set aside. */
function FilterResult({ t }: { t: Triage }) {
  const total = t.kept + t.questions + t.discussion + t.dropped;
  if (!total) return <p className="text-xs text-muted">No messages sorted in the last 30 days.</p>;
  return (
    <p className="text-xs text-muted">
      Last 30 days, of {plural(total, "message", "messages")}: <span className="text-ink">{plural(t.kept, "possible rule change", "possible rule changes")}</span>
      {" "}went to review, {plural(t.questions, "question", "questions")}, {t.discussion.toLocaleString("en-IN")} discussion,
      {" "}{t.dropped.toLocaleString("en-IN")} set aside as noise.
    </p>
  );
}

/** One line above the list: how many are live and how many need someone to look. */
export function summarize(list: Connection[], now = Date.now()) {
  const live = list.filter((c) => c.status === "active" || c.status === "degraded");
  const attention = live.filter((c) => !c.paused_at && (c.status === "degraded" || c.failures > 0 || isBehind(c, now)));
  const waiting = list.filter((c) => c.status === "awaiting_admin_validation" || c.status === "awaiting_broker_validation");
  return { live: live.length, attention: attention.length, paused: live.filter((c) => c.paused_at).length, waiting: waiting.length };
}

/** Pause / resume, and disconnect after seeing exactly which current rules would stop being answered. */
function Controls({ c, onDone }: { c: Connection; onDone: () => void }) {
  const [busy, setBusy] = useState("");
  const [impact, setImpact] = useState<Impact | null>(null);
  const [reason, setReason] = useState("");
  const [understood, setUnderstood] = useState(false);
  const [error, setError] = useState("");
  const toast = useToast();
  const path = `/governance/connections/${encodeURIComponent(c.request_id)}`;
  const run = async (key: string, fn: () => Promise<void>) => {
    setBusy(key);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(message(e, "That did not work. Try again."));
    } finally {
      setBusy("");
    }
  };
  const pause = (paused: boolean) => run("pause", async () => {
    await api(`${path}/pause`, { method: "POST", body: { paused } });
    toast(paused ? "Paused: nothing new will be read" : "Resumed: catching up now");
    onDone();
  });
  const preview = () => run("impact", async () => {
    setImpact(await api<Impact>(`${path}/disconnect-impact`));
    setUnderstood(false);
  });
  const disconnect = () => run("disconnect", async () => {
    try {
      await api(`${path}/disconnect`, { method: "POST", body: { expected_rules: impact!.rules, reason: reason.trim() } });
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {  // the impact changed: show the new list and ask again
        setImpact(await api<Impact>(`${path}/disconnect-impact`).catch(() => impact));
        setUnderstood(false);
      }
      throw e;
    }
    toast("Disconnected");
    setImpact(null);
    onDone();
  });
  return (
    <div className="space-y-2 pt-1">
      {!impact && (
        <div className="flex flex-wrap gap-2">
          {c.paused_at
            ? <Button variant="outline" icon={Play} busy={busy === "pause"} disabled={!!busy} onClick={() => pause(false)}>Resume</Button>
            : <Button variant="outline" icon={Pause} busy={busy === "pause"} disabled={!!busy} onClick={() => pause(true)}>Pause</Button>}
          <Button variant="ghost" icon={PlugZap} busy={busy === "impact"} disabled={!!busy} onClick={preview}>Disconnect…</Button>
        </div>
      )}
      {impact && (
        <div className="space-y-3 rounded-lg border border-correction-line bg-correction-tint/40 p-3" role="group" aria-label="Disconnect this connection">
          <p className="text-sm text-ink">
            Disconnecting is permanent. Ruleledger stops reading <b>{c.label}</b> and nobody can open the {impact.sources}{" "}
            {impact.sources === 1 ? "thread or item" : "threads or items"} it brought in.
          </p>
          {impact.rules > 0 ? (
            <>
              <p className="text-sm font-semibold text-correction">
                {impact.rules} current {impact.rules === 1 ? "rule quotes" : "rules quote"} it and will stop being answered:
              </p>
              <ul className="list-disc space-y-1 pl-5 text-sm text-ink">
                {impact.examples.map((e) => <li key={e}>{e}</li>)}
                {impact.rules > impact.examples.length && <li className="text-muted">and {impact.rules - impact.examples.length} more</li>}
              </ul>
              <p className="text-xs text-muted">To keep a rule, publish it again from another source first. If you only want to stop new reading, pause instead.</p>
            </>
          ) : <p className="text-sm text-muted">No current rule quotes it.</p>}
          <TextArea label="Why disconnect?" value={reason} onChange={setReason} maxLength={500} required rows={2} />
          {impact.rules > 0 && (
            <label className="flex items-center gap-2 text-sm text-ink">
              <input type="checkbox" checked={understood} onChange={(e) => setUnderstood(e.target.checked)} />
              {impact.rules} {impact.rules === 1 ? "rule" : "rules"} will stop being answered
            </label>
          )}
          <div className="flex flex-wrap gap-2">
            <Button variant="danger" icon={PlugZap} busy={busy === "disconnect"} onClick={disconnect}
              disabled={!!busy || reason.trim().length < 3 || (impact.rules > 0 && !understood)}>Disconnect for good</Button>
            {!c.paused_at && <Button variant="outline" icon={Pause} disabled={!!busy} onClick={() => { setImpact(null); pause(true); }}>Pause instead</Button>}
            <Button variant="ghost" disabled={!!busy} onClick={() => setImpact(null)}>Cancel</Button>
          </div>
        </div>
      )}
      {error && <ErrorNote message={error} />}
    </div>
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
      {error ? <ErrorNote message={error} onRetry={load} /> : !list ? <SkeletonRows rows={2} /> : !list.length
        ? <Empty icon={Plug} title="Nothing connected yet">Connect the channels and mailboxes where your team agrees rule changes.</Empty>
        : (
          <>
          <ConnectionsSummary list={list} />
          <ul className="space-y-2" aria-label="Connections">
            {list.map((c) => {
              const live = c.status === "active" || c.status === "degraded";
              const s = live && c.paused_at ? { text: "Paused", icon: Pause } : STATUS[c.status] ?? { text: c.status, icon: Clock };
              const Icon = s.icon;
              return (
                <Card as="li" key={c.request_id} className="space-y-1 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-sm font-semibold text-ink">{c.label} <span className="font-normal text-muted">· {c.kind}</span></p>
                    <Pill><Icon className="mr-1 inline h-3 w-3" aria-hidden />{s.text}</Pill>
                  </div>
                  <p className="text-xs text-muted">
                    {READS[c.provider]}: <span className="break-all font-mono text-[12px]">{c.collection_id}</span>
                  </p>
                  {!live && <p className="text-xs text-muted">Asked by {personLabel(c.requested_by_name, c.requested_by)} on {fmtDate(c.requested_at)}</p>}
                  {live && <Freshness c={c} />}
                  {live && c.triage_30d && <FilterResult t={c.triage_30d} />}
                  {live && c.readers && <p className="text-xs text-muted">Readable by: <span className="text-ink">{c.readers}</span></p>}
                  {MAIL.includes(c.provider) && c.status !== "disconnected" && c.status !== "rejected" && <SenderFilter c={c} live={live} onDone={load} />}
                  {live && c.paused_at && (
                    <p className="text-xs text-muted">Paused since {fmtDateTime(c.paused_at)}. Nothing new is read; what was read stays citable.</p>
                  )}
                  {live && !c.paused_at && c.failures > 0 && (
                    <p role="alert" className="flex items-center gap-1 text-xs text-correction">
                      <AlertTriangle className="h-3 w-3" aria-hidden />
                      {c.failures} failed {c.failures === 1 ? "attempt" : "attempts"}
                      {c.last_error === "throttled" ? " (the provider asked us to slow down)" : c.last_error === "provider_error" ? " (the provider refused or was unavailable)" : ""}
                      {c.blocked_until ? `; trying again after ${fmtDateTime(c.blocked_until)}` : ""}
                    </p>
                  )}
                  {live && <Controls c={c} onDone={load} />}
                </Card>
              );
            })}
          </ul>
          </>
        )}
      <RequestForm onDone={load} />
      <ForwardingAddresses />
    </div>
  );
}

function ConnectionsSummary({ list }: { list: Connection[] }) {
  const s = summarize(list);
  const parts = [`${s.live} live`, s.paused ? `${s.paused} paused` : "", s.waiting ? `${s.waiting} waiting for approval` : ""].filter(Boolean);
  return (
    <p className="flex flex-wrap items-center gap-2 text-sm text-ink" aria-label="Connections at a glance">
      <span>{plural(list.length, "connection", "connections")}: {parts.join(", ")}.</span>
      {s.attention > 0
        ? <span className="flex items-center gap-1 text-correction"><AlertTriangle className="h-3.5 w-3.5" aria-hidden />{s.attention} {s.attention === 1 ? "needs" : "need"} attention</span>
        : s.live > 0 && <span className="flex items-center gap-1 text-muted"><CheckCircle2 className="h-3.5 w-3.5" aria-hidden />All keeping up</span>}
    </p>
  );
}
