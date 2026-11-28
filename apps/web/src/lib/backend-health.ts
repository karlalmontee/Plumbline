export type BackendStatus = "checking" | "ready" | "waking" | "offline";

export const MAX_WAKE_RETRIES = 12;
export const WAKE_RETRY_INTERVAL_MS = 5_000;
export const SLOW_THRESHOLD_MS = 1_500;

export function nextBackendStatusAfterFailure(attempt: number, maxRetries = MAX_WAKE_RETRIES): BackendStatus {
  return attempt < maxRetries ? "waking" : "offline";
}

export async function probeBackendHealth(
  apiBaseUrl: string,
  fetchImpl: typeof fetch = fetch,
  timeoutMs = 8_000,
): Promise<boolean> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetchImpl(`${apiBaseUrl.replace(/\/$/, "")}/health`, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
    return res.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}
