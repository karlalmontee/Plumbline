"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import {
  DEMO_CHANGE_EVENT,
  isDemoModeEnabled,
  setDemoModeEnabled,
} from "@/lib/demo-mode";

const NAV_ITEMS = [
  { href: "/workspace", label: "Workspace" },
  { href: "/ask", label: "Ask" },
  { href: "/graph", label: "Graph" },
  { href: "/impact", label: "Impact" },
  { href: "/health", label: "Health" },
  { href: "/diff", label: "Diff" },
] as const;

export function NavBar() {
  const pathname = usePathname();
  const [demoOn, setDemoOn] = useState(false);

  useEffect(() => {
    const sync = () => setDemoOn(isDemoModeEnabled());
    sync();
    window.addEventListener(DEMO_CHANGE_EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(DEMO_CHANGE_EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);

  return (
    <header className="sticky top-0 z-30 border-b border-ink/80 bg-paper/95 backdrop-blur-sm">
      <div className="mx-auto flex h-14 w-full max-w-[1480px] items-center justify-between px-6 sm:px-10 lg:px-12">
        <div className="flex items-center gap-10">
          <Link
            href="/"
            className="font-mono text-sm font-medium tracking-[0.06em] text-ink transition-colors hover:text-accent"
          >
            PLUMBLINE
          </Link>

          <nav aria-label="Primary" className="flex items-center gap-1">
            {NAV_ITEMS.map((item) => {
              const isActive = pathname.startsWith(item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={isActive ? "page" : undefined}
                  className={[
                    "relative px-3.5 py-4 text-[13px] transition-colors",
                    isActive
                      ? "font-medium text-ink after:absolute after:inset-x-3.5 after:bottom-0 after:h-[2px] after:bg-accent"
                      : "text-muted hover:text-ink",
                  ].join(" ")}
                >
                  {item.label}
                </Link>
              );
            })}
          </nav>
        </div>

        <div className="flex items-center gap-2.5">
          <button
            type="button"
            onClick={() => setDemoModeEnabled(!demoOn)}
            aria-pressed={demoOn}
            className={[
              "rounded-[2px] border px-3 py-1 font-mono text-[11px] uppercase tracking-wider transition-colors",
              demoOn
                ? "border-accent bg-accent text-surface"
                : "border-ink/70 bg-surface text-ink hover:border-accent hover:text-accent",
            ].join(" ")}
          >
            {demoOn ? "Demo: On" : "Demo Mode"}
          </button>

          <span className="hidden rounded-[2px] border border-rule bg-recessed px-2.5 py-1 font-mono text-[11px] uppercase tracking-wider text-muted sm:inline">
            SHA-Pinned
          </span>
        </div>
      </div>
    </header>
  );
}
