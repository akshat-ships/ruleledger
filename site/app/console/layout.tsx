import type { Metadata } from "next";
import Link from "next/link";

import { SignOut } from "@/components/console/Actions";
import { Wordmark } from "@/components/Logo";
import { operator } from "@/lib/console";

export const metadata: Metadata = { title: "Console", robots: { index: false, follow: false } };
export const dynamic = "force-dynamic";

export default async function ConsoleLayout({ children }: { children: React.ReactNode }) {
  const who = await operator();
  return (
    <div className="min-h-screen bg-canvas">
      <header className="bg-brand">
        <div className="mx-auto flex h-14 max-w-[1160px] items-center justify-between gap-4 px-5 md:px-8">
          <Link href={who ? "/console/requests" : "/console"} className="flex items-center gap-3 rounded-md">
            <Wordmark onBrand />
            <span className="text-[15px] font-medium text-brand-on-muted">Console</span>
          </Link>
          {who && (
            <div className="flex items-center gap-4">
              <span className="hidden text-sm text-brand-on-muted sm:inline">{who}</span>
              <SignOut />
            </div>
          )}
        </div>
      </header>
      <div className="mx-auto max-w-[1160px] px-5 py-8 md:px-8">{children}</div>
    </div>
  );
}
