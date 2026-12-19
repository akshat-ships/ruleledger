import Link from "next/link";

import { AsOfDemo } from "@/components/AsOfDemo";
import { Footer, Header } from "@/components/Chrome";

// Each line here describes something Ruleledger does today. Nothing planned goes on this page.
const STEPS = [
  { title: "A rule changes somewhere", body: "A client emails a new tolerance. A Teams thread settles an exception. A revised SOP lands in SharePoint." },
  { title: "Ruleledger finds the change", body: "It reads the sources you connect, spots the rule that changed, and sends it to the person who owns that rule." },
  { title: "The owner decides", body: "Nothing changes until they approve. A change of meaning, like a threshold, can need more than one approver." },
  { title: "Everyone who follows it hears", body: "People who rely on the rule are told what changed and when. Answers switch on the day it takes effect." },
];

const WONT = [
  ["It won't answer from general knowledge.", "If your documents don't cover a question, it says so and offers to send the question to the person who owns that rule."],
  ["It won't change a rule on its own.", "Every change is approved by its owner, and the old version stays on record with the date it stopped."],
  ["It won't show anyone a document they can't open.", "Answers are built only from what the person asking is allowed to read in your systems."],
];

const SOURCES = [
  ["Microsoft 365", "SharePoint and OneDrive libraries, shared mailbox folders, Teams channels and meeting transcripts"],
  ["Google Workspace", "Shared drives and Gmail labels of a shared account"],
  ["Slack", "Channels you choose"],
  ["Email", "Forwarding addresses that only accept the senders you list"],
  ["Documents", "Uploads of PDF, Word, Excel, PowerPoint and scans, checked for malware first"],
];

export default function Home() {
  return (
    <>
      <Header />
      <main>
        <section className="bg-surface">
          <div className="mx-auto grid max-w-[1160px] gap-12 px-5 pb-20 pt-14 md:grid-cols-[1.05fr_1fr] md:items-center md:px-8 md:pt-20">
            <div className="max-w-[560px]">
              <h1 className="text-[40px] font-bold leading-[1.05] tracking-[-0.03em] text-ink md:text-[58px]">
                Know which rule applies. Today, or on any date.
              </h1>
              <p className="mt-6 text-[18px] leading-[1.6] text-muted">
                Your rules live in SOPs, policies, and the emails and Teams threads where they quietly change. Ruleledger reads them and answers your team
                with the exact passage, the date it took effect and who approved it.
              </p>
              <div className="mt-8 flex flex-wrap items-center gap-4">
                <Link href="/request-access" className="rounded-md bg-accent px-5 py-3 text-[16px] font-semibold text-accent-on hover:bg-accent-hover">
                  Request access
                </Link>
                <a href="#how" className="rounded-md px-2 py-3 text-[16px] font-medium text-accent underline-offset-4 hover:underline">See how a change spreads</a>
              </div>
            </div>
            <AsOfDemo />
          </div>
        </section>

        <section id="how" aria-labelledby="how-title" className="border-y border-hairline">
          <div className="mx-auto max-w-[1160px] px-5 py-20 md:px-8">
            <h2 id="how-title" className="max-w-[640px] text-[30px] font-bold leading-tight tracking-[-0.02em] text-ink md:text-[34px]">
              How a change reaches everyone who needs it
            </h2>
            <ol className="relative mt-12 grid gap-10 md:grid-cols-4 md:gap-8">
              <span aria-hidden className="absolute bottom-3 left-[11px] top-3 w-px bg-accent-line md:bottom-auto md:left-3 md:right-3 md:h-px md:w-auto" />
              {STEPS.map((s, i) => (
                <li key={s.title} className="relative pl-10 md:pl-0 md:pt-10">
                  <span aria-hidden className={i === STEPS.length - 1
                    ? "absolute left-0 top-0 grid h-6 w-6 place-items-center rounded-full bg-signal text-[12px] font-bold text-surface md:top-0"
                    : "absolute left-0 top-0 grid h-6 w-6 place-items-center rounded-full border-2 border-accent bg-canvas text-[12px] font-bold text-accent"}>
                    {i + 1}
                  </span>
                  <h3 className="text-[17px] font-semibold text-ink">{s.title}</h3>
                  <p className="mt-2 text-[15px] leading-[1.6] text-muted">{s.body}</p>
                </li>
              ))}
            </ol>
          </div>
        </section>

        <section aria-labelledby="wont-title" className="bg-surface">
          <div className="mx-auto grid max-w-[1160px] gap-10 px-5 py-20 md:grid-cols-[1fr_1.6fr] md:px-8">
            <h2 id="wont-title" className="text-[30px] font-bold leading-tight tracking-[-0.02em] text-ink md:text-[34px]">What it won&apos;t do</h2>
            <dl className="divide-y divide-hairline border-y border-hairline">
              {WONT.map(([title, body]) => (
                <div key={title} className="py-5">
                  <dt className="text-[17px] font-semibold text-ink">{title}</dt>
                  <dd className="mt-1 text-[15px] leading-[1.6] text-muted">{body}</dd>
                </div>
              ))}
            </dl>
          </div>
        </section>

        <section aria-labelledby="sources-title">
          <div className="mx-auto grid max-w-[1160px] gap-10 px-5 py-20 md:grid-cols-[1fr_1.6fr] md:px-8">
            <div>
              <h2 id="sources-title" className="text-[30px] font-bold leading-tight tracking-[-0.02em] text-ink md:text-[34px]">Where it reads from</h2>
              <p className="mt-4 text-[15px] leading-[1.6] text-muted">
                You choose each source and who in your company sees what comes from it. Chatter that never becomes a rule can be removed on a schedule you set.
              </p>
            </div>
            <dl className="grid gap-x-8 gap-y-6 sm:grid-cols-2">
              {SOURCES.map(([title, body]) => (
                <div key={title}>
                  <dt className="text-[16px] font-semibold text-ink">{title}</dt>
                  <dd className="mt-1 text-[15px] leading-[1.6] text-muted">{body}</dd>
                </div>
              ))}
            </dl>
          </div>
        </section>

        <section aria-labelledby="data-title" className="border-t border-hairline bg-surface">
          <div className="mx-auto grid max-w-[1160px] gap-10 px-5 py-20 md:grid-cols-[1fr_1.6fr] md:px-8">
            <h2 id="data-title" className="text-[30px] font-bold leading-tight tracking-[-0.02em] text-ink md:text-[34px]">Your data</h2>
            <ul className="space-y-4 text-[15px] leading-[1.6] text-muted">
              <li><span className="font-semibold text-ink">A deployment of your own.</span> Each company gets its own database and servers; nothing is shared with another customer.</li>
              <li><span className="font-semibold text-ink">AI runs in the United States.</span> Answers and rule extraction use Anthropic&apos;s Claude, and search uses an OpenAI embedding model, both through Microsoft Foundry&apos;s US Data Zone. Your text is processed in the US, and Anthropic and Microsoft act as processors under your agreement with us.</li>
              <li><span className="font-semibold text-ink">Identifiers stay out of AI calls.</span> PAN, Aadhaar, bank account, card, phone and email details are masked before any text reaches the model.</li>
              <li><span className="font-semibold text-ink">Every decision is recorded.</span> Who approved which rule, when, and on what evidence, in an audit log that can be exported in full.</li>
              <li><span className="font-semibold text-ink">You decide what&apos;s kept.</span> Retention periods for questions, notifications and unused content, and erasure of a person or a source on request.</li>
            </ul>
          </div>
        </section>

        <section aria-labelledby="partners-title" className="bg-brand">
          <div className="mx-auto flex max-w-[1160px] flex-col gap-6 px-5 py-16 md:flex-row md:items-center md:justify-between md:px-8">
            <div className="max-w-[620px]">
              <h2 id="partners-title" className="text-[28px] font-bold leading-tight tracking-[-0.02em] text-brand-on">We&apos;re working with a few teams first</h2>
              <p className="mt-3 text-[16px] leading-[1.6] text-brand-on-muted">
                Ruleledger is in early use. We&apos;re looking for finance and shared-services teams whose rules change often and live across documents and
                messages. Tell us about yours.
              </p>
            </div>
            <Link href="/request-access" className="shrink-0 self-start rounded-md bg-surface px-5 py-3 text-[16px] font-semibold text-ink hover:bg-fill md:self-auto">
              Request access
            </Link>
          </div>
        </section>
      </main>
      <Footer />
    </>
  );
}
