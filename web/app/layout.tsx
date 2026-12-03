import "@fontsource/hanken-grotesk/600.css";
import "@fontsource/hanken-grotesk/700.css";
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import "@fontsource/jetbrains-mono/400.css";
import "@fontsource/jetbrains-mono/500.css";
import "./globals.css";

import type { Metadata } from "next";

import { AppShell } from "@/components/shell/AppShell";
import { MeProvider } from "@/components/shell/Me";
import { ToastProvider } from "@/components/ui/Primitives";

export const metadata: Metadata = { title: "Ruleledger", description: "Your organisation's rules, with their sources." };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <ToastProvider>
          <MeProvider>
            <AppShell>{children}</AppShell>
          </MeProvider>
        </ToastProvider>
      </body>
    </html>
  );
}
