"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { DEFAULT_API_BASE_URL } from "@/lib/api-client";
import {
  MAX_WAKE_RETRIES,
  SLOW_THRESHOLD_MS,
  WAKE_RETRY_INTERVAL_MS,
  nextBackendStatusAfterFailure,
  probeBackendHealth,
  type BackendStatus,
} from "@/lib/backend-health";
import { DEMO_CHANGE_EVENT, isDemoModeEnabled, setDemoModeEnabled } from "@/lib/demo-mode";

const API_BASE_URL = DEFAULT_API_BASE_URL;

export function BackendStatusBanner() {
  const [demoEnabled, setDemoEnabled] = useState(true);
  const [status, setStatus] = useState<BackendStatus>("checking");
  const [attempt, setAttempt] = useState(0);
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    const sync = () => {
      setDemoEnabled(isDemoModeEnabled());
    };
    sync();
    window.addEventListener(DEMO_CHANGE_EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(DEMO_CHANGE_EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);

  const runProbe = useCallback(async (nextAttempt: number) => {
    if (retryTimerRef.current !== null) {
      clearTimeout(retryTimerRef.current);
      retryTimerRef.current = null;
    }

    const slowTimer = setTimeout(() => {
      setStatus((prev) => (prev === "checking" ? "waking" : prev));
    }, SLOW_THRESHOLD_MS);

    const ok = await probeBackendHealth(API_BASE_URL);
    clearTimeout(slowTimer);

    if (ok) {
      setStatus("ready");
      setAttempt(0);
      return;
    }

    const nextStatus = nextBackendStatusAfterFailure(nextAttempt, MAX_WAKE_RETRIES);
    setStatus(nextStatus);
    setAttempt(nextAttempt);

    if (nextStatus === "waking") {
      retryTimerRef.current = setTimeout(() => {
        void runProbe(nextAttempt + 1);
      }, WAKE_RETRY_INTERVAL_MS);
    }
  }, []);

  useEffect(() => {
    if (demoEnabled) {
      if (retryTimerRef.current !== null) {
        clearTimeout(retryTimerRef.current);
        retryTimerRef.current = null;
      }
      return;
    }
    setStatus("checking");
    void runProbe(1);
    return () => {
      if (retryTimerRef.current !== null) {
        clearTimeout(retryTimerRef.current);
        retryTimerRef.current = null;
      }
    };
  }, [demoEnabled, runProbe]);

  if (demoEnabled || status === "ready" || status === "checking") {
    return null;
  }

  return (
    <div
      role="status"
      aria-live="polite"
      className="border-b border-rule bg-accent-soft/75 text-ink"
    >
      <div className="mx-auto flex w-full max-w-[1480px] flex-wrap items-center justify-between gap-3 px-6 py-2.5 text-xs sm:px-10 lg:px-12">
        <div className="flex flex-wrap items-center gap-3">
          <span className="rounded-[2px] border border-accent/60 bg-surface px-2 py-0.5 font-mono text-[10px] uppercase tracking-widest text-accent">
            {status === "waking" ? "Backend Waking Up" : "Backend Offline"}
          </span>
          <span className="text-ink/85">
            {status === "waking"
              ? `Free-tier API cold starts can take ~50s (attempt ${attempt}/${MAX_WAKE_RETRIES}). Explore immediately in Demo Mode while it wakes.`
              : `Could not reach API at ${API_BASE_URL}. Switch to static Demo Mode or retry once the server is running.`}
          </span>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setDemoModeEnabled(true)}
            className="rounded-[2px] border border-ink bg-ink px-2.5 py-1 font-mono text-[11px] font-medium text-surface transition-colors hover:border-accent hover:bg-accent"
          >
            Switch to Demo Mode
          </button>
          <button
            type="button"
            onClick={() => {
              setStatus("waking");
              void runProbe(1);
            }}
            className="rounded-[2px] border border-ink/40 bg-surface px-2.5 py-1 font-mono text-[11px] text-ink transition-colors hover:border-ink"
          >
            Retry
          </button>
        </div>
      </div>
    </div>
  );
}
