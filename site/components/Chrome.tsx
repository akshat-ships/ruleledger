import Link from "next/link";

import { Wordmark } from "@/components/Logo";

export function Header({ cta = true }: { cta?: boolean }) {
  return (
    <header className="border-b border-hairline bg-surface">
      <div className="mx-auto flex h-16 max-w-[1160px] items-center justify-between px-5 md:px-8">
        <Link href="/" aria-label="Ruleledger home" className="rounded-md"><Wordmark /></Link>
        {cta && (
          <Link href="/request-access" className="rounded-md bg-accent px-4 py-2 text-[15px] font-semibold text-accent-on hover:bg-accent-hover">
            Request access
          </Link>
        )}
      </div>
    </header>
  );
}

export function Footer() {
  const contact = process.env.NEXT_PUBLIC_CONTACT_EMAIL;
  return (
    <footer className="border-t border-hairline bg-surface">
      <div className="mx-auto flex max-w-[1160px] flex-col gap-3 px-5 py-8 text-sm text-muted md:flex-row md:items-center md:justify-between md:px-8">
        <p>© {new Date().getFullYear()} Rule Ledger</p>
        <nav aria-label="Footer" className="flex flex-wrap gap-x-6 gap-y-2">
          <Link href="/privacy" className="hover:text-ink">Privacy</Link>
          <Link href="/request-access" className="hover:text-ink">Request access</Link>
          {contact && <a href={`mailto:${contact}`} className="hover:text-ink">{contact}</a>}
        </nav>
      </div>
    </footer>
  );
}
