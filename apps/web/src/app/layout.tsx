import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";
import { BackendStatusBanner } from "@/components/backend-status-banner";
import { DemoBanner } from "@/components/demo-banner";
import { NavBar } from "@/components/nav-bar";

export const metadata: Metadata = {
  title: "Plumbline — Codebase answers you can verify",
  description:
    "Architecture investigator for unfamiliar repositories. Every claim is verified against a pinned commit SHA.",
  icons: {
    icon: [{ url: "/plumbline-logo.svg?v=2", type: "image/svg+xml" }],
    shortcut: ["/plumbline-logo.svg?v=2"],
  },
};

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="en">
      <head>
        <link rel="icon" href="/plumbline-logo.svg?v=2" type="image/svg+xml" />
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="anonymous" />
        {/* eslint-disable-next-line @next/next/no-page-custom-font */}
        <link
          rel="stylesheet"
          href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans:wght@400;500;600&family=Instrument+Serif:ital@0;1&display=swap"
        />
      </head>
      <body className="min-h-screen bg-paper font-sans text-ink antialiased">
        <div className="flex min-h-screen flex-col">
          <NavBar />
          <DemoBanner />
          <BackendStatusBanner />
          <main className="w-full flex-1">{children}</main>
          <footer className="border-t border-ink/80 bg-paper">
            <div className="mx-auto flex w-full max-w-[1480px] flex-col gap-2 px-6 py-7 font-mono text-xs text-muted sm:flex-row sm:items-center sm:justify-between sm:px-10 lg:px-12">
              <span>Plumbline — Codebase answers you can verify.</span>
              <span>Python · TypeScript · SQLite FTS5 · Tree-sitter · Zero Execution</span>
            </div>
          </footer>
        </div>
      </body>
    </html>
  );
}
