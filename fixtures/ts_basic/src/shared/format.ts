/** Normalize a raw username string. */
export function normalizeName(raw: string): string {
  return raw.trim().toLowerCase();
}

export default function formatLabel(name: string): string {
  return `[user:${normalizeName(name)}]`;
}
