"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

const NAV_ITEMS = [
  { href: "/", label: "Overview" },
  { href: "/ask", label: "Ask" },
  { href: "/graph", label: "Graph" },
  { href: "/impact", label: "Impact" },
  { href: "/health", label: "Health" },
  { href: "/diff", label: "Diff" },
] as const;

export function NavBar() {
  const pathname = usePathname();

  return (
    <header className="sticky top-0 z-30 border-b border-zinc-200 bg-white/90 backdrop-blur-sm">
      <div className="mx-auto flex h-14 max-w-6xl items-center justify-between px-6">
        <div className="flex items-center gap-10">
          <Link
            href="/"
            className="flex items-baseline gap-2.5 text-sm font-semibold tracking-tight text-zinc-950"
          >
            <span>Plumbline</span>
            <span className="hidden font-mono text-[11px] font-normal tracking-normal text-zinc-400 sm:inline">
              v0.1
            </span>
          </Link>

          <nav aria-label="Primary" className="flex items-center gap-1">
            {NAV_ITEMS.map((item) => {
              const isActive =
                item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={isActive ? "page" : undefined}
                  className={[
                    "relative px-3 py-4 text-[13px] transition-colors",
                    isActive
                      ? "font-medium text-zinc-950 after:absolute after:inset-x-3 after:bottom-0 after:h-[1.5px] after:bg-zinc-950"
                      : "text-zinc-500 hover:text-zinc-900",
                  ].join(" ")}
                >
                  {item.label}
                </Link>
              );
            })}
          </nav>
        </div>

        <div className="hidden items-center gap-3 sm:flex">
          <span className="rounded border border-zinc-200 bg-zinc-50 px-2 py-0.5 font-mono text-[11px] uppercase tracking-wider text-zinc-600">
            SHA-Pinned
          </span>
        </div>
      </div>
    </header>
  );
}
