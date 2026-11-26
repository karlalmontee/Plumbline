import { SectionShell } from "@/components/section-shell";

export default function AskPage() {
  return (
    <SectionShell
      index="02 / Ask"
      title="Verified Investigator"
      description="Query an indexed revision with bounded read-only tools, deterministic claim verification, and full investigation traces."
      statusNote="Connected to POST /api/revisions/{id}/ask via the typed API client. Interactive workspace UI arrives in Step 40."
    />
  );
}
