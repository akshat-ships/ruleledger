"use client";

import { LogIn } from "lucide-react";
import { signIn } from "next-auth/react";
import { useSearchParams } from "next/navigation";
import { useState } from "react";

import { Wordmark } from "@/components/shell/Logo";
import { Button, Card } from "@/components/ui/Primitives";

/** What went wrong, in words, for the error codes next-auth sends back here. */
const PROBLEM: Record<string, string> = {
  AccessDenied: "Your Microsoft account was not allowed in. Ask your process owner to add you to the workspace.",
  SessionRequired: "Your session ended. Sign in again to carry on where you were.",
  Configuration: "Sign-in is not set up correctly on this server. Tell your Ruleledger administrator.",
  OAuthSignin: "Microsoft sign-in could not start. Try again; if it keeps failing, tell your administrator.",
  OAuthCallback: "Microsoft did not finish the sign-in. Try again.",
  Callback: "Microsoft did not finish the sign-in. Try again.",
  OAuthAccountNotLinked: "This Microsoft account is not linked to Ruleledger. Ask your administrator.",
};

/** Only same-site paths are followed after sign-in, so a link cannot send someone elsewhere. */
function safeReturn(value: string | null): string {
  return value && value.startsWith("/") && !value.startsWith("//") ? value : "/";
}

export function SignInView() {
  const params = useSearchParams();
  const error = params.get("error");
  const back = safeReturn(params.get("callbackUrl"));
  const [busy, setBusy] = useState(false);
  const problem = error ? (PROBLEM[error] ?? "Sign-in did not work. Try again; if it keeps failing, tell your administrator.") : null;

  return (
    <main className="flex min-h-screen items-center justify-center bg-canvas px-4 py-10">
      <div className="w-full max-w-[420px] space-y-8">
        <Wordmark />
        <Card className="space-y-5 p-6">
          <div className="space-y-2">
            <h1 className="font-serif text-[26px] font-semibold leading-tight text-ink">Sign in</h1>
            <p className="text-sm leading-relaxed text-muted">
              Use your work Microsoft account. You will see the rules your process owners have approved for your workspace.
            </p>
          </div>
          {problem && (
            <p role="alert" className="rounded-md border border-correction-line bg-correction-tint px-3 py-2 text-sm text-correction">
              {problem}
            </p>
          )}
          <Button className="w-full justify-center" disabled={busy}
            onClick={() => { setBusy(true); void signIn("azure-ad", { callbackUrl: back }); }}>
            <LogIn className="h-4 w-4" aria-hidden />
            {busy ? "Opening Microsoft sign-in…" : "Sign in with Microsoft"}
          </Button>
        </Card>
        <p className="text-[13px] text-muted">Approving a change for a client? Use the link in the e-mail you received; it needs no account.</p>
      </div>
    </main>
  );
}
