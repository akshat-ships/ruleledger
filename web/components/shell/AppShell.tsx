"use client";

import { Bell, BookOpen, ClipboardCheck, FileStack, Menu, Search, Settings2, Sparkles, X, type LucideIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";

import { cx } from "@/lib/format";

import { useMe } from "./Me";

interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  roles?: ("employee" | "reviewer" | "owner")[];
}

const NAV: NavItem[] = [
  { href: "/", label: "Ask", icon: Search },
  { href: "/changes", label: "Changes", icon: Bell },
  { href: "/review", label: "Review", icon: ClipboardCheck, roles: ["reviewer", "owner"] },
  { href: "/sources", label: "Sources", icon: FileStack, roles: ["owner"] },
  { href: "/capture", label: "Capture", icon: BookOpen },
  { href: "/setup", label: "Setup", icon: Settings2, roles: ["owner"] },
];

const ROLE_LABEL = { employee: "Team member", reviewer: "Reviewer", owner: "Process owner" } as const;

function active(pathname: string, href: string) {
  return href === "/" ? pathname === "/" : pathname.startsWith(href);
}

function Brand() {
  return (
    <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-rose-tint text-rose">
      <Sparkles className="h-[18px] w-[18px]" aria-hidden />
    </span>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { me } = useMe();
  const [open, setOpen] = useState(false);
  const items = NAV.filter((item) => !item.roles || (me && item.roles.includes(me.role)));
  const who = me ? `${me.principal_id} · ${ROLE_LABEL[me.role]}` : "";

  return (
    <div className="mx-auto flex min-h-screen w-full max-w-[1440px] flex-col md:flex-row">
      <nav aria-label="Main" className="sticky top-0 hidden h-screen w-16 shrink-0 flex-col items-center gap-2 border-r border-hairline bg-surface py-4 md:flex">
        <Link href="/" aria-label="Ruleledger home" className="mb-4">
          <Brand />
        </Link>
        {items.map(({ href, label, icon: Icon }) => (
          <Link
            key={href}
            href={href}
            aria-label={label}
            aria-current={active(pathname, href) ? "page" : undefined}
            title={label}
            className={cx(
              "relative flex h-10 w-10 items-center justify-center rounded-xl hover:bg-fill",
              active(pathname, href) ? "text-ink" : "text-muted",
            )}
          >
            {active(pathname, href) && <span className="absolute -left-3 top-2 h-6 w-0.5 rounded-full bg-rose" aria-hidden />}
            <Icon className="h-5 w-5" aria-hidden />
          </Link>
        ))}
        <span className="mt-auto flex h-9 w-9 items-center justify-center rounded-full bg-fill font-mono text-[11px] text-ink" title={who}>
          {me?.principal_id.slice(0, 2).toUpperCase() ?? "··"}
        </span>
      </nav>

      <header className="sticky top-0 z-20 flex h-14 items-center justify-between border-b border-hairline bg-surface px-4 md:hidden">
        <Link href="/" aria-label="Ruleledger home" className="flex items-center gap-2">
          <Brand />
          <span className="font-display text-base font-semibold">Ruleledger</span>
        </Link>
        <button type="button" aria-label={open ? "Close menu" : "Open menu"} aria-expanded={open} onClick={() => setOpen(!open)}
          className="flex h-10 w-10 items-center justify-center rounded-xl text-ink hover:bg-fill">
          {open ? <X className="h-5 w-5" aria-hidden /> : <Menu className="h-5 w-5" aria-hidden />}
        </button>
      </header>
      {open && (
        <div className="border-b border-hairline bg-surface px-4 pb-3 md:hidden">
          {items.map(({ href, label, icon: Icon }) => (
            <Link key={href} href={href} onClick={() => setOpen(false)}
              className={cx("flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium", active(pathname, href) ? "bg-fill text-ink" : "text-muted")}>
              <Icon className="h-4 w-4" aria-hidden />
              {label}
            </Link>
          ))}
          {who && <p className="px-3 pt-2 font-mono text-[11px] text-muted">{who}</p>}
        </div>
      )}
      <div className="flex min-w-0 flex-1">{children}</div>
    </div>
  );
}
