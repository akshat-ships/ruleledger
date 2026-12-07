import type { Metadata } from "next";
import { Suspense } from "react";

import { SignInView } from "@/components/signin/SignInView";

export const metadata: Metadata = { title: "Sign in · Ruleledger", robots: { index: false, follow: false } };

export default function SignInPage() {
  return (
    <Suspense>
      <SignInView />
    </Suspense>
  );
}
