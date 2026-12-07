"use client";

import { usePathname } from "next/navigation";
import { createContext, useContext, useEffect, useState } from "react";

import { adminApi, api } from "@/lib/client";
import type { Me } from "@/lib/types";

/** Pages for people without an account (a client approving one change by link). */
export const isPublicPath = (pathname: string | null) => pathname === "/approve" || pathname === "/signin";

const MeContext = createContext<{ me: Me | null; failed: boolean; admin: boolean }>({ me: null, failed: false, admin: false });

/** The signed-in person's role in this workspace, used only to choose which pages to show. */
export function MeProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<{ me: Me | null; failed: boolean }>({ me: null, failed: false });
  const [admin, setAdmin] = useState(false);
  const pathname = usePathname();
  const signedIn = !isPublicPath(pathname);
  useEffect(() => {
    if (!signedIn) return;  // the client approval page has no account behind it
    api<Me>("/me").then((me) => setState({ me, failed: false }), () => setState({ me: null, failed: true }));
    // Organization administrators are granted by the operator; anyone else gets 403 (or 404 where it is not set up).
    adminApi<{ principal_id: string }>("/me").then(() => setAdmin(true), () => setAdmin(false));
  }, [signedIn]);
  return <MeContext.Provider value={{ ...state, admin }}>{children}</MeContext.Provider>;
}

export function useMe() {
  return useContext(MeContext);
}
