"use client";

import { Timer } from "lucide-react";
import { useState } from "react";

import { AnswerTrustView } from "@/components/insights/AnswerTrustView";
import { LeadTimeView } from "@/components/insights/LeadTimeView";
import { QuestionsAsked } from "@/components/insights/QuestionsAsked";
import { ValueView } from "@/components/insights/ValueView";
import { useMe } from "@/components/shell/Me";
import { Tabs } from "@/components/ui/Fields";
import { Empty, PageHeader } from "@/components/ui/Primitives";

type Tab = "value" | "lead" | "answers" | "questions";

const TITLE: Record<Tab, string> = { value: "What Ruleledger did for the team, and how it compares with before.", lead: "How long rule changes take, from first message to published.", answers: "Whether people can trust the answers.", questions: "What people ask, and what that says about missing rules." };

/** Owner insights: how long changes take, whether answers are trusted, and what people keep asking. */
export function InsightsView() {
  const { me } = useMe();
  const [tab, setTab] = useState<Tab>("value");
  return (
    <main className="w-full min-w-0 px-4 py-6 md:px-8 md:py-7">
      <div className="max-w-[1240px]">
      {me && me.role !== "owner" ? <Empty icon={Timer} title="For process owners">Insights are shown to process owners.</Empty> : <>
      <PageHeader title="Insights">{TITLE[tab]}</PageHeader>
      <Tabs value={tab} onChange={setTab} tabs={[{ value: "value", label: "Value" }, { value: "lead", label: "Lead time" }, { value: "answers", label: "Answers" }, { value: "questions", label: "Questions people asked" }]} />
      {tab === "value" ? <ValueView /> : tab === "lead" ? <LeadTimeView embedded /> : tab === "answers" ? <AnswerTrustView /> : <QuestionsAsked />}
      </>}
      </div>
    </main>
  );
}
