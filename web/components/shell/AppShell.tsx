"use client";

import { Bell, BookOpen, ClipboardCheck, FileStack, LogOut, Menu, Search, Settings2, ShieldCheck, Timer, X, type LucideIcon } from "lucide-react";
import { signOut } from "next-auth/react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { cx } from "@/lib/format";

import { LogoMark, Wordmark } from "./Logo";
import { isPublicPath, useMe } from "./Me";
import { ThemeChoice } from "./Theme";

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
  return <LogoMark className="h-8 w-8" />;
}

function NavLink({ href, label, icon: Icon, current, onClick }: NavItem & { current: boolean; onClick?: () => void }) {
  return (
    <Link href={href} onClick={onClick} aria-current={current ? "page" : undefined}
      className={cx("flex items-center gap-3 rounded-md px-3 py-2 text-[14px] font-medium",
        current ? "bg-accent-tint text-accent" : "text-muted hover:bg-fill hover:text-ink")}>
      <Icon className="h-[18px] w-[18px]" aria-hidden />
      {label}
    </Link>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { me, admin } = useMe();
  const [open, setOpen] = useState(false);
  const [account, setAccount] = useState(false);
  const accountBox = useRef<HTMLDivElement>(null);
  const accountButton = useRef<HTMLButtonElement>(null);

  // Escape closes whichever menu is open; a click elsewhere closes the account panel.
  useEffect(() => {
    if (!account && !open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (account) { setAccount(false); accountButton.current?.focus(); }
      setOpen(false);
    };
    const onPointer = (event: PointerEvent) => {
      if (account && accountBox.current && !accountBox.current.contains(event.target as Node)) setAccount(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointer);
    return () => { document.removeEventListener("keydown", onKey); document.removeEventListener("pointerdown", onPointer); };
  }, [account, open]);

  // Moving to another page closes the menus.
  const [shownPath, setShownPath] = useState(pathname);
  if (shownPath !== pathname) { setShownPath(pathname); setAccount(false); setOpen(false); }
  if (isPublicPath(pathname)) return <>{children}</>;
  const items = NAV.filter((item) => (item.admin ? admin : !item.roles || (me && item.roles.includes(me.role))));
  const role = me ? ROLE_LABEL[me.role] : "";

  return (
    <div className="flex min-h-screen w-full flex-col md:flex-row">
      <a href="#content" className="sr-only z-50 rounded-md bg-surface px-3 py-2 text-sm font-medium text-ink focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:shadow-lg">
        Skip to content
      </a>
      <nav aria-label="Main" className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col border-r border-hairline bg-surface px-3 py-5 md:flex">
        <Link href="/" aria-label="Ruleledger home" className="mb-7 px-2">
          <Wordmark />
        </Link>
        <div className="flex flex-col gap-0.5">
          {items.map((item) => <NavLink key={item.href} {...item} current={active(pathname, item.href)} />)}
        </div>
        <div ref={accountBox} className="relative mt-auto border-t border-hairline pt-3">
          <button ref={accountButton} type="button" aria-controls="account-panel" aria-label={me ? `Account: ${me.principal_id}, ${role}` : "Account"} aria-expanded={account} onClick={() => setAccount(!account)}
            className="flex w-full items-center gap-3 rounded-md px-2 py-2 text-left hover:bg-fill">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-fill text-[12px] font-semibold text-ink">
              {me?.principal_id.slice(0, 2).toUpperCase() ?? ""}
            </span>
            <span className="min-w-0">
              <span className="block truncate text-[14px] font-medium text-ink">{me?.principal_id ?? "Signing in"}</span>
              <span className="block truncate text-[12px] text-muted">{role}</span>
            </span>
          </button>
          {account && (
            <div id="account-panel" role="group" aria-label="Account" className="absolute bottom-14 left-0 z-30 w-full rounded-lg border border-hairline bg-surface p-2 shadow-lg shadow-ink/10">
              <p className="px-2 pb-1.5 pt-1 text-[12px] font-medium text-muted">Appearance</p>
              <div className="px-2 pb-2"><ThemeChoice /></div>
              <button type="button" onClick={() => signOut({ callbackUrl: "/" })}
                className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left text-sm text-ink hover:bg-fill">
                <LogOut className="h-4 w-4" aria-hidden /> Sign out
              </button>
            </div>
          )}
        </div>
      </nav>

      <header className="sticky top-0 z-20 flex h-14 items-center justify-between border-b border-hairline bg-surface px-4 md:hidden">
        <Link href="/" aria-label="Ruleledger home"><Wordmark /></Link>
        <button type="button" aria-label={open ? "Close menu" : "Open menu"} aria-expanded={open} aria-controls="mobile-menu" onClick={() => setOpen(!open)}
          className="flex h-10 w-10 items-center justify-center rounded-md text-ink hover:bg-fill">
          {open ? <X className="h-5 w-5" aria-hidden /> : <Menu className="h-5 w-5" aria-hidden />}
        </button>
      </header>
      {open && (
        <div id="mobile-menu" className="space-y-0.5 border-b border-hairline bg-surface px-3 pb-3 pt-2 md:hidden">
          {items.map((item) => <NavLink key={item.href} {...item} current={active(pathname, item.href)} onClick={() => setOpen(false)} />)}
          <div className="mt-2 border-t border-hairline px-3 pt-3">
            {me && <p className="text-[13px] text-muted">{me.principal_id}, {role}</p>}
            <div className="mt-2 max-w-[12rem]"><ThemeChoice /></div>
          </div>
          <button type="button" onClick={() => signOut({ callbackUrl: "/" })}
            className="flex w-full items-center gap-3 rounded-md px-3 py-2.5 text-left text-sm font-medium text-muted">
            <LogOut className="h-4 w-4" aria-hidden /> Sign out
          </button>
        </div>
      )}
      <div id="content" tabIndex={-1} className="flex min-w-0 flex-1 outline-none">{children}</div>
    </div>
  );
}
