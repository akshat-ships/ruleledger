"use client";

import { createContext, useContext, useEffect, useState } from "react";

import { api } from "@/lib/client";
import type { Me } from "@/lib/types";

const MeContext = createContext<{ me: Me | null; failed: boolean }>({ me: null, failed: false });

/** The signed-in person's role in this workspace, used only to choose which pages to show. */
export function MeProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<{ me: Me | null; failed: boolean }>({ me: null, failed: false });
  useEffect(() => {
    api<Me>("/me").then((me) => setState({ me, failed: false }), () => setState({ me: null, failed: true }));
  }, []);
  return <MeContext.Provider value={state}>{children}</MeContext.Provider>;
}

export function useMe() {
  return useContext(MeContext);
}
