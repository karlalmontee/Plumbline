#!/usr/bin/env python3
"""Deployment smoke test for Plumbline API and optional Web UI (step 50).

Checks:
  1. GET <api_url>/health -> HTTP 200 with status == "ok"
  2. GET <api_url>/ready  -> HTTP 200 with status == "ready", checks.db == True, checks.index == True
  3. Optional: GET <web_url> -> HTTP 200 and GET <web_url>/demo/manifest.json -> HTTP 200

Usage:
  python scripts/smoke_test.py --api-url https://plumbline-api.onrender.com --web-url https://plumbline.vercel.app
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any


def _get_json(url: str, timeout: float) -> tuple[int, dict[str, Any]]:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - operator-supplied URL
        status = int(resp.status)
        body = resp.read().decode("utf-8", errors="replace")
    parsed = json.loads(body)
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object from {url}, got {type(parsed).__name__}")
    return status, parsed


def _get_text(url: str, timeout: float) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"Accept": "text/html,application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - operator-supplied URL
        return int(resp.status), resp.read().decode("utf-8", errors="replace")


def _retry_until_ok(fn: Any, *, retries: int, delay: float) -> Any:
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            if attempt < retries:
                print(
                    f"  attempt {attempt}/{retries} failed ({exc}); retrying in {delay:.1f}s...",
                    file=sys.stderr,
                )
                time.sleep(delay)
    assert last_exc is not None
    raise last_exc


def run_smoke_test(
    api_url: str,
    *,
    web_url: str | None = None,
    timeout: float = 15.0,
    retries: int = 3,
    retry_delay: float = 3.0,
) -> int:
    api_base = api_url.rstrip("/")

    print(f"[1/2] Checking API liveness: {api_base}/health")
    status, health = _retry_until_ok(
        lambda: _get_json(f"{api_base}/health", timeout),
        retries=retries,
        delay=retry_delay,
    )
    if status != 200 or health.get("status") != "ok":
        print(f"FAIL: /health returned {status} {health}", file=sys.stderr)
        return 1
    print(f"  OK: version={health.get('version')}")

    print(f"[2/2] Checking API readiness: {api_base}/ready")
    status, ready = _retry_until_ok(
        lambda: _get_json(f"{api_base}/ready", timeout),
        retries=retries,
        delay=retry_delay,
    )
    checks = ready.get("checks", {})
    if (
        status != 200
        or ready.get("status") != "ready"
        or checks.get("db") is not True
        or checks.get("index") is not True
    ):
        print(f"FAIL: /ready returned {status} {ready}", file=sys.stderr)
        return 1
    print(f"  OK: checks={checks}")

    if web_url:
        web_base = web_url.rstrip("/")
        print(f"[3/4] Checking Web UI root: {web_base}/")
        w_status, html = _retry_until_ok(
            lambda: _get_text(f"{web_base}/", timeout),
            retries=retries,
            delay=retry_delay,
        )
        if w_status != 200 or "Plumbline" not in html:
            print(f"FAIL: Web UI returned {w_status} (missing 'Plumbline')", file=sys.stderr)
            return 1
        print("  OK: Web UI rendered")

        print(f"[4/4] Checking static Demo Mode bundle: {web_base}/demo/manifest.json")
        m_status, manifest = _retry_until_ok(
            lambda: _get_json(f"{web_base}/demo/manifest.json", timeout),
            retries=retries,
            delay=retry_delay,
        )
        if m_status != 200 or not manifest.get("repos"):
            print(f"FAIL: /demo/manifest.json returned {m_status} {manifest}", file=sys.stderr)
            return 1
        print(f"  OK: {len(manifest['repos'])} demo repos available")

    print("SMOKE TEST PASSED")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke-test deployed Plumbline API & Web UI.")
    parser.add_argument("--api-url", required=True, help="Base URL of Plumbline API.")
    parser.add_argument("--web-url", default=None, help="Optional base URL of Plumbline Web UI.")
    parser.add_argument("--timeout", type=float, default=15.0, help="Per-request timeout seconds.")
    parser.add_argument("--retries", type=int, default=3, help="Retries (useful for cold starts).")
    parser.add_argument("--retry-delay", type=float, default=3.0, help="Delay between retries.")
    args = parser.parse_args()
    try:
        return run_smoke_test(
            args.api_url,
            web_url=args.web_url,
            timeout=args.timeout,
            retries=args.retries,
            retry_delay=args.retry_delay,
        )
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
