import type { Metadata } from "next";

import { Footer, Header } from "@/components/Chrome";
import { RequestForm } from "@/components/RequestForm";

export const metadata: Metadata = { title: "Request access" };

export default function Page() {
  return (
    <>
      <Header cta={false} />
      <main className="mx-auto grid max-w-[1160px] gap-12 px-5 py-14 md:grid-cols-[1fr_1.3fr] md:px-8 md:py-20">
        <div className="max-w-[440px]">
          <h1 className="text-[36px] font-bold leading-tight tracking-[-0.03em] text-ink md:text-[44px]">Request access</h1>
          <p className="mt-5 text-[17px] leading-[1.6] text-muted">
            We&apos;re setting Ruleledger up with a small number of teams. Tell us who you are and where your rules live; we read every request and reply by email.
          </p>
          <p className="mt-5 text-[15px] leading-[1.6] text-muted">
            If it&apos;s a fit, we&apos;ll set up a call, agree terms, and set up a deployment of your own connected to your Microsoft 365 or Google Workspace.
          </p>
          <p className="mt-5 text-[15px] leading-[1.6] text-muted">
            People sign in to Ruleledger with their Microsoft 365 work accounts, so your company needs Microsoft 365 for now, even if some sources are in Google
            Workspace or Slack.
          </p>
        </div>
        <RequestForm />
      </main>
      <Footer />
    </>
  );
}
