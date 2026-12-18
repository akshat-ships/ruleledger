import { redirect } from "next/navigation";

import { SignIn } from "@/components/console/Actions";
import { operator } from "@/lib/console";

export default async function Page() {
  if (await operator()) redirect("/console/requests");
  return (
    <main className="mx-auto max-w-[420px] pt-10">
      <h1 className="text-[28px] font-bold tracking-[-0.02em] text-ink">Sign in</h1>
      <p className="mt-2 text-[15px] text-muted">For Rule Ledger operators. Operators are added in the site&apos;s settings.</p>
      <SignIn />
    </main>
  );
}
