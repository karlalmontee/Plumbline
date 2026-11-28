import { describe, expect, it, vi } from "vitest";
import {
  MAX_WAKE_RETRIES,
  nextBackendStatusAfterFailure,
  probeBackendHealth,
} from "./backend-health";

describe("backend-health", () => {
  it("transitions from waking to offline after max retries", () => {
    expect(nextBackendStatusAfterFailure(1)).toBe("waking");
    expect(nextBackendStatusAfterFailure(MAX_WAKE_RETRIES - 1)).toBe("waking");
    expect(nextBackendStatusAfterFailure(MAX_WAKE_RETRIES)).toBe("offline");
  });

  it("returns true when /health responds 200 OK", async () => {
    const fakeFetch = vi.fn().mockResolvedValue(new Response('{"status":"ok"}', { status: 200 }));
    const ok = await probeBackendHealth("http://127.0.0.1:8000/", fakeFetch as unknown as typeof fetch);
    expect(ok).toBe(true);
    expect(fakeFetch).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/health",
      expect.objectContaining({ method: "GET" }),
    );
  });

  it("returns false when /health fails or rejects", async () => {
    const failingFetch = vi.fn().mockRejectedValue(new Error("ECONNREFUSED"));
    const ok = await probeBackendHealth(
      "http://127.0.0.1:8000",
      failingFetch as unknown as typeof fetch,
    );
    expect(ok).toBe(false);
  });
});
