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
      className="border-b border-zinc-200 bg-zinc-950 text-zinc-100"
    >
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-6 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-3">
          <span className="rounded border border-zinc-700 bg-zinc-900 px-2 py-0.5 font-mono text-[10px] uppercase tracking-widest text-white">
            Demo Mode · Backend Off
          </span>
          <span className="font-mono text-[11px] text-zinc-300">
            <strong className="font-medium text-emerald-300">Measured</strong>: index, graph,
            impact, health, verifier, eval ·{" "}
            <strong className="font-medium text-amber-300">Illustrative</strong>: scripted Q&amp;A
            text
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-[10px] uppercase tracking-wider text-zinc-400">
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
                "rounded border px-2 py-0.5 font-mono text-[11px] transition-colors",
                repoId === repo.id
                  ? "border-white bg-white font-medium text-zinc-950"
                  : "border-zinc-700 bg-zinc-900 text-zinc-300 hover:border-zinc-500",
              ].join(" ")}
            >
              {repo.display_name} (#{repo.revision_id})
            </button>
          ))}

          <Link
            href={`/ask?revision=${revId}`}
            className="rounded border border-zinc-700 px-2 py-0.5 font-mono text-[11px] text-zinc-200 hover:border-white"
          >
            Ask #{revId}
          </Link>
          <button
            type="button"
            onClick={() => setDemoModeEnabled(false)}
            className="rounded border border-zinc-700 px-2 py-0.5 font-mono text-[11px] text-zinc-400 hover:border-zinc-400 hover:text-white"
          >
            Exit Demo
          </button>
        </div>
      </div>
    </div>
  );
}
