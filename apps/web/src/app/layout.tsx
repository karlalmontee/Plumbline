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
};

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-zinc-50 font-sans text-zinc-950 antialiased">
        <div className="flex min-h-screen flex-col">
          <NavBar />
          <DemoBanner />
          <BackendStatusBanner />
          <main className="mx-auto w-full max-w-6xl flex-1 px-6 py-12">{children}</main>
          <footer className="border-t border-zinc-200 bg-white">
            <div className="mx-auto flex max-w-6xl flex-col gap-2 px-6 py-5 text-xs text-zinc-500 sm:flex-row sm:items-center sm:justify-between">
              <span>Plumbline — Codebase answers you can verify.</span>
              <span className="font-mono text-[11px] text-zinc-400">
                Read-only analysis · Exact commit SHA provenance
              </span>
            </div>
          </footer>
        </div>
      </body>
    </html>
  );
}
