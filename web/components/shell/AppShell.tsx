"use client";

import { ArrowRightLeft, BookOpen, ClipboardCheck, FileStack, LogOut, Menu, Search, Settings2, ShieldCheck, Timer, X, type LucideIcon } from "lucide-react";
import { signOut } from "next-auth/react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { cx } from "@/lib/format";
import { useUnseen } from "@/lib/updates";

import { Wordmark } from "./Logo";
import { isPublicPath, useMe } from "./Me";
import { ThemeChoice } from "./Theme";

interface NavItem {
  href: string;
  label: string;
  short?: string;  // the rail's visible label when the full one does not fit; the full label stays the link's name
  icon: LucideIcon;
  roles?: ("employee" | "reviewer" | "owner")[];
  admin?: boolean;  // organization administrators only, whatever their workspace role
}

const NAV: NavItem[] = [
  { href: "/", label: "Ask", icon: Search },
  { href: "/changes", label: "Changes", icon: ArrowRightLeft },
  { href: "/review", label: "Review", icon: ClipboardCheck, roles: ["reviewer", "owner"] },
  { href: "/sources", label: "Sources", icon: FileStack, roles: ["owner"] },
  { href: "/capture", label: "Capture", icon: BookOpen },
  { href: "/insights", label: "Insights", icon: Timer, roles: ["owner"] },
  { href: "/setup", label: "Setup", icon: Settings2, roles: ["owner"] },
  { href: "/admin", label: "Administration", short: "Admin", icon: ShieldCheck, admin: true },
];

const ROLE_LABEL = { employee: "Team member", reviewer: "Reviewer", owner: "Process owner" } as const;

/** The event the app bar's search sends to the Ask page when it is already open. */
export const ASK_EVENT = "rl:ask";

function active(pathname: string, href: string) {
  return href === "/" ? pathname === "/" : pathname.startsWith(href);
}

function initials(name: string) {
  const parts = name.replace(/[^A-Za-z0-9 ]+/g, " ").trim().split(/\s+/);
  return ((parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? parts[0]?.[1] ?? "")).toUpperCase();
}

/** Teams-style rail item: icon over a short label, a navy bar marks the current page. */
/** A count of news on a page's own items, shown on its link. */
function Badge({ count }: { count: number }) {
  if (!count) return null;
  return <span aria-hidden className="absolute right-3 top-1.5 min-w-[16px] rounded-full bg-signal-tint px-1 text-center text-[10px] font-bold leading-4 text-signal-ink ring-1 ring-signal">{count > 9 ? "9+" : count}</span>;
}

const withNews = (label: string, count: number) => (count ? `${label}, ${count} ${count === 1 ? "update" : "updates"} on what you sent` : label);

function RailLink({ href, label, short, icon: Icon, current, news = 0 }: NavItem & { current: boolean; news?: number }) {
  return (
    <Link href={href} aria-current={current ? "page" : undefined} aria-label={short || news ? withNews(label, news) : undefined}
      className={cx("relative flex w-full flex-col items-center gap-1 rounded-md px-1 py-2.5 text-[11px] leading-none",
        current ? "font-semibold text-accent" : "text-muted hover:bg-fill hover:text-ink")}>
      {current && <span aria-hidden className="absolute bottom-2.5 left-0 top-2.5 w-[3px] rounded-r bg-accent" />}
      <Icon className="h-5 w-5" strokeWidth={current ? 2 : 1.6} aria-hidden />
      {short ?? label}
      <Badge count={news} />
    </Link>
  );
}

function MenuLink({ href, label, icon: Icon, current, onClick, news = 0 }: NavItem & { current: boolean; onClick?: () => void; news?: number }) {
  return (
    <Link href={href} onClick={onClick} aria-current={current ? "page" : undefined} aria-label={news ? withNews(label, news) : undefined}
      className={cx("flex items-center gap-3 rounded-md px-3 py-2.5 text-[14px] font-medium",
        current ? "bg-accent-tint text-accent" : "text-muted hover:bg-fill hover:text-ink")}>
      <Icon className="h-[18px] w-[18px]" aria-hidden />
      {label}
      {news > 0 && <span aria-hidden className="ml-auto min-w-[18px] rounded-full bg-signal-tint px-1.5 text-center text-[11px] font-bold leading-[18px] text-signal-ink ring-1 ring-signal">{news > 9 ? "9+" : news}</span>}
    </Link>
  );
}

/** Ask from anywhere: the app bar's search box sends the question to the Ask page. */
function AskBox({ pathname }: { pathname: string }) {
  const router = useRouter();
  const [text, setText] = useState("");
  return (
    <form role="search" className="hidden w-full max-w-[520px] md:block" onSubmit={(e) => {
      e.preventDefault();
      const q = text.trim();
      if (!q) return;
      setText("");
      if (pathname === "/") window.dispatchEvent(new CustomEvent(ASK_EVENT, { detail: q }));
      else router.push(`/?q=${encodeURIComponent(q)}`);
    }}>
      <label className="flex h-8 items-center gap-2 rounded-md bg-surface px-3 text-muted focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-brand-on">
        <Search className="h-4 w-4 shrink-0" aria-hidden />
        <span className="sr-only">Ask a question about your rules</span>
        <input value={text} onChange={(e) => setText(e.target.value)} maxLength={1000} placeholder="Ask a question about your rules"
          className="w-full bg-transparent text-[13px] text-ink placeholder:text-muted focus:outline-none" />
      </label>
    </form>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { me, admin, name: signedInName } = useMe();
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
  const news = useUnseen(pathname, !isPublicPath(pathname));
  if (isPublicPath(pathname)) return <>{children}</>;
  const items = NAV.filter((item) => (item.admin ? admin : !item.roles || (me && item.roles.includes(me.role))));
  const role = me ? ROLE_LABEL[me.role] : "";
  const name = signedInName ?? me?.principal_id ?? "";

  return (
    <div className="flex min-h-screen w-full flex-col">
      <a href="#content" className="sr-only z-50 rounded-md bg-surface px-3 py-2 text-sm font-medium text-ink focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:shadow-float">
        Skip to content
      </a>

      <header className="sticky top-0 z-30 flex h-12 shrink-0 items-center gap-3 bg-brand px-3 text-brand-on md:gap-5 md:px-4">
        <button type="button" aria-label={open ? "Close menu" : news ? `Open menu, ${news} ${news === 1 ? "update" : "updates"} on what you sent` : "Open menu"} aria-expanded={open} aria-controls="mobile-menu" onClick={() => setOpen(!open)}
          className="relative flex h-9 w-9 items-center justify-center rounded-md hover:bg-brand-raised focus-visible:outline-brand-on md:hidden">
          {open ? <X className="h-5 w-5" aria-hidden /> : <Menu className="h-5 w-5" aria-hidden />}
          {!open && news > 0 && <span aria-hidden className="absolute right-1 top-1 h-2 w-2 rounded-full bg-signal ring-2 ring-brand" />}
        </button>
        <Link href="/" aria-label="Ruleledger home" className="rounded-md focus-visible:outline-brand-on"><Wordmark onBrand /></Link>
        <div className="flex min-w-0 flex-1 justify-center"><AskBox pathname={pathname} /></div>
        <div ref={accountBox} className="relative">
          <button ref={accountButton} type="button" aria-controls="account-panel" aria-label={me ? `Account: ${name}, ${role}` : "Account"} aria-expanded={account} onClick={() => setAccount(!account)}
            className="flex h-8 w-8 items-center justify-center rounded-full bg-surface text-[12px] font-bold text-accent ring-2 ring-signal focus-visible:outline-brand-on">
            {initials(name) || "·"}
          </button>
          {account && (
            <div id="account-panel" role="group" aria-label="Account" className="absolute right-0 top-11 z-40 w-72 rounded-lg bg-surface p-2 text-ink shadow-float">
              <div className="border-b border-hairline px-2 pb-2.5 pt-1">
                <p className="truncate text-[14px] font-semibold">{name || "Signing in"}</p>
                <p className="text-[12px] text-muted">{role}</p>
              </div>
              <p className="px-2 pb-1.5 pt-2.5 text-[12px] font-medium text-muted">Appearance</p>
              <div className="px-2 pb-2"><ThemeChoice /></div>
              <button type="button" onClick={() => signOut({ callbackUrl: "/" })}
                className="flex w-full items-center gap-2 rounded-md px-2 py-2 text-left text-sm text-ink hover:bg-fill">
                <LogOut className="h-4 w-4" aria-hidden /> Sign out
              </button>
            </div>
          )}
        </div>
      </header>

      {open && (
        <div id="mobile-menu" className="space-y-0.5 border-b border-hairline bg-surface px-3 pb-3 pt-2 md:hidden">
          {items.map((item) => <MenuLink key={item.href} {...item} current={active(pathname, item.href)} onClick={() => setOpen(false)} news={item.href === "/capture" ? news : 0} />)}
          <div className="mt-2 border-t border-hairline px-3 pt-3">
            {me && <p className="text-[13px] text-muted">{name}, {role}</p>}
            <div className="mt-2 max-w-[12rem]"><ThemeChoice /></div>
          </div>
          <button type="button" onClick={() => signOut({ callbackUrl: "/" })}
            className="flex w-full items-center gap-3 rounded-md px-3 py-2.5 text-left text-sm font-medium text-muted">
            <LogOut className="h-4 w-4" aria-hidden /> Sign out
          </button>
        </div>
      )}

      <div className="flex min-h-0 flex-1">
        <nav aria-label="Main" className="sticky top-12 hidden h-[calc(100vh-3rem)] w-[76px] shrink-0 flex-col items-center gap-0.5 border-r border-hairline bg-surface px-1.5 py-2 md:flex">
          {items.filter((item) => !item.admin).map((item) => <RailLink key={item.href} {...item} current={active(pathname, item.href)} news={item.href === "/capture" ? news : 0} />)}
          <div className="mt-auto w-full">
            {items.filter((item) => item.admin).map((item) => <RailLink key={item.href} {...item} current={active(pathname, item.href)} />)}
          </div>
        </nav>
        <div id="content" tabIndex={-1} className="flex min-w-0 flex-1 outline-none">{children}</div>
      </div>
    </div>
  );
}
