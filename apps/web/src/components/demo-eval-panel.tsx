"use client";

import { useEffect, useState } from "react";
import type { DemoEvalBundle } from "@/lib/demo-mode";

export function DemoEvalPanel() {
  const [evalData, setEvalData] = useState<DemoEvalBundle | null>(null);

  useEffect(() => {
    fetch("/demo/eval.json")
      .then((res) => (res.ok ? (res.json() as Promise<DemoEvalBundle>) : null))
      .then((data) => setEvalData(data))
      .catch(() => setEvalData(null));
  }, []);

  if (!evalData) {
    return null;
  }

  return (
    <section className="rounded-lg border border-zinc-200 bg-white p-6 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-100 pb-3">
        <div>
          <span className="rounded border border-emerald-200 bg-emerald-50 px-2 py-0.5 font-mono text-[10px] font-medium uppercase tracking-wider text-emerald-900">
            Measured · Offline Eval Artifacts
          </span>
          <h2 className="mt-1.5 text-sm font-semibold text-zinc-950">
            Committed Evaluation Benchmarks
          </h2>
        </div>
        <span className="font-mono text-[11px] text-zinc-400">source: eval/results/</span>
      </div>

      <p className="text-xs leading-relaxed text-zinc-600">{evalData.note}</p>

      <div className="grid gap-4 md:grid-cols-3">
        {evalData.retrieval_ablation && (
          <div className="rounded-md border border-zinc-200 bg-zinc-50/60 p-4">
            <div className="flex items-center justify-between">
              <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-500">
                Retrieval Ablation
              </p>
              <span className="font-mono text-[10px] uppercase text-emerald-800">
                {evalData.retrieval_ablation.demo_label}
              </span>
            </div>
            <p className="mt-1.5 font-mono text-xs font-medium text-zinc-950">
              Configs A–F (Dev Split)
            </p>
            <p className="mt-1 font-mono text-[11px] text-zinc-500">
              {evalData.retrieval_ablation.source}
            </p>
          </div>
        )}

        {evalData.answer_eval && (
          <div className="rounded-md border border-zinc-200 bg-zinc-50/60 p-4">
            <div className="flex items-center justify-between">
              <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-500">
                Answer Verifier Eval
              </p>
              <span className="font-mono text-[10px] uppercase text-emerald-800">
                {evalData.answer_eval.demo_label}
              </span>
            </div>
            <p className="mt-1.5 font-mono text-xs font-medium text-zinc-950">
              N = {evalData.answer_eval.question_count ?? "n/a"} ·{" "}
              {evalData.answer_eval.provider ?? "unknown"}
            </p>
            <p className="mt-1 text-[11px] text-zinc-600">
              {evalData.answer_eval.is_mock_baseline
                ? "Mock baseline (no GEMINI_API_KEY); human rubric not yet reviewed."
                : `Human review: ${evalData.answer_eval.human_review_status ?? "n/a"}`}
            </p>
          </div>
        )}

        {evalData.impact_validation && (
          <div className="rounded-md border border-zinc-200 bg-zinc-50/60 p-4">
            <div className="flex items-center justify-between">
              <p className="font-mono text-[10px] uppercase tracking-widest text-zinc-500">
                Git History Impact Eval
              </p>
              <span className="font-mono text-[10px] uppercase text-emerald-800">
                {evalData.impact_validation.demo_label}
              </span>
            </div>
            <p className="mt-1.5 font-mono text-xs font-medium text-zinc-950">
              {evalData.impact_validation.repo ?? "benchmark"} · N ={" "}
              {evalData.impact_validation.evaluated_commits ?? "n/a"} commits
            </p>
            {evalData.impact_validation.caveat && (
              <p className="mt-1 line-clamp-3 text-[11px] text-zinc-600">
                {evalData.impact_validation.caveat}
              </p>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
