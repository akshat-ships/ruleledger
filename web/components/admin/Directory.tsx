"use client";

import { AlertTriangle, Building2, CheckCircle2, Plug, RefreshCw, Search, UsersRound, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { Select } from "@/components/ui/Fields";
import { Button, Card, Empty, ErrorNote, Pill, SkeletonRows, Stat, useToast } from "@/components/ui/Primitives";
import { ApiError, adminApi } from "@/lib/client";
import { cx, fmtDateTime } from "@/lib/format";
import type { DirectoryPerson, DirectoryStatus } from "@/lib/types";

const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);
const PAGE = 50;

/** People from Microsoft: who, which department, who they report to. Entra is the only place any of it is changed. */
export function Directory() {
  const toast = useToast();
  const [status, setStatus] = useState<DirectoryStatus | null>(null);
  const [error, setError] = useState("");
  const [syncing, setSyncing] = useState(false);
  const [syncError, setSyncError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const load = useCallback(() => {
    adminApi<DirectoryStatus>("/directory").then((s) => { setStatus(s); setError(""); }, (e) => setError(message(e, "Could not load the directory.")));
  }, []);
  useEffect(load, [load]);

  const sync = async () => {
    setSyncing(true);
    setSyncError("");
    try {
      const r = await adminApi<{ added: number; updated: number; retired: number }>("/directory/sync", { method: "POST", body: {} });
      toast(`Synced: ${r.added} added, ${r.updated} updated, ${r.retired} removed`);
      setRefresh((n) => n + 1);
    } catch (e) {
      setSyncError(e instanceof ApiError && e.detail ? e.detail : message(e, "The sync did not finish."));
    } finally {
      setSyncing(false);
      load();
    }
  };

  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!status) return <SkeletonRows rows={4} height="h-14" />;
  const last = status.runs[0];
  return (
    <div className="space-y-6">
      <Card className="flex flex-wrap items-center gap-4 p-5">
        <span className={cx("flex h-10 w-10 shrink-0 items-center justify-center rounded-full",
          !last ? "bg-fill text-muted" : last.status === "failed" ? "bg-correction-tint text-correction" : "bg-ok-tint text-ok")}>
          {!status.configured ? <Plug className="h-5 w-5" aria-hidden /> : !last ? <RefreshCw className="h-5 w-5" aria-hidden />
            : last.status === "failed" ? <AlertTriangle className="h-5 w-5" aria-hidden /> : <CheckCircle2 className="h-5 w-5" aria-hidden />}
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-[15px] font-semibold text-ink">
            {!status.configured ? "Not connected to Microsoft yet" : !last ? "Not synced yet" : last.status === "failed" ? "The last sync failed" : "In step with Microsoft"}
          </p>
          <p className="text-[13px] text-muted">
            {!status.configured
              ? "People, departments and managers come from Microsoft Entra. Your operator connects it once; see the setup guide."
              : last
                ? `${last.status === "running" ? "Started" : last.status === "failed" ? "Last tried" : "Last synced"} ${fmtDateTime(last.finished_at ?? last.started_at)}${last.trigger === "schedule" ? ", automatically" : ""}. ${last.error ?? `${last.users_seen} people read.`}`
                : "Run the first sync to bring people in."}
          </p>
        </div>
        {status.configured && <Button variant="primary" icon={RefreshCw} busy={syncing} onClick={sync}>Sync now</Button>}
      </Card>
      {syncError && syncError !== last?.error && <ErrorNote message={syncError} />}

      {status.people > 0 && (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <Stat label="People" value={status.active} hint={status.people > status.active ? `${status.people - status.active} turned off in Microsoft` : "all active"} />
            <Stat label="Without a department" value={status.health.no_department} />
            <Stat label="Without a manager" value={status.health.no_manager} />
            <Stat label="Without an email" value={status.health.no_email} />
          </div>
          {(status.health.no_department > 0 || status.health.no_manager > 0) && (
            <p className="flex items-start gap-2 rounded-lg bg-pending-tint px-4 py-3 text-[13px] text-ink">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-pending" aria-hidden />
              Reviewers and approval chains are chosen by department and manager. Fill these in Microsoft Entra (each person&apos;s
              Properties, Job information); the next sync picks them up.
            </p>
          )}
        </>
      )}

      {status.departments.length > 0 && (
        <section aria-label="Departments">
          <h2 className="mb-3 flex items-center gap-2 text-[15px] font-semibold text-ink"><Building2 className="h-4 w-4 text-muted" aria-hidden /> Departments</h2>
          <div className="flex flex-wrap gap-2">
            {status.departments.map((d) => (
              <span key={d.name} className="inline-flex items-center gap-2 rounded-full bg-surface px-3 py-1 text-[13px] shadow-card dark:border dark:border-hairline">
                {d.name}<span className="font-mono text-[12px] text-muted">{d.people}</span>
              </span>
            ))}
          </div>
        </section>
      )}

      {status.people > 0 && <PeopleList departments={status.departments.map((d) => d.name)} refresh={refresh} />}
      {status.configured && <GroupsFromMicrosoft groups={status.groups} onChange={load} />}
    </div>
  );
}

function PeopleList({ departments, refresh }: { departments: string[]; refresh: number }) {
  const [text, setText] = useState("");
  const [department, setDepartment] = useState("all");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<{ total: number; people: DirectoryPerson[] } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const params = new URLSearchParams({ offset: String(offset) });
    if (text.trim()) params.set("q", text.trim());
    if (department !== "all") params.set("department", department === "none" ? "" : department);
    const id = window.setTimeout(() => {
      adminApi<{ total: number; people: DirectoryPerson[] }>(`/directory/people?${params}`).then((r) => { setPage(r); setError(""); },
        (e) => setError(message(e, "Could not load people.")));
    }, 250);
    return () => window.clearTimeout(id);
  }, [text, department, offset, refresh]);
  return (
    <section aria-label="People" className="space-y-3">
      <div className="flex flex-wrap items-end gap-3">
        <label className="block min-w-[14rem] flex-1 text-sm">
          <span className="mb-1 block font-medium text-ink">Find a person</span>
          <span className="flex h-9 items-center gap-2 rounded-md border border-hairline bg-surface px-3 focus-within:border-accent">
            <Search className="h-4 w-4 text-muted" aria-hidden />
            <input value={text} onChange={(e) => { setText(e.target.value); setOffset(0); }} maxLength={100} placeholder="Name, email or job title"
              className="w-full bg-transparent text-sm text-ink outline-none placeholder:text-muted" />
          </span>
        </label>
        <div className="w-56">
          <Select label="Department" value={department} onChange={(v) => { setDepartment(v); setOffset(0); }}
            options={[{ value: "all", label: "All departments" }, { value: "none", label: "No department" }, ...departments.map((d) => ({ value: d, label: d }))]} />
        </div>
      </div>
      {error && <ErrorNote message={error} />}
      {!page ? <SkeletonRows rows={5} height="h-10" /> : page.people.length === 0 ? (
        <Empty icon={UsersRound} title="Nobody matches">Try another name or department.</Empty>
      ) : (
        <Card className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-left text-[13px]">
            <thead className="text-[12px] text-muted">
              <tr className="border-b border-hairline">
                <th scope="col" className="px-4 py-2.5 font-semibold">Name</th>
                <th scope="col" className="px-4 py-2.5 font-semibold">Department</th>
                <th scope="col" className="px-4 py-2.5 font-semibold">Job title</th>
                <th scope="col" className="px-4 py-2.5 font-semibold">Manager</th>
                <th scope="col" className="px-4 py-2.5 font-semibold">Status</th>
              </tr>
            </thead>
            <tbody>
              {page.people.map((p) => (
                <tr key={p.principal_id} className="border-b border-hairline last:border-0">
                  <td className="px-4 py-2.5"><span className="block font-medium text-ink">{p.name}</span><span className="text-[12px] text-muted">{p.email ?? "No email"}</span></td>
                  <td className="px-4 py-2.5">{p.department ?? <span className="text-muted">None</span>}</td>
                  <td className="px-4 py-2.5">{p.job_title ?? <span className="text-muted">None</span>}</td>
                  <td className="px-4 py-2.5">{p.manager ?? <span className="text-muted">None</span>}</td>
                  <td className="px-4 py-2.5">{p.active ? <Pill tone="ok">Active</Pill> : <Pill tone="outline">Turned off</Pill>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
      {page && page.total > PAGE && (
        <div className="flex items-center justify-between text-[13px] text-muted">
          <span>{offset + 1} to {Math.min(offset + PAGE, page.total)} of {page.total}</span>
          <span className="flex gap-2">
            <Button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</Button>
            <Button disabled={offset + PAGE >= page.total} onClick={() => setOffset(offset + PAGE)}>Next</Button>
          </span>
        </div>
      )}
    </section>
  );
}

function GroupsFromMicrosoft({ groups, onChange }: { groups: DirectoryStatus["groups"]; onChange: () => void }) {
  const toast = useToast();
  const [text, setText] = useState("");
  const [found, setFound] = useState<{ id: string; name: string; description: string | null }[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const search = async () => {
    if (!text.trim()) return;
    setError("");
    try {
      setFound((await adminApi<{ groups: { id: string; name: string; description: string | null }[] }>(`/directory/groups/search?q=${encodeURIComponent(text.trim())}`)).groups);
    } catch (e) {
      setError(message(e, "Could not search Microsoft."));
    }
  };
  const set = async (id: string, name: string, active: boolean) => {
    setBusy(id);
    try {
      await adminApi("/directory/groups", { method: "PUT", body: { entra_group_id: id, name, active } });
      toast(active ? `${name} will be read on every sync. Run a sync to bring its members in.` : `${name} is no longer read`);
      onChange();
    } catch (e) {
      setError(message(e, "Could not change the group."));
    } finally {
      setBusy("");
    }
  };
  const chosen = new Set(groups.map((g) => g.entra_group_id));
  return (
    <section aria-label="Groups from Microsoft" className="space-y-3">
      <div>
        <h2 className="text-[15px] font-semibold text-ink">Groups from Microsoft</h2>
        <p className="mt-1 max-w-[70ch] text-[13px] text-muted">
          Bring in the Entra groups that decide who is a team member, reviewer or process owner. Their members are read on every sync;
          give each group its role under Groups.
        </p>
      </div>
      {groups.length > 0 && (
        <ul className="space-y-2">
          {groups.map((g) => (
            <li key={g.entra_group_id} className="flex flex-wrap items-center gap-3 rounded-lg bg-surface px-4 py-3 shadow-card dark:border dark:border-hairline">
              <span className="min-w-0 flex-1"><span className="block text-[14px] font-medium text-ink">{g.name}</span>
                <span className="text-[12px] text-muted">{g.synced_as ? `${g.members} members` : "Not synced yet"}</span></span>
              <Button variant="ghost" icon={X} busy={busy === g.entra_group_id} onClick={() => set(g.entra_group_id, g.name, false)}>Stop reading</Button>
            </li>
          ))}
        </ul>
      )}
      <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); search(); }}>
        <label className="block min-w-[14rem] flex-1 text-sm">
          <span className="mb-1 block font-medium text-ink">Find a group in Microsoft</span>
          <input value={text} onChange={(e) => setText(e.target.value)} maxLength={100} placeholder="Start of the group's name"
            className="h-9 w-full rounded-md border border-hairline bg-surface px-3 text-sm text-ink outline-none placeholder:text-muted focus:border-accent" />
        </label>
        <Button type="submit" icon={Search}>Search</Button>
      </form>
      {error && <ErrorNote message={error} />}
      {found && (found.length === 0 ? <p className="text-[13px] text-muted">No group name starts with that.</p> : (
        <ul className="space-y-1.5">
          {found.map((g) => (
            <li key={g.id} className="flex flex-wrap items-center gap-3 rounded-md border border-hairline px-3 py-2">
              <span className="min-w-0 flex-1"><span className="block text-[14px] text-ink">{g.name}</span>
                {g.description && <span className="block truncate text-[12px] text-muted">{g.description}</span>}</span>
              {chosen.has(g.id) ? <Pill tone="ok">Brought in</Pill> : <Button busy={busy === g.id} onClick={() => set(g.id, g.name, true)}>Bring in</Button>}
            </li>
          ))}
        </ul>
      ))}
    </section>
  );
}
