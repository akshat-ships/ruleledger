"use client";

import { Bell, Check, History, Inbox, ShieldAlert, Users } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { useMe } from "@/components/shell/Me";
import { PageColumns } from "@/components/shell/PageColumns";
import { Tabs } from "@/components/ui/Fields";
import { Button, Card, Empty, ErrorNote, PageHeader, Pill, SectionLabel, SkeletonRows } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { fmtDate, fmtDateTime, personLabel } from "@/lib/format";
import type { AcknowledgementReport, Change, MyNotification } from "@/lib/types";

function Seen({ changeId }: { changeId: string }) {
  const [report, setReport] = useState<AcknowledgementReport | null>(null);
  const [failed, setFailed] = useState(false);
  if (failed) return <span className="text-xs text-muted">Not available</span>;
  if (!report) {
    return (
      <button type="button" className="inline-flex items-center gap-1 text-xs text-muted hover:text-ink"
        onClick={() => api<AcknowledgementReport>(`/governance/changes/${encodeURIComponent(changeId)}/acknowledgements`).then(setReport, () => setFailed(true))}>
        <Users className="h-3.5 w-3.5" aria-hidden /> Who has seen this
      </button>
    );
  }
  const share = report.notified ? report.acknowledged / report.notified : 0;
  return (
    <div className="w-full max-w-xs">
      <p className="text-xs text-muted">{report.acknowledged} of {report.notified} have acknowledged this</p>
      <div className="mt-1 h-1.5 rounded-full bg-fill" aria-hidden><div className="h-1.5 rounded-full bg-accent" style={{ width: `${Math.round(share * 100)}%` }} /></div>
      {report.outstanding.length > 0 && <p className="mt-1 font-mono text-[12px] text-muted">Waiting: {report.outstanding.slice(0, 6).join(", ")}{report.outstanding.length > 6 ? "…" : ""}</p>}
      {report.landing && <Landing report={report} />}
    </div>
  );
}

/** More questions per day since the change than before it (and enough to mean something): it may not be clear. */
export function askedMore(l: NonNullable<AcknowledgementReport["landing"]>): boolean {
  return l.questions_since >= 3 && l.questions_since / Math.max(1, l.days_since) > 1.5 * (l.questions_before / l.days);
}

function Landing({ report }: { report: AcknowledgementReport }) {
  const l = report.landing!;
  const notAgain = (report.people ?? []).filter((p) => p.relied_on_it && !p.asked_again_at).map((p) => p.principal_id);
  const more = askedMore(l);
  return (
    <div className="mt-2 space-y-1 border-t border-hairline pt-2 text-xs text-muted">
      {l.relied > 0 && (
        <p>{l.relied} had an answer that relied on the earlier rule; {l.asked_again_count} {l.asked_again_count === 1 ? "has" : "have"} asked again since.
          {notAgain.length > 0 && <span className="font-mono"> Not yet: {notAgain.slice(0, 6).join(", ")}{notAgain.length > 6 ? "…" : ""}</span>}
        </p>
      )}
      <p className={more ? "text-pending" : undefined}>
        Questions answered from this rule: {l.questions_before} in the {l.days} days before, {l.questions_since} in the {Math.max(1, Math.round(l.days_since))} {Math.round(l.days_since) <= 1 ? "day" : "days"} since.
        {more && " More than before: the change may not be clear."}
      </p>
    </div>
  );
}

function ChangeCard({ change, owner, onAcknowledged }: { change: Change; owner: boolean; onAcknowledged: (id: string) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return (
    <Card as="li" className="p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-semibold text-ink">{change.topic}: {change.label}</p>
        <div className="flex flex-wrap gap-1.5">
          {change.risk === "high" && <Pill tone="pending" icon={ShieldAlert}>High risk</Pill>}
          <Pill tone={change.kind === "retired" ? "struck" : "current"}>{change.kind === "new" ? "New rule" : change.kind === "retired" ? "Retired" : "Changed"}</Pill>
        </div>
      </div>
      <div className="mt-3 space-y-1 font-serif text-[17px] leading-relaxed">
        {change.previous_statement && change.kind !== "retired" && <p className="text-muted line-through decoration-correction">{change.previous_statement}</p>}
        {change.previous_hidden && <p className="font-sans text-xs text-muted">The earlier wording is in a document you can&apos;t open.</p>}
        <p className={change.kind === "retired" ? "text-muted line-through decoration-correction" : "text-ink"}>{change.statement}</p>
      </div>
      <p className="mt-2 font-mono text-[12px] text-muted">
        {change.kind === "retired" && change.effective_to
          ? `no longer applies from ${fmtDate(change.effective_to)}`
          : `effective ${fmtDate(change.effective_from)}${change.effective_to ? ` – ${fmtDate(change.effective_to)}` : ""}`} · approved by {personLabel(change.approved_by_name, change.approved_by)} · published {fmtDate(change.published_at)}
      </p>
      <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
        {change.acknowledged_at ? (
          <Pill icon={Check}>Acknowledged {fmtDate(change.acknowledged_at)}</Pill>
        ) : (
          <Button variant={change.risk === "high" ? "primary" : "outline"} busy={busy} onClick={async () => {
            setBusy(true);
            try {
              await api(`/changes/${encodeURIComponent(change.change_id)}/acknowledgement`, { method: "POST", body: {} });
              onAcknowledged(change.change_id);
            } catch (e) {
              setError(e instanceof ApiError ? e.message : "Could not save.");
            } finally {
              setBusy(false);
            }
          }}>Got it</Button>
        )}
        {owner && <Seen changeId={change.change_id} />}
      </div>
      {error && <div className="mt-2"><ErrorNote message={error} /></div>}
    </Card>
  );
}

interface Settings {
  mode: string;
  channel: string;
  following: string[];
  contacts: string[];
}

function Preferences() {
  const [mode, setMode] = useState("immediate");
  const [channel, setChannel] = useState("email");
  const [following, setFollowing] = useState<boolean | null>(null);
  const [contacts, setContacts] = useState<string[] | null>(null);
  const [saved, setSaved] = useState("");
  useEffect(() => {
    api<Settings>("/notification-preferences").then((s) => {
      setMode(s.mode);
      setChannel(s.channel);
      setFollowing(s.following.includes("*"));
      setContacts(s.contacts);
    }, () => setSaved("Could not load your settings"));
  }, []);
  const save = async (next: { mode: string; channel: string }) => {
    setMode(next.mode);
    setChannel(next.channel);
    try {
      await api("/notification-preferences", { method: "PUT", body: next });
      setSaved("Saved");
    } catch {
      setSaved("Could not save");
    }
  };
  return (
    <div className="space-y-5">
      <SectionLabel icon={Bell}>Notifications</SectionLabel>
      <div className="space-y-2 text-sm">
        <Button variant={following ? "outline" : "accent-outline"} disabled={following === null} onClick={async () => {
          const next = !following;
          try {
            await api("/subscriptions", { method: "POST", body: { topic: "*", active: next } });
            setFollowing(next);
          } catch {
            setSaved("Could not save");
          }
        }}>{following ? "Stop following all changes" : "Follow all changes"}</Button>
        <p className="text-xs text-muted">You are always told when a rule an answer of yours relied on changes.</p>
      </div>
      <label className="block text-sm">
        <span className="mb-1 block text-muted">How</span>
        <select value={mode} onChange={(e) => save({ mode: e.target.value, channel })} className="h-9 w-full rounded-md border border-hairline bg-surface px-3">
          <option value="immediate">As they happen</option>
          <option value="daily_digest">One message a day</option>
          <option value="in_app">Only here</option>
        </select>
      </label>
      <label className="block text-sm">
        <span className="mb-1 block text-muted">Where</span>
        <select value={channel} onChange={(e) => save({ mode, channel: e.target.value })} disabled={mode === "in_app"}
          className="h-9 w-full rounded-md border border-hairline bg-surface px-3 disabled:opacity-50">
          <option value="email">E-mail</option>
          <option value="teams">Microsoft Teams</option>
        </select>
      </label>
      {mode !== "in_app" && contacts && !contacts.includes(channel) && (
        <p className="text-xs text-muted">No {channel === "email" ? "e-mail address" : "Teams account"} is on file for you yet, so changes stay here. Ask your process owner to add it.</p>
      )}
      <p className="text-xs text-muted">Messages never contain the rule text, only a link back here. {saved && <span className="text-ink">{saved}.</span>}</p>
    </div>
  );
}

/** What Ruleledger told me, newest first, including recalls of answers that relied on an earlier rule. */
function ForYou() {
  const [items, setItems] = useState<MyNotification[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<{ notifications: MyNotification[] }>("/notifications?limit=100").then((r) => { setError(""); setItems(r.notifications); },
      (e) => setError(e instanceof ApiError ? e.message : "Could not load your notifications."));
  }, []);
  useEffect(load, [load]);
  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!items) return <SkeletonRows rows={3} height="h-16" />;
  if (!items.length) return <Empty icon={Inbox} title="Nothing sent to you yet">Changes to rules you follow, and answers you got that a change affects, appear here.</Empty>;
  return (
    <ul className="space-y-2" aria-label="Your notifications">
      {items.map((n) => (
        <Card as="li" key={n.notification_id} className={n.notification_kind === "recall" ? "border-correction-line p-4" : "p-4"}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm font-semibold text-ink">{n.topic}: {n.label}</p>
            <Pill icon={n.notification_kind === "recall" ? History : Bell}>
              {n.notification_kind === "recall" ? "Affects an answer you got" : n.kind === "retired" ? "Retired" : n.kind === "new" ? "New rule" : "Changed"}
            </Pill>
          </div>
          {n.notification_kind === "recall" && n.your_question && (
            <p className="mt-2 text-sm text-ink">You asked &ldquo;{n.your_question}&rdquo;. The answer relied on the earlier rule; ask again for the current one.</p>
          )}
          <p className="mt-2 font-serif text-[17px] text-ink">{n.statement}</p>
          <p className="mt-2 font-mono text-[12px] text-muted">
            sent {fmtDateTime(n.notified_at)} · {n.delivery === "sent" ? "delivered" : n.delivery === "pending" ? "being delivered" : "shown here only (your notification settings)"}
          </p>
        </Card>
      ))}
    </ul>
  );
}

export function ChangesView() {
  const { me } = useMe();
  const [changes, setChanges] = useState<Change[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<{ changes: Change[] }>("/changes?limit=50").then(
      (r) => {
        setError("");
        setChanges(r.changes);
      },
      (e) => setError(e instanceof ApiError ? e.message : "Could not load changes."),
    );
  }, []);
  useEffect(load, [load]);
  const open = changes?.filter((c) => !c.acknowledged_at).length ?? 0;
  const [tab, setTab] = useState<"all" | "mine">("all");

  const main = (
    <div>
      <PageHeader title="Changes" meta={changes ? <span>{open} to acknowledge</span> : null}>What changed in the rules, and what you still need to acknowledge.</PageHeader>
      <Tabs value={tab} onChange={setTab} tabs={[{ value: "all", label: "All changes" }, { value: "mine", label: "Sent to you" }]} />
      {tab === "mine" ? <ForYou /> : <>
      {error && <ErrorNote message={error} onRetry={load} />}
      {!changes && !error && <SkeletonRows rows={3} height="h-32" />}
      {changes?.length === 0 && <Empty icon={Bell} title="No changes yet">Approved rule changes you can see will appear here.</Empty>}
      {changes && changes.length > 0 && (
        <ul className="space-y-3">
          {changes.map((c) => (
            <ChangeCard key={c.change_id} change={c} owner={me?.role === "owner"}
              onAcknowledged={(id) => setChanges((all) => all?.map((x) => (x.change_id === id ? { ...x, acknowledged_at: new Date().toISOString() } : x)) ?? null)} />
          ))}
        </ul>
      )}
      </>}
    </div>
  );
  return <PageColumns main={main} rail={<Preferences />} railLabel="Notification settings" />;
}
