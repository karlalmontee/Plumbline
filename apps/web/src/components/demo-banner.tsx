"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  DEMO_CHANGE_EVENT,
  getDemoRepoId,
  isDemoModeEnabled,
  revisionIdForDemoRepo,
  setDemoModeEnabled,
  setDemoRepoId,
  type DemoManifest,
} from "@/lib/demo-mode";

export function DemoBanner() {
  const [enabled, setEnabled] = useState(false);
  const [repoId, setRepoId] = useState("py_basic");
  const [manifest, setManifest] = useState<DemoManifest | null>(null);

  useEffect(() => {
    const sync = () => {
      setEnabled(isDemoModeEnabled());
      setRepoId(getDemoRepoId());
    };
    sync();
    window.addEventListener(DEMO_CHANGE_EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(DEMO_CHANGE_EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);

  useEffect(() => {
    if (!enabled) {
      return;
    }
    fetch("/demo/manifest.json")
      .then((res) => (res.ok ? (res.json() as Promise<DemoManifest>) : null))
      .then((data) => {
        if (data) setManifest(data);
      })
      .catch(() => {
        setManifest(null);
      });
  }, [enabled]);

  if (!enabled) {
    return null;
  }

  const revId = revisionIdForDemoRepo(repoId);

  return (
    <div
      role="region"
      aria-label="Static demo mode banner"
      className="border-b border-ink bg-ink text-paper"
    >
      <div className="mx-auto flex w-full max-w-[1480px] flex-wrap items-center justify-between gap-3 px-6 py-2.5 text-xs sm:px-10 lg:px-12">
        <div className="flex flex-wrap items-center gap-3">
          <span className="rounded-[2px] border border-accent bg-accent px-2 py-0.5 font-mono text-[10px] uppercase tracking-widest text-surface">
            Demo Mode · Backend Off
          </span>
          <span className="font-mono text-[11px] text-paper/80">
            <strong className="font-medium text-emerald-300">Measured</strong>: index, graph,
            impact, health, verifier, eval ·{" "}
            <strong className="font-medium text-amber-300">Illustrative</strong>: scripted Q&amp;A
            text
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-[10px] uppercase tracking-wider text-paper/60">
            Demo Repo:
          </span>
          {(manifest?.repos ?? [
            { id: "py_basic", revision_id: 1, display_name: "demo/py-basic" },
            { id: "py_cycle", revision_id: 2, display_name: "demo/py-cycle" },
          ]).map((repo) => (
            <button
              key={repo.id}
              type="button"
              onClick={() => setDemoRepoId(repo.id)}
              className={[
                "rounded-[2px] border px-2 py-0.5 font-mono text-[11px] transition-colors",
                repoId === repo.id
                  ? "border-paper bg-paper font-medium text-ink"
                  : "border-paper/30 bg-transparent text-paper/80 hover:border-paper/70",
              ].join(" ")}
            >
              {repo.display_name} (#{repo.revision_id})
            </button>
          ))}

          <Link
            href={`/ask?revision=${revId}`}
            className="rounded-[2px] border border-paper/30 px-2 py-0.5 font-mono text-[11px] text-paper/90 hover:border-paper"
          >
            Ask #{revId}
          </Link>
          <button
            type="button"
            onClick={() => setDemoModeEnabled(false)}
            className="rounded-[2px] border border-paper/25 px-2 py-0.5 font-mono text-[11px] text-paper/65 hover:border-paper/60 hover:text-paper"
          >
            Exit Demo
          </button>
        </div>
      </div>
    </div>
  );
}
