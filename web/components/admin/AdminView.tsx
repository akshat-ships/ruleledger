"use client";

import { Activity, Archive, Link2, Search, ShieldCheck, ShieldOff, Unlink, UserCheck, Users } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { Directory } from "@/components/admin/Directory";
import { useMe } from "@/components/shell/Me";
import { Select, Tabs, TextInput } from "@/components/ui/Fields";
import { Button, Card, Empty, ErrorNote, PageHeader, Pill, SkeletonRows, Stat, useToast } from "@/components/ui/Primitives";
import { ApiError, WORKSPACE, adminApi } from "@/lib/client";
import { cx, fmtDateTime, personLabel } from "@/lib/format";
import type { AdminAccount, AdminGroups, AdminPerson, AiProcessing, Operations, RetentionPolicy, SourceRetention } from "@/lib/types";

type Tab = "directory" | "people" | "groups" | "retention" | "operations";

const TITLE: Record<Tab, string> = {
  directory: "People, departments and managers, read from Microsoft Entra.",
  people: "Who can sign in, their linked accounts, and suspensions.",
  groups: "Which Microsoft groups give which role in each workspace.",
  retention: "How long questions, notifications, rejected uploads and unused source content are kept.",
  operations: "Queues, failures, the model budget and where AI runs, as counts only.",
};
const ROLE = { employee: "Team member", reviewer: "Reviewer", owner: "Process owner" } as const;
const ACCOUNT: Record<AdminAccount["kind"], string> = { teams: "Teams", slack: "Slack", google: "Google", entra: "Microsoft sign-in", other: "Sign-in" };

const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

/** Organization administrators: people, suspensions, chat accounts, group roles, retention and service health. */
export function AdminView() {
  const { admin } = useMe();
  const [tab, setTab] = useState<Tab>("directory");
  return (
    <main className="w-full min-w-0 px-4 py-6 md:px-8 md:py-7">
      <div className="max-w-[1240px]">
        {!admin ? (
          <Empty icon={ShieldCheck} title="For organization administrators">
            Administrators are added by your Ruleledger operator. Ask them if you need access.
          </Empty>
        ) : (
          <>
            <PageHeader title="Administration">{TITLE[tab]}</PageHeader>
            <Tabs value={tab} onChange={setTab} tabs={[
              { value: "directory", label: "Directory" }, { value: "people", label: "Access" }, { value: "groups", label: "Groups" },
              { value: "retention", label: "Retention" }, { value: "operations", label: "Service health" },
            ]} />
            {tab === "directory" && <Directory />}
            {tab === "people" && <People />}
            {tab === "groups" && <Groups />}
            {tab === "retention" && <Retention />}
            {tab === "operations" && <Health />}
          </>
        )}
      </div>
    </main>
  );
}

/* ---------------------------------------------------------------- people */

function status(p: AdminPerson): { label: string; tone: "neutral" | "ink" | "outline"; dot?: boolean } {
  if (p.suspended) return { label: "Suspended", tone: "ink", dot: true };
  if (!p.active) return { label: "Inactive", tone: "outline" };
  return { label: "Active", tone: "neutral" };
}

function People() {
  const [people, setPeople] = useState<AdminPerson[] | null>(null);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const load = useCallback(() => {
    adminApi<{ people: AdminPerson[] }>("/people").then((r) => { setPeople(r.people); setError(""); }, (e) => setError(message(e, "Could not load people.")));
  }, []);
  useEffect(load, [load]);
  const shown = useMemo(() => (people ?? []).filter((p) => `${p.name ?? ""} ${p.principal_id}`.toLowerCase().includes(filter.trim().toLowerCase())), [people, filter]);
  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!people) return <SkeletonRows rows={5} height="h-12" />;
  const suspended = people.filter((p) => p.suspended).length;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="w-full max-w-xs"><TextInput label="Find a person" value={filter} onChange={setFilter} /></div>
        <p className="font-mono text-[12px] text-muted">{people.length} people · {suspended} suspended</p>
      </div>
      {shown.length === 0 ? (
        <Empty icon={Search} title="No one matches" />
      ) : (
        <Card as="div" className="divide-y divide-hairline">
          {shown.map((p) => (
            <PersonRow key={p.principal_id} person={p} open={open === p.principal_id}
              onToggle={() => setOpen(open === p.principal_id ? null : p.principal_id)} onChanged={load} />
          ))}
        </Card>
      )}
      <p className="text-xs text-muted">
        Suspending someone turns off every sign-in, chat link and workspace membership at once; a sync from Microsoft cannot undo it. Lifting restores
        exactly what was on before. Every action is recorded. Erasing a person or purging a document stays with your operator, because it cannot be undone.
      </p>
    </div>
  );
}

function PersonRow({ person: p, open, onToggle, onChanged }: { person: AdminPerson; open: boolean; onToggle: () => void; onChanged: () => void }) {
  const s = status(p);
  const roles = p.workspaces.filter((w) => w.active);
  const linked = p.accounts.filter((a) => a.active && a.kind !== "other");
  return (
    <div>
      <button type="button" onClick={onToggle} aria-expanded={open} aria-label={`Person ${personLabel(p.name, p.principal_id)}`}
        className="flex w-full flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 text-left hover:bg-fill/60">
        <span className="min-w-[10rem] flex-1"><span className="block font-medium text-ink">{personLabel(p.name, p.principal_id)}</span>{p.name && <span className="block font-mono text-[12px] text-muted">{p.principal_id}</span>}</span>
        <span className="flex flex-wrap gap-1.5">
          <Pill tone={s.tone} dot={s.dot}>{s.label}</Pill>
          {p.admin && <Pill tone="outline" icon={ShieldCheck}>Administrator</Pill>}
          {p.provisioned && <Pill tone="outline">From Microsoft</Pill>}
        </span>
        <span className="w-full text-xs text-muted sm:w-auto sm:min-w-[12rem]">
          {roles.length ? roles.map((w) => `${ROLE[w.role]} in ${w.workspace_name ?? w.workspace_id}`).join(" · ") : "No workspace"}
        </span>
        <span className="w-full text-xs text-muted sm:w-auto sm:min-w-[8rem] sm:text-right">
          {linked.length ? [...new Set(linked.map((a) => ACCOUNT[a.kind]))].join(", ") : "No linked accounts"}
        </span>
      </button>
      {open && <PersonPanel person={p} onChanged={onChanged} />}
    </div>
  );
}

function PersonPanel({ person: p, onChanged }: { person: AdminPerson; onChanged: () => void }) {
  const toast = useToast();
  const [reason, setReason] = useState("");
  const [reference, setReference] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const act = async (run: () => Promise<unknown>, done: string) => {
    setBusy(true);
    setError("");
    try {
      await run();
      toast(done);
      setReason("");
      setReference("");
      onChanged();
    } catch (e) {
      setError(message(e, "That did not go through."));
    } finally {
      setBusy(false);
    }
  };
  const id = encodeURIComponent(p.principal_id);
  return (
    <div className="grid gap-4 border-t border-hairline bg-canvas/40 px-4 py-4 md:grid-cols-2">
      <section aria-label="Access" className="space-y-3">
        <h3 className="text-sm font-semibold text-ink">{p.suspended ? "Suspended" : "Suspend access"}</h3>
        {p.suspended && (
          <p className="text-sm text-muted">
            Since {fmtDateTime(p.suspended_at)}. Reason: <span className="text-ink">{p.suspension_reason}</span>
          </p>
        )}
        {p.admin && !p.suspended ? (
          <p className="text-sm text-muted">Administrators are suspended by your operator.</p>
        ) : (
          <>
            <TextInput label="Reason (recorded)" value={reason} onChange={setReason} required maxLength={500} />
            {!p.suspended && <TextInput label="Ticket or incident reference" value={reference} onChange={setReference} maxLength={100} />}
            {error && <ErrorNote message={error} />}
            {p.suspended ? (
              <Button variant="primary" icon={UserCheck} busy={busy} disabled={reason.trim().length < 3}
                onClick={() => act(() => adminApi(`/people/${id}/suspension/lift`, { method: "POST", body: { reason: reason.trim() } }), "Suspension lifted")}>
                Lift suspension
              </Button>
            ) : (
              <Button variant="danger" icon={ShieldOff} busy={busy} disabled={reason.trim().length < 3}
                onClick={() => act(() => adminApi(`/people/${id}/suspension`, { method: "POST",
                  body: { reason: reason.trim(), reference: reference.trim() || null } }), `${personLabel(p.name, p.principal_id)} suspended`)}>
                Suspend now
              </Button>
            )}
          </>
        )}
      </section>
      <ChatAccounts person={p} onChanged={onChanged} />
    </div>
  );
}

function ChatAccounts({ person: p, onChanged }: { person: AdminPerson; onChanged: () => void }) {
  const toast = useToast();
  const [kind, setKind] = useState<"teams" | "slack" | "google">("teams");
  const [account, setAccount] = useState("");
  const [team, setTeam] = useState("");
  const [replace, setReplace] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const chat = p.accounts.filter((a) => a.active && (a.kind === "teams" || a.kind === "slack" || a.kind === "google"));
  const send = async (body: Record<string, unknown>, done: string) => {
    setBusy(true);
    setError("");
    try {
      await adminApi("/accounts", { method: "POST", body: { workspace_id: WORKSPACE, ...body } });
      toast(done);
      setAccount("");
      setReplace(false);
      onChanged();
    } catch (e) {
      setError(message(e, "That did not go through."));
    } finally {
      setBusy(false);
    }
  };
  const ready = account.trim() && (kind === "teams" || team.trim()) && !p.suspended;
  return (
    <section aria-label="Linked accounts" className="space-y-3">
      <h3 className="text-sm font-semibold text-ink">Linked accounts</h3>
      <p className="text-xs text-muted">A linked Teams or Slack account can ask and act as this person in that app; a linked Google account lets this person read what comes in from Google Drive and Gmail. People added from Microsoft are linked to Teams automatically.</p>
      {chat.length > 0 && (
        <ul className="space-y-1.5">
          {chat.map((a) => (
            <li key={`${a.kind}:${a.scope}:${a.subject}`} className="flex items-center justify-between gap-2 rounded-md bg-fill px-3 py-2 text-sm">
              <span><span className="text-ink">{ACCOUNT[a.kind]}</span> <span className="font-mono text-[12px] text-muted">{a.subject}</span></span>
              <Button variant="ghost" icon={Unlink} disabled={busy} aria-label={`Unlink ${ACCOUNT[a.kind]} ${a.subject}`}
                onClick={() => send({ kind: a.kind, account: a.subject, slack_team: a.kind === "slack" ? a.scope : null, active: false }, "Account unlinked")}>
                Unlink
              </Button>
            </li>
          ))}
        </ul>
      )}
      {p.suspended ? (
        <p className="text-sm text-muted">Lift the suspension before linking accounts.</p>
      ) : (
        <div className="space-y-3">
          <Select label="Link an account" value={kind} onChange={(v) => setKind(v as "teams" | "slack" | "google")}
            options={[{ value: "teams", label: "Microsoft Teams" }, { value: "slack", label: "Slack" }, { value: "google", label: "Google Workspace" }]} />
          {kind === "slack" && <TextInput label="Slack workspace ID (starts with T)" value={team} onChange={setTeam} maxLength={40} />}
          <TextInput label={kind === "teams" ? "Microsoft object ID" : kind === "slack" ? "Slack member ID (starts with U or W)" : "Google account ID (digits)"} value={account} onChange={setAccount} maxLength={200} />
          <label className="flex items-center gap-2 text-sm text-muted">
            <input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} />
            Move it here if it is linked to someone else
          </label>
          {error && <ErrorNote message={error} />}
          <Button variant="outline" icon={Link2} busy={busy} disabled={!ready}
            onClick={() => send({ kind, principal_id: p.principal_id, account: account.trim(), slack_team: kind === "slack" ? team.trim() : null, replace },
              "Account linked")}>
            Link account
          </Button>
        </div>
      )}
    </section>
  );
}

/* ---------------------------------------------------------------- groups */

function Groups() {
  const [data, setData] = useState<AdminGroups | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    adminApi<AdminGroups>("/groups").then((d) => { setData(d); setError(""); }, (e) => setError(message(e, "Could not load groups.")));
  }, []);
  useEffect(load, [load]);
  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!data) return <SkeletonRows rows={3} height="h-16" />;
  if (data.groups.length === 0) {
    return (
      <Empty icon={Users} title="No groups from Microsoft yet">
        Assign groups to the Ruleledger app in Microsoft Entra; they appear here after the next provisioning cycle.
      </Empty>
    );
  }
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted">Members of a mapped group get that role in the workspace. If someone is in several groups, the highest role applies. Changes apply at once.</p>
      <Card as="div" className="divide-y divide-hairline">
        {data.groups.map((g) => <GroupRow key={g.group_id} group={g} workspaces={data.workspaces} names={data.workspace_names ?? {}} onChanged={load} />)}
      </Card>
    </div>
  );
}

function GroupRow({ group: g, workspaces, names, onChanged }: { group: AdminGroups["groups"][number]; workspaces: string[]; names: Record<string, string>; onChanged: () => void }) {
  const toast = useToast();
  const [workspace, setWorkspace] = useState(workspaces.includes(WORKSPACE) ? WORKSPACE : workspaces[0] ?? "");
  const current = g.mappings.find((m) => m.workspace_id === workspace)?.role ?? "";
  const [edits, setEdits] = useState<Record<string, string>>({});
  const role = edits[workspace] ?? current;
  const setRole = (r: string) => setEdits({ ...edits, [workspace]: r });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      await adminApi("/groups/role", { method: "PUT", body: { workspace_id: workspace, group: g.name, role: role || null } });
      toast(role ? `${g.name}: ${ROLE[role as keyof typeof ROLE]} in ${workspace}` : `${g.name} no longer gives a role in ${workspace}`);
      setEdits({});
      onChanged();
    } catch (e) {
      setError(message(e, "That did not go through."));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="flex flex-wrap items-end gap-3 px-4 py-3" aria-label={`Group ${g.name}`}>
      <div className="min-w-[12rem] flex-1">
        <p className="font-medium text-ink">{g.name}</p>
        <p className="text-xs text-muted">
          {g.members} {g.members === 1 ? "member" : "members"}
          {g.mappings.length > 0 && " · " + g.mappings.map((m) => `${ROLE[m.role]} in ${names[m.workspace_id] ?? m.workspace_id}`).join(" · ")}
        </p>
      </div>
      {workspaces.length > 1 && (
        <div className="w-40"><Select label="Workspace" value={workspace} onChange={setWorkspace} options={workspaces.map((w) => ({ value: w, label: names[w] ?? w }))} /></div>
      )}
      <div className="w-44">
        <Select label="Role" value={role} onChange={setRole} placeholder="No role"
          options={(Object.keys(ROLE) as (keyof typeof ROLE)[]).map((r) => ({ value: r, label: ROLE[r] }))} />
      </div>
      <Button variant="outline" busy={busy} disabled={role === current || (!role && !current)} onClick={save}>Save</Button>
      {error && <div className="w-full"><ErrorNote message={error} /></div>}
    </div>
  );
}

/* ---------------------------------------------------------------- retention */

const KEEP = [
  { key: "answer_days", label: "Questions and answers", min: 30 },
  { key: "notification_days", label: "Notifications sent", min: 30 },
  { key: "rejected_upload_days", label: "Rejected uploads", min: 7 },
] as const;

function Retention() {
  const toast = useToast();
  const [policy, setPolicy] = useState<RetentionPolicy | null | undefined>(undefined);
  const [values, setValues] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const fill = (p: RetentionPolicy | null) => {
    setPolicy(p);
    setValues(Object.fromEntries(KEEP.map(({ key }) => [key, p ? String(p[key]) : ""])));
  };
  const load = useCallback(() => {
    adminApi<{ retention: RetentionPolicy | null }>("/retention").then((r) => { fill(r.retention); setError(""); },
      (e) => setError(message(e, "Could not load retention.")));
  }, []);
  useEffect(load, [load]);
  if (policy === undefined && !error) return <SkeletonRows rows={3} height="h-12" />;
  const numbers = KEEP.map(({ key, min }) => {
    const n = Number(values[key]);
    return Number.isInteger(n) && n >= min && n <= 3650 ? n : null;
  });
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const body = Object.fromEntries(KEEP.map(({ key }, i) => [key, numbers[i]]));
      fill((await adminApi<{ retention: RetentionPolicy }>("/retention", { method: "PUT", body })).retention);
      toast("Retention saved");
    } catch (e) {
      setError(message(e, "That did not go through."));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="space-y-4">
      <Card className="space-y-4 p-4" aria-label="Retention periods">
        <div className="grid gap-4 sm:grid-cols-3">
          {KEEP.map(({ key, label, min }) => (
            <TextInput key={key} label={`${label} (days, ${min}–3650)`} type="number" min={min} max={3650} value={values[key] ?? ""}
              onChange={(v) => setValues({ ...values, [key]: v })} required />
          ))}
        </div>
        {error && <ErrorNote message={error} />}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="font-mono text-[12px] text-muted">
            {policy ? `Set by ${personLabel(policy.set_by_name, policy.set_by)} · ${fmtDateTime(policy.set_at)}` : "Not set: nothing is removed automatically"}
          </p>
          <Button variant="primary" icon={Archive} busy={busy} disabled={numbers.some((n) => n === null)} onClick={save}>Save</Button>
        </div>
      </Card>
      <p className="text-xs text-muted">
        Older items are removed when your operator&apos;s scheduled retention job runs. Published rules, their sources and the audit log are never removed by retention.
      </p>
      <PerSource />
    </div>
  );
}

const UNUSED: { value: string; label: string }[] = [
  { value: "", label: "Keep everything" },
  ...[30, 90, 180, 365, 730].map((d) => ({ value: String(d), label: d < 365 ? `Remove after ${d} days` : `Remove after ${d / 365} year${d > 365 ? "s" : ""}` })),
];
const daysLabel = (d: number) => (d % 365 === 0 ? `${d / 365} year${d > 365 ? "s" : ""}` : `${d} days`);

function SourceRow({ s, onSaved }: { s: SourceRetention; onSaved: (all: SourceRetention[]) => void }) {
  const toast = useToast();
  const current = s.unused_days === null ? "" : String(s.unused_days);
  const [value, setValue] = useState(current);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const next = value === "" ? null : Number(value);
  // Removing sooner than before deletes content at the next run that would otherwise have stayed: ask first.
  const sooner = next !== null && (s.unused_days === null || next < s.unused_days);
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const r = await adminApi<{ sources: SourceRetention[] }>(`/retention/sources/${s.kind}/${encodeURIComponent(s.target_id)}`,
        { method: "PUT", body: { unused_days: next } });
      setConfirming(false);
      onSaved(r.sources);
      toast(next === null ? `${s.label}: keeping everything` : `${s.label}: unused content removed after ${daysLabel(next)}`);
    } catch (e) {
      setError(message(e, "That did not go through."));
    } finally {
      setBusy(false);
    }
  };
  return (
    <li className="space-y-3 border-b border-hairline px-4 py-3 last:border-0">
      <div className="flex flex-wrap items-end gap-3">
        <div className="min-w-[12rem] flex-1">
          <p className="text-sm font-medium text-ink">{s.label}{!s.active && <span className="font-normal text-muted"> (no longer connected)</span>}</p>
          <p className="text-xs text-muted">{s.source_kind} · {s.workspace_name ?? s.workspace_id}
            {s.set_at && ` · set by ${personLabel(s.set_by_name, s.set_by)}, ${fmtDateTime(s.set_at)}`}</p>
        </div>
        <div className="w-56"><Select label="Unused content" value={value} onChange={(v) => { setValue(v); setConfirming(false); }} options={UNUSED} /></div>
        <Button variant="outline" busy={busy} disabled={value === current} onClick={() => (sooner ? setConfirming(true) : save())}>Save</Button>
      </div>
      {confirming && next !== null && (
        <div role="alert" className="space-y-2 rounded-md bg-correction-tint p-3 text-sm text-ink">
          <p>At the next retention run, anything that came in through {s.label} more than {daysLabel(next)} ago and isn&apos;t part of a rule is
            permanently removed: the original, its text and anything read from it. This can&apos;t be undone.</p>
          <div className="flex flex-wrap gap-2">
            <Button variant="primary" busy={busy} onClick={save}>Remove after {daysLabel(next)}</Button>
            <Button variant="outline" onClick={() => { setConfirming(false); setValue(current); }}>Cancel</Button>
          </div>
        </div>
      )}
      {error && <ErrorNote message={error} />}
    </li>
  );
}

/** Per connection and forwarding address: remove what never became part of a rule after a period (M55). */
function PerSource() {
  const [sources, setSources] = useState<SourceRetention[] | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    adminApi<{ sources: SourceRetention[] }>("/retention/sources").then((r) => { setSources(r.sources); setError(""); },
      (e) => setError(message(e, "Could not load sources.")));
  }, []);
  useEffect(load, [load]);
  return (
    <section className="space-y-3 pt-4" aria-labelledby="per-source">
      <div>
        <h2 id="per-source" className="text-[15px] font-semibold text-ink">Content that never became part of a rule</h2>
        <p className="mt-1 text-sm text-muted">
          Chatter, notices and threads that changed nothing pile up. For each source you can have them removed after a while. Anything a rule relies on,
          a proposed change uses, or the process owner hasn&apos;t looked at yet is always kept. Each removal leaves a record of what was removed and why.
        </p>
      </div>
      {error && <ErrorNote message={error} onRetry={load} />}
      {!sources && !error && <SkeletonRows rows={2} height="h-16" />}
      {sources && sources.length === 0 && <p className="text-sm text-muted">No connections or forwarding addresses yet.</p>}
      {sources && sources.length > 0 && (
        <Card>
          <ul aria-label="Retention per source">
            {sources.map((s) => <SourceRow key={`${s.kind}:${s.target_id}:${s.unused_days ?? ""}`} s={s} onSaved={setSources} />)}
          </ul>
        </Card>
      )}
    </section>
  );
}

/* ---------------------------------------------------------------- service health */

const HEALTH: { key: string; label: string; hint?: string; seconds?: boolean; ratio?: boolean; bad?: boolean }[] = [
  { key: "answers_queued", label: "Questions waiting" },
  { key: "answers_oldest_queued_seconds", label: "Oldest waiting", seconds: true },
  { key: "answers_1h", label: "Questions, last hour" },
  { key: "answers_failed_1h", label: "Questions failed, last hour", bad: true },
  { key: "ingestion_backlog", label: "Documents to read" },
  { key: "ingestion_failed", label: "Documents that failed", bad: true },
  { key: "extraction_backlog", label: "Documents to extract" },
  { key: "extraction_failed", label: "Extractions that failed", bad: true },
  { key: "index_backlog", label: "Rules not yet searchable" },
  { key: "notifications_pending", label: "Notifications to send" },
  { key: "teams_replies_failed_1h", label: "Teams replies failed, last hour", bad: true },
  { key: "model_calls_1h", label: "AI calls, last hour" },
  { key: "model_calls_uncertain_1h", label: "AI calls that failed, last hour", bad: true },
  { key: "budget_used_ratio", label: "Model budget used this month", ratio: true },
];

function show(value: number | null | undefined, item: (typeof HEALTH)[number]): string {
  if (value === null || value === undefined) return "—";
  if (item.ratio) return `${Math.round(value * 100)}%`;
  if (item.seconds) return value < 90 ? `${Math.round(value)}s` : value < 5400 ? `${Math.round(value / 60)} min` : `${Math.round(value / 3600)} h`;
  return value.toLocaleString("en-IN");
}

function Health() {
  const [ops, setOps] = useState<Operations | null>(null);
  const [at, setAt] = useState("");
  const [error, setError] = useState("");
  const load = useCallback(() => {
    adminApi<{ operations: Operations }>("/operations").then((r) => {
      setError("");
      setOps(r.operations);
      setAt(new Date().toISOString());
    }, (e) => setError(message(e, "Could not load service health.")));
  }, []);
  useEffect(load, [load]);
  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!ops) return <SkeletonRows rows={3} height="h-20" />;
  const failing = HEALTH.filter((h) => h.bad && (ops[h.key] ?? 0) > 0);
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className={cx("text-sm", failing.length ? "text-ink" : "text-muted")}>
          {failing.length ? `Needs a look: ${failing.map((h) => h.label.replace(/^[A-Z](?=[a-z])/, (c) => c.toLowerCase())).join("; ")}.` : "Nothing is failing."}
        </p>
        <div className="flex items-center gap-3">
          <span className="font-mono text-[12px] text-muted">Checked {fmtDateTime(at)}</span>
          <Button variant="outline" icon={Activity} onClick={load}>Refresh</Button>
        </div>
      </div>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">
        {HEALTH.map((h) => <Stat key={h.key} label={h.label} value={show(ops[h.key], h)} />)}
      </div>
      <WhereAiRuns />
      <p className="text-xs text-muted">Counts only; no questions, documents or rule text are shown here.</p>
    </div>
  );
}

const STAGE: Record<AiProcessing["models"][number]["stage"], string> = {
  extract: "Finding rules in documents", generate: "Writing answers", verify: "Checking answers", rerank: "Ranking sources", embedding: "Search index",
};
const STAGE_ORDER = Object.keys(STAGE) as AiProcessing["models"][number]["stage"][];

/** What actually ran, from metered calls: after a provider switch both show until the older one ages out (ADR-127). */
function WhereAiRuns() {
  const [data, setData] = useState<AiProcessing | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    adminApi<{ ai_processing: AiProcessing }>("/ai-processing").then((r) => { setData(r.ai_processing); setError(""); },
      (e) => setError(message(e, "Could not load where AI runs.")));
  }, []);
  useEffect(load, [load]);
  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!data) return <SkeletonRows rows={2} height="h-10" />;
  const places = [...new Set(data.models.map((m) => m.location ?? "Unknown"))];
  const rows = [...data.models].sort((a, b) => STAGE_ORDER.indexOf(a.stage) - STAGE_ORDER.indexOf(b.stage));
  return (
    <section aria-labelledby="where-ai-runs" className="space-y-2 pt-2">
      <h2 id="where-ai-runs" className="text-[15px] font-semibold text-ink">Where AI runs</h2>
      {rows.length === 0 ? (
        <p className="text-sm text-muted">No AI calls in the last {data.days} days.</p>
      ) : (
        <>
          <p className="text-sm text-muted">
            In the last {data.days} days, text was processed in {places.join(" and ")}. Identifiers are masked before any text is sent.
          </p>
          <Card as="div" className="overflow-x-auto">
            <table className="w-full min-w-[36rem] text-left text-sm">
              <caption className="sr-only">AI steps, the model each used, its provider and where it was processed</caption>
              <thead className="text-xs text-muted">
                <tr className="border-b border-hairline">
                  <th scope="col" className="px-4 py-2 font-medium">Step</th><th scope="col" className="px-4 py-2 font-medium">Model</th>
                  <th scope="col" className="px-4 py-2 font-medium">Provider</th><th scope="col" className="px-4 py-2 font-medium">Processed in</th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">Calls</th><th scope="col" className="px-4 py-2 font-medium">Last used</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-hairline">
                {rows.map((m) => (
                  <tr key={`${m.stage}:${m.model_id}`}>
                    <td className="px-4 py-2 text-ink">{STAGE[m.stage]}</td>
                    <td className="px-4 py-2 font-mono text-[12px] text-ink">{m.model_id}</td>
                    <td className="px-4 py-2 text-ink">{m.provider ?? "Unknown"}</td>
                    <td className="px-4 py-2 text-ink">{m.location ?? "Unknown"}</td>
                    <td className="px-4 py-2 text-right tabular-nums text-ink">{m.calls.toLocaleString("en-IN")}{m.failed > 0 && <span className="text-muted"> ({m.failed} failed)</span>}</td>
                    <td className="px-4 py-2 text-muted">{fmtDateTime(m.last_used_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        </>
      )}
    </section>
  );
}
