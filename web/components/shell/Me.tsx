"use client";

import { getSession } from "next-auth/react";
import { usePathname } from "next/navigation";
import { createContext, useContext, useEffect, useState } from "react";

import { adminApi, api } from "@/lib/client";
import type { Me } from "@/lib/types";

/** Pages for people without an account (a client approving one change by link). */
export const isPublicPath = (pathname: string | null) => pathname === "/approve" || pathname === "/signin";

const MeContext = createContext<{ me: Me | null; failed: boolean; admin: boolean; name: string | null }>({ me: null, failed: false, admin: false, name: null });

/** The signed-in person's role in this workspace, used only to choose which pages to show. */
export function MeProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<{ me: Me | null; failed: boolean }>({ me: null, failed: false });
  const [admin, setAdmin] = useState(false);
  const [name, setName] = useState<string | null>(null);
  const pathname = usePathname();
  const signedIn = !isPublicPath(pathname);
  useEffect(() => {
    if (!signedIn) return;  // the client approval page has no account behind it
    api<Me>("/me").then((me) => setState({ me, failed: false }), () => setState({ me: null, failed: true }));
    // Organization administrators are granted by the operator; anyone else gets 403 (or 404 where it is not set up).
    adminApi<{ principal_id: string }>("/me").then(() => setAdmin(true), () => setAdmin(false));
    // The person's name as Microsoft gave it at sign-in (the session holds the name and nothing else).
    getSession().then((s) => setName(s?.user?.name?.trim() || null), () => setName(null));
  }, [signedIn]);
  return <MeContext.Provider value={{ ...state, admin, name }}>{children}</MeContext.Provider>;
}

export function useMe() {
  return useContext(MeContext);
}
