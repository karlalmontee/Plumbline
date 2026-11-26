import type { ReactNode } from "react";

interface SectionShellProps {
  index: string;
  title: string;
  description: string;
  statusNote: string;
  children?: ReactNode;
}

export function SectionShell({
  index,
  title,
  description,
  statusNote,
  children,
}: SectionShellProps) {
  return (
    <section className="space-y-8">
      <div className="border-b border-zinc-200 pb-6">
        <p className="font-mono text-xs uppercase tracking-widest text-zinc-400">{index}</p>
        <h1 className="mt-2 text-2xl font-semibold tracking-tight text-zinc-950">{title}</h1>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-zinc-600">{description}</p>
      </div>

      {children ?? (
        <div className="rounded-lg border border-zinc-200 bg-white p-8">
          <p className="font-mono text-[11px] uppercase tracking-wider text-zinc-400">
            Workspace Module
          </p>
          <p className="mt-2 text-sm text-zinc-600">{statusNote}</p>
        </div>
      )}
    </section>
  );
}
