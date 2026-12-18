"use client";

import { useEffect, useState } from "react";

import { api } from "@/lib/client";

/** Sent when "What you sent" has been looked at, so the Capture badge clears at once. */
export const SEEN_EVENT = "rl:proposals-seen";

/** How many of the person's items have news they haven't looked at. Re-read on every page change; 0 when unknown. */
export function useUnseen(pathname: string, signedIn: boolean): number {
  const [count, setCount] = useState(0);
  useEffect(() => {
    if (!signedIn) return;
    let live = true;
    api<{ unseen: number }>("/governance/my-proposals/unseen").then((r) => { if (live) setCount(r.unseen); }, () => { if (live) setCount(0); });
    const clear = () => setCount(0);
    window.addEventListener(SEEN_EVENT, clear);
    return () => { live = false; window.removeEventListener(SEEN_EVENT, clear); };
  }, [pathname, signedIn]);
  return count;
}
