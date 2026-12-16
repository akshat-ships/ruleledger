"use client";

import { CheckCircle2, Circle, Clock, Copy, FileText, Link2, Stamp, Timer, UserRound, XCircle } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { useMe } from "@/components/shell/Me";
import { TextArea } from "@/components/ui/Fields";
import { PersonPicker } from "@/components/ui/PersonPicker";
import { Button, Card, Empty, ErrorNote, Pill, SectionLabel, SkeletonRows } from "@/components/ui/Primitives";
import { ApiError, api } from "@/lib/client";
import { cx, fmtDate, fmtDateTime, locatorLabel } from "@/lib/format";
import type { ApprovalItem, ApprovalPreview, ChainProgress as Progress, MembersFrom } from "@/lib/types";

/** How a step chose its approvers, in words (M38). */
export const MEMBERS_FROM: Record<MembersFrom, string> = {
  fixed: "These people",
  manager: "The proposer's manager",
  skip_manager: "The proposer's manager's manager",
  department: "Reviewers in the proposer's department",
};

const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

const STEP_ICON = { waiting: Circle, active: Clock, approved: CheckCircle2, rejected: XCircle };
const STEP_TEXT = { waiting: "Waiting", active: "In progress", approved: "Approved", rejected: "Rejected" };

const VIA = { app: "", link: " by e-mailed link", shared_link: " by a link an owner shared" };

/** Owner: a link for a client approver, for when e-mail is not set up or the message went astray. Shown once. */
function ShareLink({ candidateId, step, person, name }: { candidateId: string; step: string; person: string; name: string }) {
  const [link, setLink] = useState<{ url: string; expires: string } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const make = async () => {
    setBusy(true);
    setError("");
    try {
      const r = await api<{ token: string; expires_at: string }>(`/governance/approvals/${encodeURIComponent(candidateId)}/links`, {
        method: "POST", body: { step, principal_id: person } });
      setLink({ url: `${window.location.origin}/approve#t=${r.token}`, expires: r.expires_at });
    } catch (e) {
      setError(message(e, "Could not make a link."));
    } finally {
      setBusy(false);
    }
  };
  if (link) {
    return (
      <div className="mt-2 space-y-1 rounded-md bg-canvas p-2 text-xs text-ink">
        <p>Send this to {name} yourself. It works once, until {fmtDateTime(link.expires)}, and replaces any earlier link. Their decision is recorded as made through a link you shared.</p>
        <div className="flex items-center gap-2">
          <code className="min-w-0 flex-1 truncate font-mono text-[12px]" aria-label={`Approval link for ${name}`}>{link.url}</code>
          <Button variant="outline" icon={Copy} onClick={() => navigator.clipboard?.writeText(link.url).then(() => setCopied(true), () => setCopied(false))}>
            {copied ? "Copied" : "Copy"}
          </Button>
        </div>
      </div>
    );
  }
  return (
    <div className="mt-2">
      <Button variant="outline" icon={Link2} busy={busy} onClick={make}>Get a link for {name}</Button>
      {error && <ErrorNote message={error} />}
    </div>
  );
}

/** Where a change is in its approval chain: each step in order, parallel steps side by side, with votes and due times. */
export function ChainProgress({ chain, candidateId }: { chain: Progress; candidateId?: string }) {
  const { me } = useMe();
  const name = (id: string) => chain.people?.[id] ?? id;
  const positions = [...new Set(chain.steps.map((s) => s.position))].sort((a, b) => a - b);
  return (
    <div aria-label="Approval chain">
      <SectionLabel icon={Stamp}>Approval chain · {chain.status === "in_progress" ? "in progress" : chain.status}</SectionLabel>
      <ol className="mt-3 space-y-2">
        {positions.map((position) => (
          <li key={position} className="grid gap-2 sm:grid-flow-col sm:auto-cols-fr">
            {chain.steps.filter((s) => s.position === position).map((s) => {
              const Icon = STEP_ICON[s.status];
              return (
                <Card key={s.name} className={cx("p-3", s.status === "active" && "border-accent-line", s.status === "rejected" && "border-correction-line")}>
                  <p className="flex items-center gap-2 text-sm font-medium text-ink">
                    <Icon className={cx("h-4 w-4", s.status === "approved" ? "text-accent" : s.status === "waiting" ? "text-muted" : s.status === "rejected" ? "text-correction" : "text-pending")} aria-hidden />
                    {s.name}{s.external && <Pill>Client</Pill>}
                  </p>
                  {s.members_from && s.members_from !== "fixed" && (
                    <p className="mt-1 text-xs text-muted">
                      {MEMBERS_FROM[s.members_from]}: {s.members.map(name).join(", ") || "nobody"}
                      {s.resolved_from === "fallback" ? " (nobody was found in the organisation, so the step's own people)" : ""}
                    </p>
                  )}
                  <p className="mt-1 text-xs text-muted">
                    {STEP_TEXT[s.status]} · {s.approvals} of {s.required} needed
                    {s.status === "active" && s.due_at ? ` · due ${fmtDateTime(s.due_at)}` : ""}
                    {s.overdue ? " · overdue" : ""}
                  </p>
                  {s.votes.length > 0 && (
                    <ul className="mt-1 space-y-0.5 text-xs text-muted">
                      {s.votes.map((v) => (
                        <li key={v.principal_id}>
                          {v.approve ? "Approved" : "Rejected"} by {name(v.principal_id)}{v.on_behalf_of ? ` for ${name(v.on_behalf_of)}` : ""}
                          {VIA[v.via ?? "app"]} · {fmtDateTime(v.at)}
                        </li>
                      ))}
                    </ul>
                  )}
                  {candidateId && me?.role === "owner" && s.status === "active" && s.external && s.members
                    .filter((m) => chain.people?.[m] && !s.votes.some((v) => v.principal_id === m))
                    .map((m) => <ShareLink key={m} candidateId={candidateId} step={s.name} person={m} name={name(m)} />)}
                </Card>
              );
            })}
          </li>
        ))}
      </ol>
    </div>
  );
}

/** One change waiting for my vote: what it says, the evidence, the chain so far, and approve, reject or hand on. */
function ApprovalDecision({ id, onDone }: { id: string; onDone: () => void }) {
  const [preview, setPreview] = useState<ApprovalPreview | null>(null);
  const [error, setError] = useState("");
  const [rationale, setRationale] = useState("");
  const [busy, setBusy] = useState<"" | "approve" | "reject" | "delegate">("");
  const [delegateTo, setDelegateTo] = useState("");
  const load = useCallback(() => {
    api<ApprovalPreview>(`/governance/approvals/${encodeURIComponent(id)}`).then((r) => { setError(""); setPreview(r); },
      (e) => setError(message(e, "Could not load this approval.")));
  }, [id]);
  useEffect(load, [load]);
  if (error && !preview) return <ErrorNote message={error} onRetry={load} />;
  if (!preview) return <SkeletonRows rows={3} height="h-24" />;

  const act = async (kind: "approve" | "reject" | "delegate") => {
    setBusy(kind);
    setError("");
    try {
      if (kind === "delegate") {
        await api(`/governance/approvals/${encodeURIComponent(id)}/delegation`, {
          method: "POST", body: { step: preview.step, delegate_id: delegateTo, rationale: rationale.trim() } });
      } else {
        await api(`/governance/approvals/${encodeURIComponent(id)}/vote`, {
          method: "POST", body: { step: preview.step, decision_digest: preview.decision_digest, approve: kind === "approve", rationale: rationale.trim() } });
      }
      onDone();
    } catch (e) {
      setError(message(e, "Could not save your decision."));
      setPreview(null);
      load();
    } finally {
      setBusy("");
    }
  };
  const name = (id: string | null) => (id ? preview.chain.people?.[id] ?? id : "");
  return (
    <article className="space-y-6" aria-label="Approval">
      <div>
        <p className="eyebrow">{preview.step}{preview.acting_for ? `, on behalf of ${name(preview.acting_for)}` : ""}</p>
        <p className="mt-2 font-serif text-xl font-semibold leading-snug">{preview.statement}</p>
        <p className="mt-2 font-mono text-[12px] text-muted">
          effective {fmtDate(preview.valid_from)}{preview.valid_to ? ` – ${fmtDate(preview.valid_to)}` : ""}
          {Object.entries(preview.applicability).map(([k, v]) => ` · ${k}: ${v}`).join("")} · proposed by {name(preview.submitted_by)}
        </p>
      </div>
      <div>
        <SectionLabel icon={FileText} count={preview.passages.length}>Evidence</SectionLabel>
        <ul className="mt-3 space-y-2">
          {preview.passages.map((p) => (
            <li key={`${p.source_id}/${p.locator}`}>
              <Card className="p-3">
                <p className="font-mono text-[12px] text-muted">{[p.title ?? p.source_id, p.citation, locatorLabel(p.locator)].filter(Boolean).join(" · ")}</p>
                <p className="mt-1 text-sm text-ink">{p.text ?? "The passage is no longer available."}</p>
              </Card>
            </li>
          ))}
        </ul>
      </div>
      <ChainProgress chain={preview.chain} candidateId={id} />
      <div className="space-y-3">
        <TextArea label="Why (kept in the audit trail)" value={rationale} onChange={setRationale} required maxLength={2000} />
        {error && <ErrorNote message={error} />}
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" icon={CheckCircle2} busy={busy === "approve"} disabled={!rationale.trim() || !!busy} onClick={() => act("approve")}>Approve</Button>
          <Button variant="outline" icon={XCircle} busy={busy === "reject"} disabled={!rationale.trim() || !!busy} onClick={() => act("reject")}>Reject</Button>
        </div>
        {!preview.acting_for && (
          <div className="flex flex-wrap items-end gap-2 border-t border-hairline pt-3">
            <div className="min-w-[220px] flex-1">
              <PersonPicker label="Away? Hand this decision to" value={delegateTo} onChange={setDelegateTo}
                exclude={[...preview.chain.steps.flatMap((s) => s.members), preview.submitted_by]} />
            </div>
            <Button variant="outline" icon={UserRound} busy={busy === "delegate"} disabled={!delegateTo || !rationale.trim() || !!busy}
              onClick={() => act("delegate")}>Hand it on</Button>
          </div>
        )}
      </div>
    </article>
  );
}

/** Changes waiting for my approval, soonest due first. */
export function Approvals() {
  const [items, setItems] = useState<ApprovalItem[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<{ approvals: ApprovalItem[] }>("/governance/approvals").then((r) => {
      setItems(r.approvals);
      setSelected((s) => (s && r.approvals.some((a) => a.candidate_id === s) ? s : r.approvals[0]?.candidate_id ?? null));
    }, (e) => setError(message(e, "Could not load your approvals.")));
  }, []);
  useEffect(load, [load]);
  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!items) return <SkeletonRows rows={3} />;
  if (!items.length) return <Empty icon={Stamp} title="No approvals waiting">Changes that need your sign-off appear here, in order of their deadline.</Empty>;
  return (
    <div className="grid gap-6 lg:grid-cols-[240px_1fr]">
      <ul className="flex gap-2 overflow-x-auto lg:block lg:space-y-1" aria-label="Waiting for your approval">
        {items.map((a, n) => (
          <li key={a.candidate_id + a.step} className="shrink-0">
            <button type="button" onClick={() => setSelected(a.candidate_id)} aria-current={selected === a.candidate_id ? "true" : undefined}
              className={cx("w-full rounded-md px-3 py-2 text-left text-sm", selected === a.candidate_id ? "bg-accent-tint text-accent" : "text-ink hover:bg-fill")}>
              <span className="block">Change {n + 1} · {a.step}</span>
              <span className={cx("block text-xs", a.overdue ? "text-pending" : selected === a.candidate_id ? "text-accent" : "text-muted")}>
                {a.overdue ? <><Timer className="mr-1 inline h-3 w-3" aria-hidden />overdue</> : a.due_at ? `due ${fmtDateTime(a.due_at)}` : ""}
              </span>
            </button>
          </li>
        ))}
      </ul>
      <div>{selected && <ApprovalDecision key={selected} id={selected} onDone={() => { setSelected(null); load(); }} />}</div>
    </div>
  );
}
