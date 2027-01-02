import type { Metadata } from "next";

import { Footer, Header } from "@/components/Chrome";
import { PRIVACY_VERSION } from "@/lib/validate";

export const metadata: Metadata = { title: "Privacy" };

// Covers this website only. Ruleledger deployments have their own terms and data processing addendum.
// Keep in step with what the code does: lib/store.ts (what is saved, the 180-day deletion) and app/api/requests.
export default function Page() {
  const contact = process.env.NEXT_PUBLIC_CONTACT_EMAIL;
  const updated = new Date(`${PRIVACY_VERSION}T00:00:00Z`).toLocaleDateString("en-IN", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
  return (
    <>
      <Header />
      <main className="mx-auto max-w-[720px] px-5 py-14 md:py-20">
        <h1 className="text-[36px] font-bold leading-tight tracking-[-0.03em] text-ink md:text-[44px]">How we use the details you send</h1>
        <p className="mt-3 text-sm text-muted">Last updated {updated}</p>
        <div className="mt-8 space-y-8 text-[16px] leading-[1.7] text-muted [&_h2]:mb-2 [&_h2]:text-[19px] [&_h2]:font-semibold [&_h2]:text-ink">
          <section>
            <h2>Who we are</h2>
            <p>This website is run by Rule Ledger, which makes Ruleledger. This notice covers only this website and its request-access form. Companies that
              use Ruleledger agree separate terms covering their own data.</p>
          </section>
          <section>
            <h2>What we collect</h2>
            <p>When you request access: your name, work email, company, role, company size, the team that would use Ruleledger, whether your company uses
              Microsoft 365 or Google Workspace, anything you write in the message box, and the date and version of this notice you agreed to. We also keep
              a scrambled code made from your network address (not the address itself) so we can stop the form being flooded.</p>
            <p className="mt-2">This website sets no tracking or analytics cookies, and nothing on it loads from other companies&apos; servers.</p>
          </section>
          <section>
            <h2>Why</h2>
            <p>Only to decide whether Ruleledger is a fit for your team and to reply to you about it. We don&apos;t sell these details, use them for
              advertising, or add you to a mailing list.</p>
          </section>
          <section>
            <h2>Who can see them</h2>
            <p>The Rule Ledger team members who review requests. The site and its database are hosted by Vercel and Neon, who store them for us and may do so
              outside India. When a request arrives, we may post your company&apos;s name, size and email suite to our own team chat so someone looks
              at it; your name, email address and message are not included.</p>
          </section>
          <section>
            <h2>How long we keep them</h2>
            <p>If we decide not to go ahead, we delete your request 180 days after that decision. If we go ahead, we keep it while we&apos;re working
              together and for as long as the law requires after that.</p>
          </section>
          <section>
            <h2>Your choices</h2>
            <p>You can ask to see, correct or delete what you sent, or withdraw your agreement to our using it, at any time.
              {contact ? <> Write to <a className="font-medium text-accent underline underline-offset-4" href={`mailto:${contact}`}>{contact}</a>.</> :
                " Reply to any email from us."}{" "}
              If you&apos;re not satisfied with our answer, you can complain to the Data Protection Board of India.</p>
          </section>
        </div>
      </main>
      <Footer />
    </>
  );
}
