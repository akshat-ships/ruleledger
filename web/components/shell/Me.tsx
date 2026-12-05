"use client";

import { usePathname } from "next/navigation";
import { createContext, useContext, useEffect, useState } from "react";

import { api } from "@/lib/client";
import type { Me } from "@/lib/types";

/** Pages for people without an account (a client approving one change by link). */
export const isPublicPath = (pathname: string | null) => pathname === "/approve";

const MeContext = createContext<{ me: Me | null; failed: boolean }>({ me: null, failed: false });

/** The signed-in person's role in this workspace, used only to choose which pages to show. */
export function MeProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<{ me: Me | null; failed: boolean }>({ me: null, failed: false });
  const pathname = usePathname();
  const signedIn = !isPublicPath(pathname);
  useEffect(() => {
    if (!signedIn) return;  // the client approval page has no account behind it
    api<Me>("/me").then((me) => setState({ me, failed: false }), () => setState({ me: null, failed: true }));
  }, [signedIn]);
  return <MeContext.Provider value={state}>{children}</MeContext.Provider>;
}

export function useMe() {
  return useContext(MeContext);
}
