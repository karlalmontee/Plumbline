"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  MAX_WAKE_RETRIES,
  SLOW_THRESHOLD_MS,
  WAKE_RETRY_INTERVAL_MS,
  nextBackendStatusAfterFailure,
  probeBackendHealth,
  type BackendStatus,
} from "@/lib/backend-health";
import { DEMO_CHANGE_EVENT, isDemoModeEnabled, setDemoModeEnabled } from "@/lib/demo-mode";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";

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
      className="border-b border-amber-200 bg-amber-50 text-amber-950"
    >
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-6 py-2.5 text-xs">
        <div className="flex flex-wrap items-center gap-3">
          <span className="rounded border border-amber-300 bg-white px-2 py-0.5 font-mono text-[10px] uppercase tracking-widest text-amber-900">
            {status === "waking" ? "Backend Waking Up" : "Backend Unavailable"}
          </span>
          <span className="text-amber-900">
            {status === "waking"
              ? `Free-tier API cold starts can take ~50s (attempt ${attempt}/${MAX_WAKE_RETRIES}). Explore immediately in Demo Mode while it wakes.`
              : `Could not reach API at ${API_BASE_URL}. Switch to static Demo Mode or retry once the server is running.`}
          </span>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setDemoModeEnabled(true)}
            className="rounded border border-zinc-900 bg-zinc-900 px-2.5 py-1 font-mono text-[11px] font-medium text-white transition-colors hover:bg-zinc-800"
          >
            Switch to Demo Mode
          </button>
          <button
            type="button"
            onClick={() => {
              setStatus("waking");
              void runProbe(1);
            }}
            className="rounded border border-amber-300 bg-white px-2.5 py-1 font-mono text-[11px] text-amber-900 transition-colors hover:border-amber-500"
          >
            Retry
          </button>
        </div>
      </div>
    </div>
  );
}
