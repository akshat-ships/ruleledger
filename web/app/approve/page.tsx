import type { Metadata } from "next";

import { ApproveView } from "@/components/approve/ApproveView";

export const metadata: Metadata = { title: "Approve a rule change · Ruleledger", referrer: "no-referrer", robots: { index: false, follow: false } };

export default function ApprovePage() {
  return <ApproveView />;
}
