import { Suspense } from "react";
import { AskWorkspace } from "@/components/ask-workspace";

export default function AskPage() {
  return (
    <Suspense
      fallback={
        <div className="rounded-lg border border-zinc-200 bg-white p-8 font-mono text-xs text-zinc-400">
          Loading Ask workspace...
        </div>
      }
    >
      <AskWorkspace />
    </Suspense>
  );
}
