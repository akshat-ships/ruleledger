"use client";

import { ClipboardCheck } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useState } from "react";

import { Approvals } from "@/components/review/Approvals";
import { Assigned } from "@/components/review/Assigned";
import { Health } from "@/components/review/Health";
import { ProposalsAndUnchecked } from "@/components/review/Proposals";
import { Queue } from "@/components/review/Queue";
import { Submissions } from "@/components/review/Submissions";
import { useMe } from "@/components/shell/Me";
import { Tabs } from "@/components/ui/Fields";
import { Empty, PageHeader } from "@/components/ui/Primitives";

type Tab = "assigned" | "approvals" | "proposals" | "health" | "submissions" | "queue";

export function ReviewView() {
  const { me } = useMe();
  // E-mailed approval reminders link to ?tab=approvals.
  const [tab, setTab] = useState<Tab>(useSearchParams().get("tab") === "approvals" ? "approvals" : "assigned");
  const owner = me?.role === "owner";
  if (me && me.role === "employee") return <div className="w-full px-4 py-6 md:px-10"><Empty icon={ClipboardCheck} title="Reviews are for reviewers and process owners" /></div>;
  return (
    <main className="w-full min-w-0 px-4 py-6 md:px-8 md:py-7">
      <div className="max-w-[1240px]">
        <PageHeader title="Review">Decide what becomes a rule. Every decision is kept with who made it and why.</PageHeader>
        <Tabs value={tab} onChange={setTab} tabs={[
          { value: "assigned", label: "Assigned to you" },
          { value: "approvals", label: "Approvals" },
          ...(owner ? [{ value: "proposals" as Tab, label: "Found in sources" }, { value: "health" as Tab, label: "Rule health" },
            { value: "submissions" as Tab, label: "Answers and know-how" },
            { value: "queue" as Tab, label: "Deadlines" }] : []),
        ]} />
        {tab === "assigned" && <Assigned />}
        {tab === "approvals" && <Approvals />}
        {tab === "proposals" && owner && <ProposalsAndUnchecked />}
        {tab === "health" && owner && <Health />}
        {tab === "submissions" && owner && <Submissions />}
        {tab === "queue" && owner && <Queue />}
      </div>
    </main>
  );
}
