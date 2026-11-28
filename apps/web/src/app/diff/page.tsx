import { Suspense } from "react";
import { DiffWorkspace } from "@/components/diff-workspace";

export default function DiffPage() {
  return (
    <Suspense
      fallback={
        <div className="rounded-lg border border-zinc-200 bg-white p-8 font-mono text-xs text-zinc-400">
          Loading Revision Diff...
        </div>
      }
    >
      <DiffWorkspace />
    </Suspense>
  );
}
