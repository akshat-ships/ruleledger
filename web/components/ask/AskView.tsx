"use client";

import { ArrowRight, BookUser, CalendarClock, CircleCheck, CircleX, Clock, FileText, History, Send } from "lucide-react";
import { Fragment, useCallback, useEffect, useRef, useState } from "react";

import { RetireRule } from "@/components/ask/RetireRule";
import { useMe } from "@/components/shell/Me";
import { PageColumns } from "@/components/shell/PageColumns";
import { Button, Card, ErrorNote, Pill, SectionLabel } from "@/components/ui/Primitives";
import { ApiError, api, requestKey } from "@/lib/client";
import { cx, fmtDate, locatorLabel, roleName } from "@/lib/format";
import type { AnswerCard, AnswerPoll, Citation, NotCoveredCard } from "@/lib/types";

const POLL_MS = 1000;
const POLL_LIMIT = 90;

type Result = { jobId: string; card: AnswerCard } | { jobId: string; notCovered: NotCoveredCard };

/** "[1] text [2]" → text with accent superscript buttons that select the matching source. */
function CitedText({ text, active, onSelect }: { text: string; active: number; onSelect: (n: number) => void }) {
  const parts = text.split(/(\[\d+\])/g);
  return (
    <p className="font-serif text-[19px] leading-[28px] text-ink">
      {parts.map((part, i) => {
        const m = /^\[(\d+)\]$/.exec(part);
        if (!m) return <Fragment key={i}>{part}</Fragment>;
        const n = Number(m[1]);
        return (
          <button key={i} type="button" onClick={() => onSelect(n)} onMouseEnter={() => onSelect(n)} aria-label={`Source ${n}`}
            className={cx("relative -top-2 ml-0.5 rounded px-0.5 align-baseline font-sans text-[12px] font-semibold leading-none text-accent", n === active && "bg-accent-tint")}>
            {n}
          </button>
        );
      })}
    </p>
  );
}

/** What to call a cited source: its citation, else its document title, but never the rule text repeated. */
function sourceName(c: Citation): string {
  if (c.citation) return c.citation;
  if (c.title && c.title.trim() !== c.statement.trim()) return c.title;
  return `Source ${c.n}`;
}

function SourceChip({ c, onSelect }: { c: Citation; onSelect: (n: number) => void }) {
  return (
    <button type="button" onClick={() => onSelect(c.n)}
      className="inline-flex shrink-0 items-center gap-2 rounded-md border border-hairline bg-surface px-2.5 py-1 text-xs hover:border-muted">
      <span className="flex h-4 w-4 items-center justify-center rounded bg-fill text-muted"><FileText className="h-2.5 w-2.5" aria-hidden /></span>
      <span className="max-w-[16rem] truncate text-[12px] text-ink">{sourceName(c)}</span>
      <span className="text-[12px] font-semibold text-accent">{c.n}</span>
    </button>
  );
}

/** Calculator answers: the decision (with its citations), then exception, next owner and the working. */
function Working({ calc, text, active, onSelect }: { calc: NonNullable<AnswerCard["calculation"]>; text: string; active: number; onSelect: (n: number) => void }) {
  return (
    <div className="space-y-4">
      <div className="flex items-start gap-2">
        {calc.passed ? <CircleCheck className="mt-1.5 h-4 w-4 shrink-0 text-accent" aria-label="Passed" /> : <CircleX className="mt-1.5 h-4 w-4 shrink-0 text-correction" aria-label="Did not pass" />}
        <CitedText text={text} active={active} onSelect={onSelect} />
      </div>
      {(calc.exception_code || calc.next_owner) && (
        <ul className="space-y-1 pl-6 text-sm text-muted">
          {calc.exception_code && <li>Exception <span className="font-mono text-ink">{calc.exception_code}</span></li>}
          {calc.next_owner && <li>Next: <span className="text-ink">{calc.next_owner}</span></li>}
        </ul>
      )}
      {calc.working.length > 0 && (
        <Card className="overflow-hidden">
          <div className="flex justify-between border-b border-hairline px-4 py-2 eyebrow"><span>Step</span><span>Value</span></div>
          {calc.working.map((row, i) => (
            <div key={i} className="flex justify-between gap-4 border-b border-hairline px-4 py-2.5 text-sm last:border-0">
              <span className="text-muted">{row.label}</span>
              <span className="font-mono text-ink">{row.value}</span>
            </div>
          ))}
        </Card>
      )}
    </div>
  );
}

function Older({ card }: { card: AnswerCard }) {
  if (!card.older_sources.length) return null;
  return (
    <Card className="overflow-hidden">
      <div className="grid grid-cols-2 border-b border-hairline px-4 py-2 eyebrow"><span>Current rule</span><span>Older sources say</span></div>
      {card.older_sources.map((old) => {
        const current = card.citations.find((c) => c.version_id === old.superseded_by);
        return (
          <div key={old.version_id} className="grid grid-cols-1 gap-3 border-b border-hairline px-4 py-3 text-sm last:border-0 sm:grid-cols-2">
            <span className="font-serif text-[16px] text-ink">{current?.statement} <span className="font-sans text-[12px] font-semibold text-accent">{current?.n}</span></span>
            <span>
              <span className="font-serif text-[16px] text-muted line-through decoration-correction">{old.statement}</span>
              <span className="mt-1 block text-[12px] text-muted">{old.citation ?? old.title} · {old.label}</span>
            </span>
          </div>
        );
      })}
    </Card>
  );
}

function Escalate({ jobId, role }: { jobId: string; role: string | null }) {
  const [reviewers, setReviewers] = useState<{ reviewer_id: string; role: string }[] | null>(null);
  const [reviewer, setReviewer] = useState("");
  const [consent, setConsent] = useState(false);
  const [state, setState] = useState<"idle" | "sending" | "sent" | "error">("idle");
  const [error, setError] = useState("");

  useEffect(() => {
    api<{ reviewers: { reviewer_id: string; role: string }[] }>("/governance/reviewers").then((r) => setReviewers(r.reviewers), () => setReviewers([]));
  }, []);

  if (state === "sent") return <Pill icon={Clock}>Sent to {reviewer} · waiting for a reply</Pill>;
  return (
    <div className="space-y-3">
      <label className="block text-sm">
        <span className="mb-1 block font-medium text-ink">Who should answer?</span>
        <select value={reviewer} onChange={(e) => setReviewer(e.target.value)}
          className="h-9 w-full rounded-md border border-hairline bg-surface px-3 text-sm">
          <option value="">{reviewers === null ? "Loading…" : reviewers.length ? "Choose an expert" : "No reviewers available"}</option>
          {reviewers?.map((r) => <option key={r.reviewer_id} value={r.reviewer_id}>{r.reviewer_id} · {roleName(r.role)}</option>)}
        </select>
      </label>
      <label className="flex items-start gap-2 text-sm text-muted">
        <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} className="mt-1 accent-accent" />
        <span>Share my question with this expert. If they reply, the process owner will also see the question and the reply before anything becomes part of the knowledge base.</span>
      </label>
      {state === "error" && <ErrorNote message={error} />}
      <Button variant="accent-outline" icon={Send} busy={state === "sending"} disabled={!reviewer || !consent}
        onClick={async () => {
          setState("sending");
          try {
            await api(`/governance/questions/${encodeURIComponent(jobId)}/escalation`, { method: "POST", body: { reviewer_id: reviewer, consent: true } });
            setState("sent");
          } catch (e) {
            setError(e instanceof ApiError ? e.message : "Could not send the question.");
            setState("error");
          }
        }}>
        {role ? `Send to ${role}` : "Send to an expert"}
      </Button>
    </div>
  );
}

function SourcesRail({ card, active, onSelect }: { card: AnswerCard | null; active: number; onSelect: (n: number) => void }) {
  const refs = useRef<Record<number, HTMLLIElement | null>>({});
  const { me } = useMe();
  useEffect(() => {
    refs.current[active]?.scrollIntoView({ block: "nearest" }); // returns a Promise in newer browsers; an effect must not
  }, [active]);
  if (!card) return <p className="hidden text-sm text-muted lg:block">Sources for an answer appear here.</p>;
  return (
    <div className="space-y-6">
      <div>
        <SectionLabel icon={FileText} count={card.citations.length}>Sources</SectionLabel>
        <ul className="mt-3 space-y-2">
          {card.citations.map((c) => (
            <li key={c.version_id} ref={(el) => { refs.current[c.n] = el; }}>
              <button type="button" onClick={() => onSelect(c.n)}
                className={cx("w-full rounded-lg border p-3 text-left", c.n === active ? "border-accent-line bg-accent-tint" : "border-hairline bg-surface")}>
                <div className="flex items-start justify-between gap-2">
                  <span className="text-sm font-semibold text-ink">{sourceName(c)}</span>
                  <span className={cx("flex h-5 w-5 shrink-0 items-center justify-center rounded-full font-mono text-[11px]",
                    c.n === active ? "bg-accent text-accent-on" : "border border-hairline text-muted")}>{c.n}</span>
                </div>
                <p className="mt-0.5 font-mono text-[12px] text-muted">{[c.title !== sourceName(c) && c.title !== c.statement ? c.title : null, locatorLabel(c.locator)].filter(Boolean).join(" · ")}{c.sources > 1 ? ` · +${c.sources - 1} more` : ""}</p>
                <p className="mt-2 line-clamp-3 font-serif text-[15px] leading-snug text-ink">{c.statement}</p>
                {Object.keys(c.scope).length > 0 && (
                  <p className="mt-1 font-mono text-[12px] text-muted">{Object.entries(c.scope).map(([k, v]) => `${k}: ${v}`).join(" · ")}</p>
                )}
              </button>
              {me?.role === "owner" && c.n === active && <div className="mt-2"><RetireRule key={c.version_id} versionId={c.version_id} statement={c.statement} /></div>}
            </li>
          ))}
        </ul>
      </div>
      {card.older_sources.length > 0 && (
        <div>
          <SectionLabel icon={History} count={card.older_sources.length}>Older sources</SectionLabel>
          <ul className="mt-3 space-y-2">
            {card.older_sources.map((o) => (
              <li key={o.version_id} className="rounded-lg border border-hairline p-3">
                <p className="font-serif text-[15px] text-muted line-through decoration-correction">{o.statement}</p>
                <p className="mt-1 font-mono text-[12px] text-muted">{o.citation ?? o.title} · {o.label}</p>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

/** "Today" unless a date is chosen; answers then use the rules in force on that date. */
function AsOf({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const [editing, setEditing] = useState(false);
  if (!editing && !value) {
    return (
      <button type="button" onClick={() => setEditing(true)} aria-label="As of: today. Choose another date"
        className="inline-flex items-center gap-1.5 rounded-md border border-hairline px-2.5 py-1 text-xs text-muted hover:border-muted">
        <CalendarClock className="h-3.5 w-3.5" aria-hidden /> Today
      </button>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 rounded-md border border-hairline px-2.5 py-1 text-xs text-muted">
      <CalendarClock className="h-3.5 w-3.5" aria-hidden />
      <input type="date" value={value} autoFocus={editing && !value} onChange={(e) => onChange(e.target.value)} aria-label="As of date"
        className="bg-transparent font-mono text-[12px] text-ink outline-none" />
      <button type="button" onClick={() => { onChange(""); setEditing(false); }} aria-label="Back to today" className="hover:text-ink">×</button>
    </span>
  );
}

/** The asker marks the answer helpful or not; the process owner sees answers marked "Not right". */
function Feedback({ jobId }: { jobId: string }) {
  const [sent, setSent] = useState<boolean | null>(null);
  const [failed, setFailed] = useState(false);
  if (sent !== null) return <p className="text-sm text-muted" role="status">{sent ? "Thanks, noted." : "Thanks for telling us. The process owner sees answers marked \u201cNot right\u201d."}</p>;
  const send = async (helpful: boolean) => {
    setFailed(false);
    try {
      await api(`/answers/${encodeURIComponent(jobId)}/feedback`, { method: "POST", body: { helpful } });
      setSent(helpful);
    } catch {
      setFailed(true);
    }
  };
  return (
    <div className="flex flex-wrap items-center gap-2" aria-label="Was this answer right?">
      <span className="text-sm text-muted">Was this right?</span>
      <Button variant="ghost" onClick={() => send(true)}>Helpful</Button>
      <Button variant="ghost" onClick={() => send(false)}>Not right</Button>
      {failed && <span className="text-sm text-correction">Could not save. Try again.</span>}
    </div>
  );
}

export function AskView() {
  const [question, setQuestion] = useState("");
  const [asOf, setAsOf] = useState("");
  const [asked, setAsked] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState("");
  const [active, setActive] = useState(1);
  const cancelled = useRef(false);

  useEffect(() => {
    cancelled.current = false; // React may mount twice (strict mode); polling stops only when really unmounted
    return () => { cancelled.current = true; };
  }, []);

  // Opened from a link (e.g. the Teams card): show that answer, re-checked by the API now.
  useEffect(() => {
    const job = new URLSearchParams(window.location.search).get("job");
    if (!job || !/^[A-Za-z0-9_-]{1,200}$/.test(job)) return;
    api<AnswerPoll>(`/answers/${encodeURIComponent(job)}`).then((poll) => {
      if (poll.status === "answered") {
        setAsked(poll.answer.card.question);
        setResult({ jobId: job, card: poll.answer.card });
      } else if (poll.status === "needs_review") {
        setAsked(poll.not_covered.question);
        setResult({ jobId: job, notCovered: poll.not_covered });
      } else {
        setError("That answer is still being prepared. Open the link again in a moment.");
      }
    }, () => setError("That answer is no longer available to you. Ask again to get the rules in force now."));
  }, []);

  const ask = useCallback(async (text: string) => {
    const q = text.trim();
    if (!q || busy) return;
    setBusy(true);
    setError("");
    setResult(null);
    setAsked(q);
    setQuestion("");
    setActive(1);
    const now = new Date().toISOString();
    try {
      const { job_id } = await api<{ job_id: string }>("/answers", {
        method: "POST",
        body: { request_key: requestKey(), question: q, valid_at: asOf ? new Date(`${asOf}T12:00:00Z`).toISOString() : now, known_at: now, context: {} },
      });
      for (let i = 0; i < POLL_LIMIT && !cancelled.current; i++) {
        const poll = await api<AnswerPoll>(`/answers/${encodeURIComponent(job_id)}`);
        if (poll.status === "answered") return setResult({ jobId: job_id, card: poll.answer.card });
        if (poll.status === "needs_review") return setResult({ jobId: job_id, notCovered: poll.not_covered });
        if (poll.status === "failed") throw new Error("The answer could not be prepared. Try again.");
        await new Promise((r) => setTimeout(r, POLL_MS));
      }
      throw new Error("This is taking longer than usual. Try again in a moment.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }, [asOf, busy]);

  const card = result && "card" in result ? result.card : null;
  const notCovered = result && "notCovered" in result ? result.notCovered : null;

  const main = (
    <div className="space-y-8">
      {(asked || busy) && (
        <div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="eyebrow">You asked</p>
            {asOf && <span className="rounded border border-hairline px-2 py-0.5 text-[12px] text-muted">As of {fmtDate(asOf)}</span>}
          </div>
          <h1 className="mt-2 font-serif text-[28px] font-semibold leading-tight md:text-[32px]">{asked}</h1>
        </div>
      )}

      {busy && (
        <div aria-live="polite" className="space-y-3">
          <p className="text-sm text-muted">Checking the documents and the rules in force…</p>
          {[0, 1, 2].map((i) => <div key={i} className="h-4 animate-pulse rounded bg-fill" style={{ width: `${90 - i * 15}%` }} />)}
        </div>
      )}
      {error && <ErrorNote message={error} onRetry={() => ask(asked)} />}

      {card && (
        <article className="space-y-6" aria-label="Answer">
          <div className="no-scrollbar -mx-1 flex gap-2 overflow-x-auto px-1">
            {card.citations.map((c) => <SourceChip key={c.version_id} c={c} onSelect={setActive} />)}
          </div>
          {card.as_of && asOf && <Pill icon={CalendarClock}>Rules in force on {fmtDate(card.as_of)}</Pill>}
          <div className="rounded-lg border border-hairline bg-surface py-4 pl-6 pr-5 shadow-[inset_3px_0_0_0_rgb(var(--c-accent))]">
            <div className="ruled">
              {card.calculation
                ? <Working calc={card.calculation} text={card.rule_text} active={active} onSelect={setActive} />
                : <CitedText text={card.rule_text} active={active} onSelect={setActive} />}
            </div>
          </div>
          <Older card={card} />
          {result && <Feedback jobId={result.jobId} />}
        </article>
      )}

      {notCovered && result && (
        <article className="space-y-4" aria-label="Not covered">
          <p className="font-serif text-[20px] text-ink">No approved rule covers this yet.</p>
          <Card className="space-y-3 p-4">
            <p className="flex items-center gap-2 text-sm font-semibold"><BookUser className="h-4 w-4 text-muted" aria-hidden />
              {notCovered.route?.role ? `Ask ${notCovered.route.role}` : "Ask an expert"}</p>
            {notCovered.route?.reason && <p className="text-sm text-muted">{notCovered.route.reason}</p>}
            <Escalate jobId={result.jobId} role={notCovered.route?.role ?? null} />
          </Card>
          <Feedback jobId={result.jobId} />
        </article>
      )}

      {!asked && !busy && (
        <div className="pt-4 md:pt-10">
          <h1 className="font-serif text-[32px] font-semibold leading-tight text-ink md:text-[38px]">What do you need to check?</h1>
          <p className="mt-3 max-w-[60ch] text-[15px] leading-relaxed text-muted">
            Answers come only from rules your process owners have approved, with the passage each one comes from. Pick a date to see the rules that applied then.
          </p>
        </div>
      )}
      <form className="rounded-lg border border-hairline bg-surface p-3 focus-within:border-accent" onSubmit={(e) => { e.preventDefault(); ask(question); }}>
        <label htmlFor="question" className="sr-only">Your question</label>
        <textarea id="question" value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={1000} rows={2}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(question); } }}
          placeholder="Ask about a rule, a document or a client…" className="w-full resize-none bg-transparent px-1 text-[15px] outline-none placeholder:text-muted" />
        <div className="mt-2 flex items-center justify-between gap-2">
          <AsOf value={asOf} onChange={setAsOf} />
          <button type="submit" disabled={busy || !question.trim()}
            className="inline-flex h-9 items-center gap-1.5 rounded-md bg-accent px-3.5 text-[14px] font-medium text-accent-on hover:bg-accent-hover disabled:opacity-50">
            Ask <ArrowRight className="h-4 w-4" aria-hidden />
          </button>
        </div>
      </form>
    </div>
  );

  return <PageColumns main={main} rail={<SourcesRail card={card} active={active} onSelect={setActive} />} railLabel="Sources" />;
}
