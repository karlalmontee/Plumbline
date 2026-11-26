import { SectionShell } from "@/components/section-shell";

export default function DiffPage() {
  return (
    <SectionShell
      index="06 / Diff"
      title="Revision Diff"
      description="Compare two pinned commit SHAs of the same repository across added/removed modules, edges, cycles, and entry points."
      statusNote="Revision diff comparison arrives in Milestone M9."
    />
  );
}
