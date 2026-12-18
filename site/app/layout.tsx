import "@fontsource/figtree/400.css";
import "@fontsource/figtree/500.css";
import "@fontsource/figtree/600.css";
import "@fontsource/figtree/700.css";
import "./globals.css";

import type { Metadata } from "next";

const THEME = `(function(){try{document.documentElement.classList.toggle("dark",matchMedia("(prefers-color-scheme: dark)").matches)}catch(e){}})();`;

export const metadata: Metadata = {
  metadataBase: new URL(process.env.SITE_URL ?? "https://nekora.app"),
  title: { default: "Ruleledger: which rule applies, with its source", template: "%s · Ruleledger" },
  description: "Ruleledger reads your SOPs, policies and the email and Teams threads where rules change, and answers with the exact passage, for today or any earlier date.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
