"use client";

import { FileStack, FileUp, MessagesSquare, PencilLine, Send, ShieldCheck } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { useMe } from "@/components/shell/Me";
import { Connections } from "@/components/sources/Connections";
import { Select, Tabs, TextArea, TextInput } from "@/components/ui/Fields";
import { Button, Card, Empty, ErrorNote, PageHeader, Pill, SkeletonRows, useToast } from "@/components/ui/Primitives";
import { ApiError, api, requestKey, uploadDocument } from "@/lib/client";
import { fmtDate, locatorLabel, roleName } from "@/lib/format";
import type { EditDraft, Revision, Reviewer, TriageLabel, TriageUnit, Upload } from "@/lib/types";

const message = (e: unknown, fallback: string) => (e instanceof ApiError ? e.message : fallback);

/* ---------------------------------------------------------------- documents and message sorting */

const PARSE: Record<string, string> = {
  parsed: "Read", queued: "Waiting to be read", running: "Being read", failed: "Could not be read", not_queued: "Not queued",
  needs_review: "Read; needs a check",
};
const EXTRACTION: Record<string, string> = {
  not_enabled: "Rule finding is off", awaiting_parse: "Waiting for reading", awaiting_discovery: "Waiting for rule finding",
  queued: "Waiting for rule finding", running: "Finding rules", ready: "Rules found", failed: "Rule finding failed",
  needs_review: "Rules found; some need a closer look", superseded: "Replaced by a newer run",
};
export const LABEL: Record<TriageLabel, string> = {
  decision: "Decision", proposal: "Proposed change", practice: "Practice tip", discussion: "Discussion",
  question: "Open question", noise: "Not relevant", spoof: "Suspicious",
};
const METHOD = { rule: "by a fixed rule", model: "by the assistant", owner: "by an owner" } as const;

function Messages({ revision }: { revision: Revision }) {
  const [units, setUnits] = useState<TriageUnit[] | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [label, setLabel] = useState("");
  const [why, setWhy] = useState("");
  const [error, setError] = useState("");
  const base = `/governance/sources/${encodeURIComponent(revision.source_id)}/revisions/${encodeURIComponent(revision.revision_id)}/triage`;
  const load = useCallback(() => {
    api<{ units: TriageUnit[] }>(base).then((r) => setUnits(r.units), (e) => setError(message(e, "Could not load the messages.")));
  }, [base]);
  useEffect(load, [load]);
  if (error && !units) return <ErrorNote message={error} onRetry={load} />;
  if (!units) return <SkeletonRows rows={3} height="h-16" />;
  if (!units.length) return <p className="text-sm text-muted">This document has no messages to sort; its text goes straight to rule finding.</p>;
  return (
    <ul className="space-y-2" aria-label="Messages">
      {units.map((u) => (
        <li key={u.unit} className="rounded-lg border border-hairline bg-surface p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-mono text-[12px] text-muted">{u.sender ?? u.unit}</span>
            <span className="flex items-center gap-2">
              {u.label ? <Pill>{LABEL[u.label]}</Pill> : <Pill>Not sorted yet</Pill>}
              {u.extracted && <span className="text-xs text-muted">checked for rules</span>}
            </span>
          </div>
          <p className="mt-2 whitespace-pre-line text-sm text-ink">{u.text}{u.truncated ? " …" : ""}</p>
          {u.label && <p className="mt-1 text-xs text-muted">Sorted {u.method ? METHOD[u.method] : ""}{u.reason ? `: ${u.reason}` : ""}</p>}
          {editing === u.unit ? (
            <div className="mt-3 space-y-2 border-t border-hairline pt-3">
              <Select label="Sort as" value={label} onChange={setLabel} placeholder="Choose"
                options={(Object.keys(LABEL) as TriageLabel[]).map((k) => ({ value: k, label: LABEL[k] }))} />
              <TextInput label="Why" value={why} onChange={setWhy} required maxLength={300} />
              {error && <ErrorNote message={error} />}
              <div className="flex gap-2">
                <Button variant="primary" disabled={!label || !why.trim()} onClick={async () => {
                  setError("");
                  try {
                    await api("/governance/triage/relabel", { method: "POST", body: { source_id: revision.source_id, revision_id: revision.revision_id,
                      unit: u.unit, label, rationale: why.trim() } });
                    setEditing(null);
                    load();
                  } catch (e) {
                    setError(message(e, "Could not save."));
                  }
                }}>Save</Button>
                <Button variant="ghost" onClick={() => setEditing(null)}>Cancel</Button>
              </div>
            </div>
          ) : (
            <div className="mt-2"><Button variant="ghost" onClick={() => { setEditing(u.unit); setLabel(u.label ?? ""); setWhy(""); setError(""); }}>Sort differently</Button></div>
          )}
        </li>
      ))}
    </ul>
  );
}

const AUDIENCE: Record<Revision["audience"], string> = {
  connection: "Readable by: members of the connected channel or mailbox",
  undecided: "Readable by: owners only (not decided yet)",
  owners: "Readable by: owners",
  reviewers: "Readable by: reviewers and owners",
  workspace: "Readable by: everyone in the workspace",
};

/** Owner decides who may read an uploaded document; answers only quote rules whose source the asker may read. */
function Audience({ revision, onChanged }: { revision: Revision; onChanged: (audience: Revision["audience"]) => void }) {
  const [editing, setEditing] = useState(false);
  const [choice, setChoice] = useState(revision.audience === "undecided" ? "" : revision.audience);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const toast = useToast();
  if (revision.audience === "connection") return <p className="mt-2 text-xs text-muted">{AUDIENCE.connection}</p>;
  return (
    <div className="mt-2">
      <p className={revision.audience === "undecided" ? "text-xs text-pending" : "text-xs text-muted"}>
        {AUDIENCE[revision.audience]}
        {revision.audience === "undecided" && ". Processors get no answers from it until you decide."}
        {!editing && <button type="button" className="ml-2 underline" onClick={() => setEditing(true)}>Change</button>}
      </p>
      {editing && (
        <div className="mt-3 space-y-3 rounded-lg border border-hairline p-3" role="group" aria-label="Who can read it">
          <Select label="Who can read it" value={choice} onChange={setChoice} placeholder="Choose"
            options={[{ value: "workspace", label: "Everyone in the workspace" }, { value: "reviewers", label: "Reviewers and owners" }, { value: "owners", label: "Owners only" }]} />
          <TextArea label="Why" value={reason} onChange={setReason} rows={2} required />
          <p className="text-xs text-muted">People in it can open the passages that answers quote. It follows membership: new joiners get access within minutes, leavers lose it.</p>
          {error && <ErrorNote message={error} />}
          <div className="flex gap-2">
            <Button variant="primary" busy={busy} disabled={!choice || reason.trim().length < 3 || busy} onClick={async () => {
              setBusy(true);
              setError("");
              try {
                await api(`/governance/sources/${encodeURIComponent(revision.source_id)}/audience`, { method: "PUT", body: { audience: choice, reason: reason.trim() } });
                onChanged(choice as Revision["audience"]);
                setEditing(false);
                setReason("");
                toast("Saved; access updates within a few minutes");
              } catch (e) {
                setError(message(e, "Could not save."));
              } finally {
                setBusy(false);
              }
            }}>Save</Button>
            <Button variant="ghost" disabled={busy} onClick={() => setEditing(false)}>Cancel</Button>
          </div>
        </div>
      )}
    </div>
  );
}

function Documents() {
  const [rows, setRows] = useState<Revision[] | null>(null);
  const [next, setNext] = useState<number | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState("");
  const page = useCallback((offset: number) => {
    api<{ revisions: Revision[]; next_offset: number | null }>(`/governance/source-revisions?limit=50&offset=${offset}`).then((r) => {
      setRows((prev) => (offset ? [...(prev ?? []), ...r.revisions] : r.revisions));
      setNext(r.next_offset);
    }, (e) => setError(message(e, "Could not load the documents.")));
  }, []);
  useEffect(() => page(0), [page]);
  if (error) return <ErrorNote message={error} onRetry={() => { setError(""); page(0); }} />;
  if (!rows) return <SkeletonRows rows={4} height="h-14" />;
  if (!rows.length) return <Empty icon={FileStack} title="No documents yet">Documents you upload or connect appear here once they are released for processing.</Empty>;
  return (
    <div className="space-y-2">
      {rows.map((r) => {
        const key = `${r.source_id}/${r.revision_id}`;
        return (
          <Card key={key} className="p-4" aria-label={`Document ${r.title ?? r.source_id}`}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0">
                <p className="truncate text-[15px] font-semibold text-ink">{r.title ?? r.source_id}</p>
                <p className="font-mono text-[12px] text-muted">{[r.kind, `received ${fmtDate(r.received_at)}`, `version ${r.revision_id.slice(0, 12)}`].filter(Boolean).join(" · ")}</p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Pill>{PARSE[r.parse_status] ?? r.parse_status}</Pill>
                <Pill>{EXTRACTION[r.extraction_status] ?? r.extraction_status}</Pill>
                {r.parse_status === "parsed" && (
                  <Button variant="ghost" icon={MessagesSquare} aria-expanded={open === key} onClick={() => setOpen(open === key ? null : key)}>Messages</Button>
                )}
              </div>
            </div>
            <Audience revision={r} onChanged={(audience) => setRows((all) => all?.map((x) => (x.source_id === r.source_id ? { ...x, audience } : x)) ?? null)} />
            {r.error_code && <p className="mt-2 text-sm text-pending">{r.error_code === "parse_review_required" ? "Needs a person to check how it was read." : "Reading failed; an administrator has to look at it."}</p>}
            {open === key && <div className="mt-4 border-t border-hairline pt-4"><Messages revision={r} /></div>}
          </Card>
        );
      })}
      {next !== null && <Button onClick={() => page(next)}>Show more</Button>}
    </div>
  );
}

/* ---------------------------------------------------------------- uploads */

const TEXT_TYPES: Record<string, string> = { txt: "text/plain", md: "text/markdown" };
const BINARY_TYPES: Record<string, string> = {
  pdf: "application/pdf", docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  pptx: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
  html: "text/html", htm: "text/html", eml: "message/rfc822", vtt: "text/vtt", srt: "application/x-subrip", json: "application/json",
  png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", tif: "image/tiff", tiff: "image/tiff",
};
const KIND: Record<string, string> = {
  "text/plain": "Text", "text/markdown": "Markdown", "application/pdf": "PDF", [BINARY_TYPES.docx]: "Word", [BINARY_TYPES.xlsx]: "Excel",
  [BINARY_TYPES.pptx]: "PowerPoint", "text/html": "Web page", "message/rfc822": "Email", "text/vtt": "Transcript", "application/x-subrip": "Transcript",
  "application/json": "Chat export", "image/png": "Scan or photo", "image/jpeg": "Scan or photo", "image/tiff": "Scan",
};
const size = (bytes: number) => (bytes < 1024 ? `${bytes} bytes` : bytes < 1_048_576 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1_048_576).toFixed(1)} MB`);
const MAX_TEXT = 65_536;
const MAX_BINARY = 16_777_216;

function stage(u: Upload, releaseEnabled: boolean): { text: string; action?: "assign" | "release" } {
  if (u.status === "released") return { text: "Sent for processing" };
  if (u.screening_status === "blocked") return { text: "Blocked by screening" };
  if (u.screening_status === "unavailable" || u.scan_job_status === "failed") return { text: "Screening failed; an administrator has to look at it" };
  if (u.screening_status !== "clean") return { text: "Being screened" };
  if (u.review_status === "not_assigned") return { text: "Needs a second person to check it", action: "assign" };
  if (u.review_status === "assigned") return { text: "With the reviewer" };
  if (u.review_status === "rejected") return { text: "Rejected by the reviewer" };
  return releaseEnabled ? { text: "Checked; ready to send for processing", action: "release" } : { text: "Checked; release is not set up for this workspace" };
}

function UploadForm({ binaryEnabled, onDone }: { binaryEnabled: boolean; onDone: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [allowed, setAllowed] = useState(false);
  const [key, setKey] = useState(requestKey);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const ext = file?.name.split(".").pop()?.toLowerCase() ?? "";
  const text = TEXT_TYPES[ext];
  const binary = binaryEnabled ? BINARY_TYPES[ext] : undefined;
  const problem = !file ? "" : !text && !binary ? "This kind of file isn't supported."
    : file.size === 0 ? "The file is empty." : file.size > (text ? MAX_TEXT : MAX_BINARY) ? `The file is larger than ${text ? "64 KB" : "16 MB"}.` : "";
  const accept = Object.keys({ ...TEXT_TYPES, ...(binaryEnabled ? BINARY_TYPES : {}) }).map((e) => `.${e}`).join(",");
  return (
    <Card className="space-y-3 p-4">
      <p className="text-sm font-semibold">Add a document</p>
      <p className="text-sm text-muted">It stays in quarantine until it has been screened, checked by a second person and released by you. Nothing in it becomes a rule without review.</p>
      <label className="block text-sm text-ink">
        <span className="mb-1 block">File ({binaryEnabled ? "PDF (scanned too), Word, Excel, PowerPoint, email, transcript, chat export or a photo of a page up to 16 MB; " : ""}text or Markdown up to 64 KB)</span>
        <input type="file" accept={accept} className="block w-full text-sm" onChange={(e) => {
          const f = e.target.files?.[0] ?? null;
          setFile(f);
          setTitle(f?.name.slice(0, 200) ?? "");
          setKey(requestKey());  // a different file is a different request
        }} />
      </label>
      {problem && <p role="alert" className="text-sm text-correction">{problem}</p>}
      <TextInput label="Title" value={title} onChange={(v) => { setTitle(v); setKey(requestKey()); }} required maxLength={200} />
      <label className="flex items-center gap-2 text-sm text-ink">
        <input type="checkbox" checked={allowed} onChange={(e) => setAllowed(e.target.checked)} className="h-4 w-4 accent-accent" />
        I am allowed to submit this document to this workspace
      </label>
      {error && <ErrorNote message={error} />}
      <Button variant="primary" icon={FileUp} busy={busy} disabled={!file || !!problem || !title.trim() || !allowed} onClick={async () => {
        if (!file) return;
        setBusy(true);
        setError("");
        try {
          const common = { title: title.trim(), request_key: key, authorized: true };
          if (text) {
            let content: string;
            try {
              content = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
            } catch {
              throw new Error("The file must be UTF-8 text.");
            }
            await api("/governance/uploads", { method: "POST", body: { ...common, media_type: text, content } });
          } else {
            if (!binary) throw new Error("This kind of file isn't supported.");
            await uploadDocument(file, { ...common, media_type: binary, authorized: true });
          }
          setFile(null);
          setTitle("");
          setAllowed(false);
          setKey(requestKey());
          onDone();
        } catch (e) {
          setError(e instanceof ApiError ? e.message : e instanceof Error ? e.message : "Could not upload the document.");
        } finally {
          setBusy(false);
        }
      }}>Submit to quarantine</Button>
    </Card>
  );
}

function UploadRow({ upload, releaseEnabled, reviewers, onDone }: { upload: Upload; releaseEnabled: boolean; reviewers: Reviewer[]; onDone: () => void }) {
  const [reviewer, setReviewer] = useState("");
  const [share, setShare] = useState(false);
  const [process, setProcess] = useState(false);
  const [access, setAccess] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const { text, action } = stage(upload, releaseEnabled);
  const id = encodeURIComponent(upload.upload_id);
  const send = async (path: string, body: unknown) => {
    setBusy(true);
    setError("");
    try {
      await api(path, { method: "POST", body });
      onDone();
    } catch (e) {
      setError(message(e, "Could not save."));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card as="li" className="space-y-3 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold text-ink">{upload.title}</p>
          <p className="font-mono text-[12px] text-muted">{KIND[upload.media_type] ?? upload.media_type} · {size(upload.size_bytes)} · {fmtDate(upload.submitted_at)}</p>
        </div>
        <Pill>{text}</Pill>
      </div>
      {action === "assign" && (
        <div className="space-y-2 border-t border-hairline pt-3">
          <Select label="Who should check it?" value={reviewer} onChange={setReviewer} placeholder="Choose a reviewer"
            options={reviewers.map((r) => ({ value: r.reviewer_id, label: `${r.reviewer_id} · ${roleName(r.role)}` }))} />
          <label className="flex items-center gap-2 text-sm text-ink">
            <input type="checkbox" checked={share} onChange={(e) => setShare(e.target.checked)} className="h-4 w-4 accent-accent" />
            I allow this person to open this document
          </label>
          <Button variant="primary" icon={Send} busy={busy} disabled={!reviewer || !share}
            onClick={() => send(`/governance/uploads/${id}/assignment`, { reviewer_id: reviewer, authorized: true })}>Ask them to check it</Button>
        </div>
      )}
      {action === "release" && upload.receipt_id && (
        <div className="space-y-2 border-t border-hairline pt-3">
          <label className="flex items-center gap-2 text-sm text-ink">
            <input type="checkbox" checked={process} onChange={(e) => setProcess(e.target.checked)} className="h-4 w-4 accent-accent" />
            I allow Ruleledger to process this document
          </label>
          <label className="flex items-center gap-2 text-sm text-ink">
            <input type="checkbox" checked={access} onChange={(e) => setAccess(e.target.checked)} className="h-4 w-4 accent-accent" />
            Let the reviewer read its passages for the next 24 hours
          </label>
          <Button variant="primary" icon={ShieldCheck} busy={busy} disabled={!process}
            onClick={() => send(`/governance/uploads/${id}/release`, { receipt_id: upload.receipt_id, authorized: true, reviewer_access: access })}>
            Send for processing
          </Button>
        </div>
      )}
      {error && <ErrorNote message={error} />}
    </Card>
  );
}

function Uploads() {
  const [data, setData] = useState<{ uploads: Upload[]; release_enabled: boolean; binary_enabled: boolean } | null>(null);
  const [reviewers, setReviewers] = useState<Reviewer[]>([]);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<{ uploads: Upload[]; release_enabled: boolean; binary_enabled: boolean }>("/governance/uploads").then(setData, (e) => setError(message(e, "Could not load uploads.")));
  }, []);
  useEffect(() => {
    load();
    api<{ reviewers: Reviewer[] }>("/governance/reviewers").then((r) => setReviewers(r.reviewers), () => setReviewers([]));
  }, [load]);
  if (error) return <ErrorNote message={error} onRetry={load} />;
  if (!data) return <SkeletonRows rows={3} height="h-16" />;
  return (
    <div className="space-y-6">
      <UploadForm binaryEnabled={data.binary_enabled} onDone={load} />
      {data.uploads.length ? (
        <ul className="space-y-2" aria-label="Your uploads">
          {data.uploads.map((u) => <UploadRow key={u.upload_id} upload={u} releaseEnabled={data.release_enabled} reviewers={reviewers} onDone={load} />)}
        </ul>
      ) : <p className="text-sm text-muted">Documents you submit appear here with where they are in screening and review.</p>}
    </div>
  );
}

/* ---------------------------------------------------------------- suggested edits */

function Diff({ runs }: { runs: EditDraft["diff"] }) {
  return (
    <p className="text-sm leading-relaxed text-ink">
      {runs.map(([op, text], i) => (
        <span key={i}>
          {op === "delete" ? <del className="text-muted">{text}</del> : op === "insert" ? <ins className="rounded bg-accent-tint px-0.5 text-ink no-underline">{text}</ins> : text}{" "}
        </span>
      ))}
    </p>
  );
}

function Edits() {
  const [drafts, setDrafts] = useState<EditDraft[] | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api<{ drafts: EditDraft[] }>("/governance/edit-drafts").then((r) => setDrafts(r.drafts), (e) => setError(message(e, "Could not load suggested edits.")));
  }, []);
  useEffect(load, [load]);
  if (error && !drafts) return <ErrorNote message={error} onRetry={load} />;
  if (!drafts) return <SkeletonRows rows={2} height="h-24" />;
  if (!drafts.length) return <Empty icon={PencilLine} title="No documents need updating">When a rule changes, passages in other documents that still state the old rule appear here with suggested wording.</Empty>;
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted">Ruleledger never edits your documents. Make the change in the original, then mark it here.</p>
      {error && <ErrorNote message={error} />}
      <ul className="space-y-3">
        {drafts.map((d) => {
          const k = `${d.change_id}/${d.source_id}/${d.locator}`;
          return (
            <Card as="li" key={k} className="space-y-3 p-4">
              <p className="font-mono text-[12px] text-muted">{d.source_title ?? d.source_id} · {locatorLabel(d.locator)}</p>
              <Diff runs={d.diff} />
              {d.summary && <p className="text-sm text-muted">{d.summary}</p>}
              {d.problems.length > 0 && (
                <ul role="alert" className="space-y-1 rounded-lg border border-hairline bg-fill p-3 text-sm text-ink">
                  {d.problems.map((p) => <li key={p}>{p}</li>)}
                </ul>
              )}
              <TextArea label="Note" value={notes[k] ?? ""} onChange={(v) => setNotes({ ...notes, [k]: v })} rows={2} required />
              <div className="flex gap-2">
                {[true, false].map((applied) => (
                  <Button key={String(applied)} variant={applied ? "primary" : "outline"} disabled={!(notes[k] ?? "").trim()} onClick={async () => {
                    setError("");
                    try {
                      await api("/governance/edit-drafts/decision", { method: "POST", body: { change_id: d.change_id, source_id: d.source_id,
                        revision_id: d.revision_id, locator: d.locator, applied, rationale: notes[k].trim() } });
                      load();
                    } catch (e) {
                      setError(message(e, "Could not save."));
                    }
                  }}>{applied ? "I updated the document" : "Not needed"}</Button>
                ))}
              </div>
            </Card>
          );
        })}
      </ul>
    </div>
  );
}

type Tab = "documents" | "uploads" | "connections" | "edits";

export function SourcesView() {
  const { me } = useMe();
  const [tab, setTab] = useState<Tab>("documents");
  if (me && me.role !== "owner") return <div className="w-full px-4 py-6 md:px-10"><Empty icon={FileStack} title="Sources are managed by process owners" /></div>;
  return (
    <main className="w-full min-w-0 px-4 py-6 md:px-10 md:py-8">
      <div className="mx-auto max-w-[960px]">
        <PageHeader eyebrow="Sources" title="Where the rules come from" />
        <Tabs value={tab} onChange={setTab} tabs={[
          { value: "documents", label: "Documents" }, { value: "uploads", label: "Add and release" }, { value: "connections", label: "Connections" }, { value: "edits", label: "Documents to update" },
        ]} />
        {tab === "documents" && <Documents />}
        {tab === "uploads" && <Uploads />}
        {tab === "connections" && <Connections />}
        {tab === "edits" && <Edits />}
      </div>
    </main>
  );
}
