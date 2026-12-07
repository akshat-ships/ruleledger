import "@fontsource/public-sans/400.css";
import "@fontsource/public-sans/500.css";
import "@fontsource/public-sans/600.css";
import "@fontsource/source-serif-4/400.css";
import "@fontsource/source-serif-4/400-italic.css";
import "@fontsource/source-serif-4/600.css";
import "./globals.css";

import type { Metadata } from "next";

import { AppShell } from "@/components/shell/AppShell";
import { MeProvider } from "@/components/shell/Me";
import { THEME_SCRIPT } from "@/components/shell/Theme";
import { ToastProvider } from "@/components/ui/Primitives";

export const metadata: Metadata = { title: "Ruleledger", description: "Your organisation's rules, with their sources." };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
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
