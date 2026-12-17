"use client";

import { ArrowRight, BookUser, CalendarClock, CircleCheck, CircleX, Clock, CloudOff, FileText, History, Send } from "lucide-react";
import { Fragment, useCallback, useEffect, useRef, useState } from "react";

import { RetireRule } from "@/components/ask/RetireRule";
import { PersonPicker } from "@/components/ui/PersonPicker";
import { ASK_EVENT } from "@/components/shell/AppShell";
import { useMe } from "@/components/shell/Me";
import { PageColumns } from "@/components/shell/PageColumns";
import { Button, Card, ErrorNote, Pill, SectionLabel } from "@/components/ui/Primitives";
import { ApiError, api, requestKey } from "@/lib/client";
import { cx, fmtDate, locatorLabel } from "@/lib/format";
import type { AnswerCard, AnswerFailure, AnswerPoll, AnswerService, Citation, NotCoveredCard, OlderSource } from "@/lib/types";

const POLL_MS = 1000;
const POLL_LIMIT = 300;  // retries after an AI outage can take a few minutes; each poll says what is happening

/** What to tell someone whose answer couldn't be prepared (ADR-122): what happened, what it means, what to do. */
export const FAILED: Record<AnswerFailure, { title: string; body: string }> = {
  ai_unavailable: { title: "Answers are unavailable right now",
    body: "The AI service that prepares answers didn't respond, even after trying again. Nothing was guessed: Ruleledger answers only from approved rules, and it couldn't check them. This doesn't mean the rules don't cover your question. Try again in a few minutes." },
  ai_busy: { title: "Too many questions at once",
    body: "Ruleledger has reached the number of AI calls it may make each minute. Your question wasn't answered and nothing was guessed. Try again in a minute." },
  ai_limit: { title: "Answering is paused for this month",
    body: "This organisation has used its AI budget for the month, so no answer was prepared. Your administrator can raise the limit." },
  ai_off: { title: "Answering isn't switched on",
    body: "AI answering isn't set up for this organisation yet, or it has been switched off, so no answer was prepared. Your administrator can turn it on." },
  error: { title: "The answer could not be prepared",
    body: "Something went wrong on Ruleledger's side, even after trying again. Nothing was guessed. Try again." },
};

const RETRYING: Record<AnswerFailure, (attempt: number) => string> = {
  ai_unavailable: (n) => `The AI service didn't respond. Trying again (attempt ${n + 1} of 3)…`,
  ai_busy: () => "Many questions right now. Waiting for a free slot, up to a minute…",
  ai_limit: () => "",
  ai_off: () => "",
  error: (n) => `Something went wrong. Trying again (attempt ${n + 1} of 3)…`,
};

const SERVICE: Record<Exclude<AnswerService["state"], "ok">, string> = {
  unavailable: "Answers are unavailable right now: the AI service isn't responding. Questions are tried again automatically, and nothing is guessed.",
  limit: "Answering is paused: this organisation has used its AI budget for the month. Your administrator can raise it.",
  off: "Answering isn't switched on for this organisation yet. Your administrator can turn it on.",
  delayed: "Answers are delayed: questions asked in the last few minutes are still waiting to be picked up.",
};

type Result = { jobId: string; card: AnswerCard } | { jobId: string; notCovered: NotCoveredCard };

/** "[1] text [2]" → text with accent superscript buttons that select the matching source. */
function CitedText({ text, active, onSelect }: { text: string; active: number; onSelect: (n: number) => void }) {
  const parts = text.split(/(\[\d+\])/g);
  return (
    <p className="text-[19px] leading-[30px] text-ink">
      {parts.map((part, i) => {
        const m = /^\[(\d+)\]$/.exec(part);
        if (!m) return <Fragment key={i}>{part}</Fragment>;
        const n = Number(m[1]);
        return (
          <button key={i} type="button" onClick={() => onSelect(n)} onMouseEnter={() => onSelect(n)} aria-label={`Source ${n}`}
            className={cx("relative -top-1 ml-1 inline-flex h-[18px] min-w-[18px] items-center justify-center rounded px-1 align-baseline text-[11px] font-bold leading-none", n === active ? "bg-accent text-accent-on" : "bg-accent-tint text-accent")}>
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

/** One replaced rule drawn as the logo's switch: the old track fades and stops, the current one carries on to the point. */
function Switch({ old, current }: { old: OlderSource; current: Citation | undefined }) {
  const until = old.valid_to ? `Until ${fmtDate(old.valid_to)}` : old.label;
  const since = current?.valid_from ? `Since ${fmtDate(current.valid_from)}` : "In force now";
  return (
    <li className="relative min-h-[128px] pl-[76px]">
      <svg viewBox="0 0 60 128" className="absolute left-0 top-0 h-[128px] w-[60px] text-accent" aria-hidden focusable="false">
        <path d="M16 6V58" fill="none" stroke="currentColor" strokeOpacity="0.22" strokeWidth="5" strokeLinecap="round" />
        <path d="M16 6V24C16 50 44 52 44 78V104" fill="none" stroke="currentColor" strokeWidth="5" strokeLinecap="round" />
        <circle cx="44" cy="106" r="7" className="fill-signal" />
      </svg>
      <div className="pt-3">
        <p className="text-[12px] text-muted">{until}{old.citation || old.title ? `, ${old.citation ?? old.title}` : ""}</p>
        <p className="text-[15px] text-muted line-through decoration-correction">{old.statement}</p>
      </div>
      <div className="pt-6">
        <p className="text-[12px] text-muted">{since}{current ? `, ${sourceName(current)}` : ""}</p>
        <p className="text-[15px] font-semibold text-ink">{current?.statement ?? "The rule above"}{current && <span className="ml-1 text-[12px] font-bold text-accent">{current.n}</span>}</p>
      </div>
    </li>
  );
}

/** Older sources, never presented as current: each one shows what replaced it and when. */
function RuleHistory({ card }: { card: AnswerCard }) {
  if (!card.older_sources.length) return null;
  return (
    <section aria-label="How this rule changed" className="border-t border-hairline pt-4">
      <h2 className="mb-2 text-[14px] font-semibold text-ink">How this rule changed</h2>
      <ul className="space-y-2">
        {card.older_sources.map((old) => (
          <Switch key={old.version_id} old={old} current={card.citations.find((c) => c.version_id === old.superseded_by)} />
        ))}
      </ul>
    </section>
  );
}

function Escalate({ jobId, role }: { jobId: string; role: string | null }) {
  const [reviewer, setReviewer] = useState("");
  const [consent, setConsent] = useState(false);
  const [state, setState] = useState<"idle" | "sending" | "sent" | "error">("idle");
  const [error, setError] = useState("");

  if (state === "sent") return <Pill icon={Clock}>Sent to the expert · waiting for a reply</Pill>;
  return (
    <div className="space-y-3">
      <PersonPicker label="Who should answer?" value={reviewer} onChange={setReviewer} placeholder="Type an expert's name" />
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
  const [failure, setFailure] = useState<AnswerFailure | null>(null);
  const [waitingNote, setWaitingNote] = useState("");
  const [service, setService] = useState<AnswerService | null>(null);
  const checkService = useCallback(() => {
    api<AnswerService>("/answer-service").then(setService, () => setService(null));
  }, []);
  useEffect(checkService, [checkService]);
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
    setFailure(null);
    setWaitingNote("");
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
        if (poll.status === "failed") { setFailure(poll.reason ?? "error"); checkService(); return; }
        if ("retrying" in poll && poll.retrying) setWaitingNote(RETRYING[poll.retrying](poll.attempts ?? 1));
        await new Promise((r) => setTimeout(r, POLL_MS));
      }
      throw new Error("This is taking longer than usual. Try again in a moment.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(false);
      setWaitingNote("");
    }
  }, [asOf, busy, checkService]);

  // A question sent from the app bar: on arrival (?q=) or while this page is open (event).
  const askRef = useRef(ask);
  useEffect(() => { askRef.current = ask; }, [ask]);
  useEffect(() => {
    const q = new URLSearchParams(window.location.search).get("q");
    if (q) { window.history.replaceState(null, "", "/"); askRef.current(q.slice(0, 1000)); }
    const onAsk = (e: Event) => { const text = (e as CustomEvent<string>).detail; if (typeof text === "string") askRef.current(text.slice(0, 1000)); };
    window.addEventListener(ASK_EVENT, onAsk);
    return () => window.removeEventListener(ASK_EVENT, onAsk);
  }, []);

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
          <h1 className="mt-1.5 text-[22px] font-bold leading-snug tracking-[-0.01em] md:text-[26px]">{asked}</h1>
        </div>
      )}

      {busy && (
        <div aria-live="polite" className="space-y-3">
          <p className="text-sm text-muted">{waitingNote || "Checking the documents and the rules in force…"}</p>
          {[0, 1, 2].map((i) => <div key={i} className="h-4 animate-pulse rounded bg-fill" style={{ width: `${90 - i * 15}%` }} />)}
        </div>
      )}
      {error && <ErrorNote message={error} onRetry={() => ask(asked)} />}
      {failure && !busy && (
        <article aria-label="No answer prepared" className="space-y-3">
          <p className="flex items-center gap-2 text-[20px] font-semibold text-ink"><CloudOff className="h-5 w-5 text-correction" aria-hidden />{FAILED[failure].title}</p>
          <p className="max-w-[65ch] text-sm leading-relaxed text-ink">{FAILED[failure].body}</p>
          {(failure === "ai_unavailable" || failure === "ai_busy" || failure === "error") && (
            <button type="button" onClick={() => ask(asked)} className="inline-flex h-9 items-center rounded-md border border-hairline px-3 text-sm text-ink hover:bg-fill">Try again</button>
          )}
        </article>
      )}

      {card && (
        <article className="space-y-6" aria-label="Answer">
          <div className="no-scrollbar -mx-1 flex gap-2 overflow-x-auto px-1">
            {card.citations.map((c) => <SourceChip key={c.version_id} c={c} onSelect={setActive} />)}
          </div>
          {card.as_of && asOf && <Pill icon={CalendarClock}>Rules in force on {fmtDate(card.as_of)}</Pill>}
          <Card className="space-y-4 px-6 py-5">
            <div className="flex flex-wrap items-center gap-2.5">
              <Pill tone="current">Current rule</Pill>
              {card.citations[0]?.valid_from && <span className="text-[13px] text-muted">In force since {fmtDate(card.citations[0].valid_from)}</span>}
            </div>
            {card.calculation
              ? <Working calc={card.calculation} text={card.rule_text} active={active} onSelect={setActive} />
              : <CitedText text={card.rule_text} active={active} onSelect={setActive} />}
            <RuleHistory card={card} />
          </Card>
          {result && <Feedback jobId={result.jobId} />}
        </article>
      )}

      {notCovered && result && (
        <article className="space-y-4" aria-label="Not covered">
          <p className="text-[20px] font-semibold text-ink">No approved rule covers this yet.</p>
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
          <h1 className="text-[28px] font-bold leading-tight tracking-[-0.015em] text-ink md:text-[32px]">What do you need to check?</h1>
          <p className="mt-3 max-w-[60ch] text-[15px] leading-relaxed text-muted">
            Answers come only from rules your process owners have approved, with the passage each one comes from. Pick a date to see the rules that applied then.
          </p>
        </div>
      )}
      {service && service.state !== "ok" && !failure && (
        <p role="status" className="flex items-start gap-2 rounded-md border border-hairline bg-surface px-3 py-2 text-sm text-ink">
          <CloudOff className="mt-0.5 h-4 w-4 shrink-0 text-correction" aria-hidden />{SERVICE[service.state]}
        </p>
      )}
      <form className="rounded-lg bg-surface p-3 shadow-card focus-within:outline focus-within:outline-2 focus-within:outline-accent dark:border dark:border-hairline" onSubmit={(e) => { e.preventDefault(); ask(question); }}>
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
