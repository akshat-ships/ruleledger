"use client";

import { Bell, BookOpen, ClipboardCheck, FileStack, LogOut, Menu, Search, Settings2, ShieldCheck, Sparkles, Timer, X, type LucideIcon } from "lucide-react";
import { signOut } from "next-auth/react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";

import { cx } from "@/lib/format";

import { isPublicPath, useMe } from "./Me";

interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  roles?: ("employee" | "reviewer" | "owner")[];
  admin?: boolean;  // organization administrators only, whatever their workspace role
}

const NAV: NavItem[] = [
  { href: "/", label: "Ask", icon: Search },
  { href: "/changes", label: "Changes", icon: Bell },
  { href: "/review", label: "Review", icon: ClipboardCheck, roles: ["reviewer", "owner"] },
  { href: "/sources", label: "Sources", icon: FileStack, roles: ["owner"] },
  { href: "/capture", label: "Capture", icon: BookOpen },
  { href: "/insights", label: "Insights", icon: Timer, roles: ["owner"] },
  { href: "/setup", label: "Setup", icon: Settings2, roles: ["owner"] },
  { href: "/admin", label: "Administration", icon: ShieldCheck, admin: true },
];

const ROLE_LABEL = { employee: "Team member", reviewer: "Reviewer", owner: "Process owner" } as const;

function active(pathname: string, href: string) {
  return href === "/" ? pathname === "/" : pathname.startsWith(href);
}

export function Brand() {
  return (
    <span className="flex h-9 w-9 items-center justify-center rounded-xl bg-rose-tint text-rose">
      <Sparkles className="h-[18px] w-[18px]" aria-hidden />
    </span>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { me, admin } = useMe();
  const [open, setOpen] = useState(false);
  const [account, setAccount] = useState(false);
  if (isPublicPath(pathname)) return <>{children}</>;
  const items = NAV.filter((item) => (item.admin ? admin : !item.roles || (me && item.roles.includes(me.role))));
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
        <div className="relative mt-auto">
          <button type="button" aria-label={who ? `Account: ${who}` : "Account"} aria-expanded={account} onClick={() => setAccount(!account)}
            className="flex h-9 w-9 items-center justify-center rounded-full bg-fill font-mono text-[11px] text-ink hover:ring-2 hover:ring-hairline">
            {me?.principal_id.slice(0, 2).toUpperCase() ?? "··"}
          </button>
          {account && (
            <div role="menu" className="absolute bottom-0 left-12 z-30 w-56 rounded-2xl border border-hairline bg-surface p-2 shadow-card">
              {who && <p className="px-2 py-1.5 font-mono text-[11px] text-muted">{who}</p>}
              <button type="button" role="menuitem" onClick={() => signOut({ callbackUrl: "/" })}
                className="flex w-full items-center gap-2 rounded-xl px-2 py-2 text-left text-sm text-ink hover:bg-fill">
                <LogOut className="h-4 w-4" aria-hidden /> Sign out
              </button>
            </div>
          )}
        </div>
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
          <button type="button" onClick={() => signOut({ callbackUrl: "/" })}
            className="flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm font-medium text-muted">
            <LogOut className="h-4 w-4" aria-hidden /> Sign out
          </button>
        </div>
      )}
      <div className="flex min-w-0 flex-1">{children}</div>
    </div>
  );
}
