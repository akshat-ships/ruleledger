"use client";

import { Lightbulb, Shield, Tags, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { ApprovalChains } from "@/components/setup/ApprovalChains";
import { AuditLog } from "@/components/setup/AuditLog";
import { ClientApprovers } from "@/components/setup/ClientApprovers";
import { useMe } from "@/components/shell/Me";
import { Select, Tabs, TextArea, TextInput } from "@/components/ui/Fields";
import { Button, Card, Empty, ErrorNote, PageHeader, Pill, SkeletonRows, useToast } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { personLabel } from "@/lib/format";
import type { Applicability, Entity, Setup, SetupTopic, Suggestion } from "@/lib/types";

const ROLE_NAME = { employee: "Team member", reviewer: "Reviewer", owner: "Process owner" } as const;

const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

export function scopeText(a: Applicability | Record<string, string>): string {
  if (a === "*") return "whole topic";
  const parts = Object.entries(a);
  return parts.length ? parts.map(([k, v]) => `${k}: ${v}`).join(", ") : "general rule only";
}

/** Runs a change, reports failure inline, and reloads on success. */
function useSave(reload: () => void) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const save = async (fn: () => Promise<unknown>, done?: string) => {
    setBusy(true);
    setError("");
    try {
      await fn();
      if (done) toast(done);
      reload();
      return true;
    } catch (e) {
      setError(message(e, "Could not save."));
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { error, busy, save };
}

/* ---------------------------------------------------------------- topics: risk and owners */

function TopicRow({ topic, people, reload }: { topic: SetupTopic; people: Setup["members"]; reload: () => void }) {
  const [open, setOpen] = useState(false);
  const [risk, setRisk] = useState<string>(topic.risk);
  const [why, setWhy] = useState(topic.rationale ?? "");
  const [person, setPerson] = useState("");
  const [scope, setScope] = useState("*");
  const [client, setClient] = useState("");
  const { error, busy, save } = useSave(reload);
  const applicability: Applicability = scope === "*" ? "*" : scope === "general" ? {} : { client: client.trim() };
  const owner = (body: object) => api("/governance/topic-owners", { method: "POST", body: { topic: topic.label, ...body } });
  return (
    <Card as="li" className="p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-semibold text-ink">{topic.label}</p>
        <span className="flex items-center gap-2">
          <Pill>{topic.risk === "high" ? "High risk" : "Normal risk"}</Pill>
          <Button variant="ghost" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Close" : "Change"}</Button>
        </span>
      </div>
      <p className="mt-1 text-xs text-muted">{topic.risk_basis === "default" ? "Default" : topic.risk_basis}{topic.rationale ? `: ${topic.rationale}` : ""}</p>
      <ul className="mt-2 flex flex-wrap gap-2" aria-label={`Owners of ${topic.label}`}>
        {topic.owners.length === 0 && (
          <li className="text-xs text-muted">
            {topic.risk === "high" ? "No topic owner yet, so a workspace owner has to approve every change." : "No topic owner: any reviewer can approve changes."}
          </li>
        )}
        {topic.owners.map((o) => (
          <li key={o.principal_id + scopeText(o.applicability)} className="flex items-center gap-1 rounded bg-fill py-1 pl-2.5 pr-1 text-xs text-ink">
            {personLabel(o.principal_name, o.principal_id)} · {scopeText(o.applicability)}
            <button type="button" aria-label={`Remove ${personLabel(o.principal_name, o.principal_id)} as owner (${scopeText(o.applicability)})`} disabled={busy}
              className="rounded p-1 text-muted hover:bg-surface hover:text-ink"
              onClick={() => save(() => owner({ principal_id: o.principal_id, applicability: o.applicability, active: false }), "Owner removed")}>
              <X className="h-3 w-3" aria-hidden />
            </button>
          </li>
        ))}
      </ul>
      {open && (
        <div className="mt-4 grid gap-4 border-t border-hairline pt-4 md:grid-cols-2">
          <div className="space-y-2">
            <Select label="Risk" value={risk} onChange={setRisk} options={[{ value: "normal", label: "Normal" }, { value: "high", label: "High: needs its topic owner" }]} />
            <TextInput label="Why" value={why} onChange={setWhy} required maxLength={2000} />
            <Button variant="primary" busy={busy} disabled={!why.trim()}
              onClick={() => save(() => api("/governance/topics/risk", { method: "PUT", body: { topic: topic.label, risk, rationale: why.trim() } }), "Risk saved")}>
              Save risk
            </Button>
          </div>
          <div className="space-y-2">
            <Select label="Add an owner" value={person} onChange={setPerson} placeholder="Choose a person"
              options={people.filter((p) => p.role !== "employee").map((p) => ({ value: p.principal_id, label: `${personLabel(p.principal_name, p.principal_id)} · ${ROLE_NAME[p.role as keyof typeof ROLE_NAME] ?? p.role}` }))} />
            <Select label="For" value={scope} onChange={setScope}
              options={[{ value: "*", label: "The whole topic" }, { value: "general", label: "Only the general rule" }, { value: "client", label: "One client" }]} />
            {scope === "client" && <TextInput label="Client" value={client} onChange={setClient} required />}
            <Button busy={busy} disabled={!person || (scope === "client" && !client.trim())}
              onClick={() => save(() => owner({ principal_id: person, applicability }), "Owner added").then((ok) => ok && setPerson(""))}>
              Add owner
            </Button>
          </div>
          {error && <div className="md:col-span-2"><ErrorNote message={error} /></div>}
        </div>
      )}
    </Card>
  );
}

function Topics({ setup, reload }: { setup: Setup; reload: () => void }) {
  if (!setup.topics.length) return <Empty icon={Shield} title="No topics yet">Topics appear when the first rules are added to the catalogue.</Empty>;
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted">High-risk topics need their topic owner to approve changes. Owners can cover a whole topic, only its general rule, or one client.</p>
      <ul className="space-y-2">{setup.topics.map((t) => <TopicRow key={t.topic_id} topic={t} people={setup.members} reload={reload} />)}</ul>
    </div>
  );
}

/* ---------------------------------------------------------------- review deadlines */

function Deadlines({ setup, reload }: { setup: Setup; reload: () => void }) {
  const [high, setHigh] = useState(String(setup.review_targets.high_risk_days));
  const [normal, setNormal] = useState(String(setup.review_targets.normal_days));
  const { error, busy, save } = useSave(reload);
  const h = Number(high), n = Number(normal);
  const valid = Number.isInteger(h) && h >= 1 && h <= 30 && Number.isInteger(n) && n >= 1 && n <= 60;
  return (
    <Card className="max-w-md space-y-3 p-4">
      <p className="text-sm text-muted">How many working days a reviewer has before a review shows as overdue.</p>
      <TextInput label="High-risk changes (1–30 working days)" type="number" min={1} max={30} value={high} onChange={setHigh} required />
      <TextInput label="Other changes (1–60 working days)" type="number" min={1} max={60} value={normal} onChange={setNormal} required />
      {error && <ErrorNote message={error} />}
      <Button variant="primary" busy={busy} disabled={!valid}
        onClick={() => save(() => api("/governance/review-targets", { method: "PUT", body: { high_risk_days: h, normal_days: n } }), "Deadlines saved")}>Save</Button>
    </Card>
  );
}

/* ---------------------------------------------------------------- people and contacts */

function PersonRow({ member, editing, onEdit, reload }: {
  member: Setup["members"][number]; editing: boolean; onEdit: (open: boolean) => void; reload: () => void;
}) {
  const [email, setEmail] = useState("");
  const { error, busy, save } = useSave(reload);
  const current = member.contacts.find((c) => c.channel === "email");
  const label = personLabel(member.principal_name, member.principal_id);
  return (
    <>
      <tr className="block border-b border-hairline px-4 py-3 last:border-0 md:table-row md:p-0">
        <td className="block md:table-cell md:px-4 md:py-3 md:align-middle">
          <p className="text-sm font-medium text-ink">{label}</p>
          {member.principal_name && <p className="font-mono text-[12px] text-muted">{member.principal_id}</p>}
        </td>
        <td className="block text-sm text-ink md:table-cell md:px-4 md:py-3 md:align-middle">{ROLE_NAME[member.role as keyof typeof ROLE_NAME] ?? member.role}</td>
        <td className="mt-1 block text-sm md:mt-0 md:table-cell md:px-4 md:py-3 md:align-middle">
          {current ? <span className="font-mono text-[12px] text-ink">{current.address}</span> : <span className="text-muted">None: changes reach them only in Ruleledger</span>}
        </td>
        <td className="mt-2 block md:mt-0 md:table-cell md:px-4 md:py-3 md:text-right md:align-middle">
          <Button aria-expanded={editing} aria-label={editing ? `Cancel email change for ${label}` : `${current ? "Replace" : "Add"} email for ${label}`} onClick={() => onEdit(!editing)}>
            {editing ? "Cancel" : current ? "Replace email" : "Add email"}
          </Button>
        </td>
      </tr>
      {editing && (
        <tr className="block border-b border-hairline bg-fill/50 last:border-0 md:table-row">
          <td colSpan={4} className="block px-4 py-3 md:table-cell">
            <div className="flex flex-wrap items-end gap-2">
              <div className="min-w-[220px] flex-1"><TextInput label={`Email for ${label}`} type="email" value={email} onChange={setEmail} maxLength={320} /></div>
              <Button variant="primary" busy={busy} disabled={!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())}
                onClick={() => save(() => api(`/governance/contacts/${encodeURIComponent(member.principal_id)}`, { method: "PUT", body: { channel: "email", address: email.trim() } }),
                  "Email saved").then((ok) => { if (ok) { setEmail(""); onEdit(false); } })}>Save email</Button>
            </div>
            {error && <div className="mt-2"><ErrorNote message={error} /></div>}
          </td>
        </tr>
      )}
    </>
  );
}

function People({ setup, reload }: { setup: Setup; reload: () => void }) {
  const [query, setQuery] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const q = query.trim().toLowerCase();
  const shown = setup.members.filter((m) => !q || `${m.principal_name ?? ""} ${m.principal_id}`.toLowerCase().includes(q));
  const missing = setup.members.filter((m) => !m.contacts.some((c) => c.channel === "email")).length;
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted">
        Addresses are shown partly hidden. They are used only to tell people a rule they follow has changed; the message never contains the rule itself.
        {missing > 0 && ` ${missing} of ${setup.members.length} have no email on file.`}
      </p>
      {setup.members.length > 8 && <div className="max-w-sm"><TextInput label="Find a person" value={query} onChange={setQuery} maxLength={200} /></div>}
      <Card className="overflow-hidden">
        <table className="block w-full text-left md:table">
          <thead className="hidden md:table-header-group">
            <tr className="border-b border-hairline text-[12px] font-semibold text-muted">
              <th scope="col" className="px-4 py-2 font-semibold">Person</th>
              <th scope="col" className="px-4 py-2 font-semibold">Role</th>
              <th scope="col" className="px-4 py-2 font-semibold">Email on file</th>
              <th scope="col" className="px-4 py-2"><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody className="block md:table-row-group">
            {shown.map((m) => (
              <PersonRow key={m.principal_id} member={m} editing={editing === m.principal_id}
                onEdit={(open) => setEditing(open ? m.principal_id : null)} reload={reload} />
            ))}
          </tbody>
        </table>
        {shown.length === 0 && <p className="px-4 py-6 text-sm text-muted">Nobody matches “{query.trim()}”.</p>}
      </Card>
    </div>
  );
}

/* ---------------------------------------------------------------- clients, vendors and other names */

const KINDS = [{ value: "client", label: "Clients" }, { value: "vendor", label: "Vendors" }, { value: "material", label: "Materials" }, { value: "cost_centre", label: "Cost centres" }];

function EntityRow({ entity, others, reload }: { entity: Entity; others: Entity[]; reload: () => void }) {
  const [alias, setAlias] = useState("");
  const [merge, setMerge] = useState("");
  const [why, setWhy] = useState("");
  const { error, busy, save } = useSave(reload);
  const id = encodeURIComponent(entity.id);
  return (
    <Card as="li" className="space-y-3 p-4">
      <div>
        <p className="text-sm font-semibold text-ink">{entity.canonical_name}</p>
        <p className="mt-1 text-xs text-muted">Also written as: {entity.aliases.filter((a) => a !== entity.canonical_name).join(", ") || "nothing else yet"}</p>
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        <div className="flex items-end gap-2">
          <div className="flex-1"><TextInput label="Add another way it is written" value={alias} onChange={setAlias} /></div>
          <Button busy={busy} disabled={!alias.trim()}
            onClick={() => save(() => api(`/governance/entities/${id}/aliases`, { method: "POST", body: { alias: alias.trim() } }), "Name added").then((ok) => ok && setAlias(""))}>Add</Button>
        </div>
        {others.length > 0 && (
          <div className="space-y-2">
            <Select label="Same as" value={merge} onChange={setMerge} placeholder="Choose a duplicate" options={others.map((o) => ({ value: o.id, label: o.canonical_name }))} />
            {merge && (
              <>
                <TextInput label="Why they are the same" value={why} onChange={setWhy} required />
                <Button busy={busy} disabled={!why.trim()}
                  onClick={() => save(() => api(`/governance/entities/${id}/merge`, { method: "POST", body: { merge_id: merge, rationale: why.trim() } }), "Merged")}>
                  Merge into {entity.canonical_name}
                </Button>
              </>
            )}
          </div>
        )}
      </div>
      {error && <ErrorNote message={error} />}
    </Card>
  );
}

function Entities() {
  const [kind, setKind] = useState("client");
  const [list, setList] = useState<Entity[] | null>(null);
  const [name, setName] = useState("");
  const [aliases, setAliases] = useState("");
  const [loadError, setLoadError] = useState("");
  const load = useCallback(() => {
    api<{ entities: Entity[] }>(`/governance/entities?kind=${kind}`).then(
      (r) => {
        setLoadError("");
        setList(r.entities);
      },
      (e) => setLoadError(message(e, "Could not load names.")),
    );
  }, [kind]);
  useEffect(load, [load]);
  const { error, busy, save } = useSave(load);
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted">Ruleledger matches these names in questions and documents, so a rule for &ldquo;NW Infra&rdquo; applies to Northwind Infrastructure.</p>
      <div className="max-w-xs"><Select label="Kind" value={kind} onChange={(v) => { setKind(v); setList(null); }} options={KINDS} /></div>
      <Card className="space-y-2 p-4">
        <div className="grid gap-2 md:grid-cols-2">
          <TextInput label="Name" value={name} onChange={setName} required />
          <TextInput label="Other ways it is written (comma-separated)" value={aliases} onChange={setAliases} maxLength={2000} />
        </div>
        {error && <ErrorNote message={error} />}
        <Button variant="primary" busy={busy} disabled={!name.trim()} onClick={() => save(() => api("/governance/entities", { method: "POST",
          body: { kind, canonical_name: name.trim(), aliases: aliases.split(",").map((a) => a.trim()).filter(Boolean).slice(0, 50) } }), "Added").then((ok) => {
          if (ok) { setName(""); setAliases(""); }
        })}>Add</Button>
      </Card>
      {loadError && <ErrorNote message={loadError} onRetry={load} />}
      {!list && !loadError && <SkeletonRows rows={3} height="h-16" />}
      {list?.length === 0 && (
        <Empty icon={Tags} title={`No ${(KINDS.find((k) => k.value === kind)?.label ?? "names").toLowerCase()} yet`}>
          Add one above with the other ways people write it, so questions and documents that use those names are matched.
        </Empty>
      )}
      <ul className="space-y-2">{list?.map((e) => <EntityRow key={e.id} entity={e} others={list.filter((o) => o.id !== e.id)} reload={load} />)}</ul>
    </div>
  );
}

/* ---------------------------------------------------------------- catalogue suggestions */

function Suggestions() {
  const [items, setItems] = useState<Suggestion[] | null>(null);
  const [loadError, setLoadError] = useState("");
  const load = useCallback(() => {
    api<{ suggestions: Suggestion[] }>("/governance/catalog-suggestions").then((r) => setItems(r.suggestions), (e) => setLoadError(message(e, "Could not load suggestions.")));
  }, []);
  useEffect(load, [load]);
  const { error, busy, save } = useSave(load);
  if (loadError) return <ErrorNote message={loadError} onRetry={load} />;
  if (!items) return <SkeletonRows rows={3} height="h-14" />;
  if (!items.length) return <Empty icon={Lightbulb} title="No suggestions">Rules that keep turning up in sources without a catalogue entry appear here.</Empty>;
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted">Rules found again and again in your sources that have no catalogue entry yet. Adding one lets proposals be matched to it; it publishes nothing.</p>
      {error && <ErrorNote message={error} />}
      <ul className="space-y-2">
        {items.map((s) => (
          <Card as="li" key={`${s.topic}/${s.label}`} className="flex flex-wrap items-center justify-between gap-3 p-4">
            <div className="min-w-0">
              <p className="text-sm font-semibold text-ink">{s.topic} · {s.label}</p>
              <p className="text-xs text-muted">
                {s.proposals} proposal{s.proposals === 1 ? "" : "s"} · {scopeText(s.suggested_scope)}
                {s.existing.length > 0 && ` · already catalogued for ${s.existing.map((x) => scopeText(x.scope)).join("; ")}`}
              </p>
            </div>
            <Button busy={busy} onClick={() => save(() => api("/governance/catalog", { method: "POST",
              body: { topic: s.topic, label: s.label, applicability: s.suggested_scope } }), "Added to the catalogue")}>Add to catalogue</Button>
          </Card>
        ))}
      </ul>
    </div>
  );
}

type Tab = "topics" | "chains" | "clients" | "deadlines" | "people" | "names" | "suggestions" | "audit";

export function SetupView() {
  const { me } = useMe();
  const [tab, setTab] = useState<Tab>("topics");
  const [setup, setSetup] = useState<Setup | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<Setup>("/governance/setup").then(setSetup, (e) => setError(message(e, "Could not load the settings.")));
  }, []);
  useEffect(() => { if (me?.role === "owner") load(); }, [me, load]);
  if (me && me.role !== "owner") return <div className="w-full px-4 py-6 md:px-10"><Empty icon={Shield} title="Setup is for process owners" /></div>;
  const needsSetup = tab === "topics" || tab === "chains" || tab === "deadlines" || tab === "people";
  return (
    <main className="w-full min-w-0 px-4 py-6 md:px-8 md:py-7">
      <div className="max-w-[1240px]">
        <PageHeader title="Setup">How changes are reviewed: who owns each topic, who approves, and how fast.</PageHeader>
        <Tabs value={tab} onChange={setTab} tabs={[
          { value: "topics", label: "Topics and owners" }, { value: "chains", label: "Approval chains" }, { value: "clients", label: "Client approvers" }, { value: "deadlines", label: "Review deadlines" },
          { value: "people", label: "People" },
          { value: "names", label: "Clients and vendors" }, { value: "suggestions", label: "Catalogue suggestions" }, { value: "audit", label: "Audit log" },
        ]} />
        {needsSetup && error && <ErrorNote message={error} onRetry={() => { setError(""); load(); }} />}
        {needsSetup && !setup && !error && <SkeletonRows rows={4} height="h-16" />}
        {tab === "topics" && setup && <Topics setup={setup} reload={load} />}
        {tab === "chains" && setup && <ApprovalChains setup={setup} />}
        {tab === "clients" && <ClientApprovers />}
        {tab === "deadlines" && setup && <Deadlines key={JSON.stringify(setup.review_targets)} setup={setup} reload={load} />}
        {tab === "people" && setup && <People setup={setup} reload={load} />}
        {tab === "names" && <Entities />}
        {tab === "suggestions" && <Suggestions />}
        {tab === "audit" && <AuditLog />}
      </div>
    </main>
  );
}
