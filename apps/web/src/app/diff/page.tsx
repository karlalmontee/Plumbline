import { Suspense } from "react";
import { DiffWorkspace } from "@/components/diff-workspace";

export default function DiffPage() {
  return (
    <div className="mx-auto w-full max-w-[1480px] px-6 py-8 sm:px-10 lg:px-12">
      <Suspense
        fallback={
          <div className="rounded-[2px] border border-rule bg-surface p-8 font-mono text-xs text-muted">
            Loading Revision Diff...
          </div>
        }
      >
        <DiffWorkspace />
      </Suspense>
    </div>
  );
}
