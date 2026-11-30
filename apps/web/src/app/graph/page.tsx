import { Suspense } from "react";
import { GraphExplorer } from "@/components/graph-explorer";

export default function GraphPage() {
  return (
    <div className="mx-auto w-full max-w-[1480px] px-6 py-8 sm:px-10 lg:px-12">
      <Suspense
        fallback={
          <div className="rounded-[2px] border border-rule bg-surface p-8 font-mono text-xs text-muted">
            Loading Dependency Explorer...
          </div>
        }
      >
        <GraphExplorer />
      </Suspense>
    </div>
  );
}
