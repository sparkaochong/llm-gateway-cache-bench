#!/usr/bin/env python3
"""llm-gateway-cache-bench: Zero-dependency Prompt Cache Fidelity & Latency Probe.

License: MIT
Tests whether an AI API gateway preserves native Anthropic (`cache_control` /
`cache_read_input_tokens`) or OpenAI (`/v1/responses` / `cached_tokens`) prefix
caching across multi-turn Coding Agent requests, or silently strips cache markers
via lossy secondary protocol translation.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any
import urllib.error
import urllib.request


def build_synthetic_prefix(min_tokens_approx: int = 1600) -> str:
    """Generate a deterministic ~1.6k-token technical context block above provider cache thresholds."""
    chunk = (
        "Module specification: append-only billing ledger with five-dimensional token accounting "
        "(uncached_input, cache_write, cache_read, reasoning_tokens, output_tokens), idempotent "
        "request deduplication key, circuit-breaker failover on HTTP 429/529, and strict AST guardrails.\n"
    )
    repeats = max(32, (min_tokens_approx * 4) // len(chunk) + 2)
    return "".join(f"[Section {i:03d}] {chunk}" for i in range(1, repeats + 1))


def extract_cache_metrics(protocol: str, payload: dict[str, Any]) -> dict[str, int]:
    """Normalize 5-dimensional token accounting across Anthropic Messages & OpenAI Chat/Responses."""
    usage = payload.get("usage") or {}
    if protocol == "anthropic":
        uncached_in = int(usage.get("input_tokens") or 0)
        cache_write = int(usage.get("cache_creation_input_tokens") or 0)
        cache_read = int(usage.get("cache_read_input_tokens") or 0)
        out_tok = int(usage.get("output_tokens") or 0)
        total_in = uncached_in + cache_write + cache_read
        return {
            "total_input_tokens": total_in,
            "uncached_input_tokens": uncached_in,
            "cache_write_tokens": cache_write,
            "cache_read_tokens": cache_read,
            "output_tokens": out_tok,
        }

    # OpenAI /v1/responses (`input_tokens` + `input_tokens_details.cached_tokens`)
    # or /v1/chat/completions (`prompt_tokens` + `prompt_tokens_details.cached_tokens`)
    total_in = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
    details = usage.get("input_tokens_details") or usage.get("prompt_tokens_details") or {}
    cache_read = int(details.get("cached_tokens") or 0)
    out_tok = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
    uncached_in = max(0, total_in - cache_read)
    return {
        "total_input_tokens": total_in,
        "uncached_input_tokens": uncached_in,
        "cache_write_tokens": 0,
        "cache_read_tokens": cache_read,
        "output_tokens": out_tok,
    }


def evaluate_two_round_report(round1: dict[str, int], round2: dict[str, int], latency_ms: tuple[float, float]) -> dict[str, Any]:
    """Compute cache hit ratio, estimated input cost reduction, and protocol fidelity verdict."""
    r2_total = max(1, round2["total_input_tokens"])
    hit_ratio = round(round2["cache_read_tokens"] / r2_total, 4)
    # Standard 90% discount on cached input tokens
    savings_pct = round(hit_ratio * 0.90 * 100.0, 2)
    if hit_ratio >= 0.70:
        verdict = "PASS_NATIVE_CACHE_PRESERVED"
    elif hit_ratio > 0.0:
        verdict = "PARTIAL_CACHE_HIT"
    else:
        verdict = "WARN_ZERO_CACHE_HIT_POSSIBLE_LOSSY_TRANSLATION"
    return {
        "round1": {**round1, "latency_ms": round(latency_ms[0], 1)},
        "round2": {**round2, "latency_ms": round(latency_ms[1], 1)},
        "round2_cache_hit_ratio": hit_ratio,
        "estimated_input_cost_savings_pct": savings_pct,
        "verdict": verdict,
    }


def send_probe_request(
    *,
    protocol: str,
    base_url: str,
    api_key: str,
    model: str,
    prefix_text: str,
    turn_question: str,
    timeout_sec: float = 45.0,
) -> tuple[dict[str, Any], float]:
    base = base_url.rstrip("/")
    if protocol == "anthropic":
        url = f"{base}/v1/messages" if not base.endswith("/v1") else f"{base}/messages"
        headers = {
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "Authorization": f"Bearer {api_key}",
            "anthropic-version": "2023-06-01",
        }
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": 64,
            "system": [
                {
                    "type": "text",
                    "text": prefix_text,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": [{"role": "user", "content": turn_question}],
        }
    elif protocol == "openai-responses":
        url = f"{base}/responses" if base.endswith("/v1") else f"{base}/v1/responses"
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
        body = {
            "model": model,
            "max_output_tokens": 64,
            "instructions": prefix_text,
            "input": turn_question,
        }
    elif protocol == "openai-chat":
        url = f"{base}/chat/completions" if base.endswith("/v1") else f"{base}/v1/chat/completions"
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
        body = {
            "model": model,
            "max_tokens": 64,
            "messages": [
                {"role": "system", "content": prefix_text},
                {"role": "user", "content": turn_question},
            ],
        }
    else:
        raise ValueError(f"Unsupported protocol: {protocol!r}")

    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        raw = resp.read().decode("utf-8")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return json.loads(raw), elapsed_ms


def run_benchmark(
    *,
    protocol: str,
    base_url: str,
    api_key: str,
    model: str,
    pause_sec: float = 0.5,
) -> dict[str, Any]:
    prefix = build_synthetic_prefix()
    p1, lat1 = send_probe_request(
        protocol=protocol,
        base_url=base_url,
        api_key=api_key,
        model=model,
        prefix_text=prefix,
        turn_question="Summarize section 001 in ten words.",
    )
    if pause_sec > 0:
        time.sleep(pause_sec)
    p2, lat2 = send_probe_request(
        protocol=protocol,
        base_url=base_url,
        api_key=api_key,
        model=model,
        prefix_text=prefix,
        turn_question="Summarize section 002 in ten words.",
    )
    m1 = extract_cache_metrics(protocol, p1)
    m2 = extract_cache_metrics(protocol, p2)
    return evaluate_two_round_report(m1, m2, (lat1, lat2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zero-dependency AI API Gateway Prompt Cache Fidelity Benchmark")
    parser.add_argument("--protocol", choices=("anthropic", "openai-responses", "openai-chat"), default="anthropic")
    parser.add_argument("--base-url", default="https://api.nexuskey.cn")
    parser.add_argument("--model", default="claude-sonnet-4-5")
    parser.add_argument("--api-key-env", default="ANTHROPIC_API_KEY", help="Environment variable holding the API key")
    parser.add_argument("--offline-self-test", action="store_true", help="Run deterministic offline calculation check")
    args = parser.parse_args(argv)

    if args.offline_self_test:
        r1 = extract_cache_metrics("anthropic", {"usage": {"input_tokens": 24, "cache_creation_input_tokens": 1800, "cache_read_input_tokens": 0, "output_tokens": 20}})
        r2 = extract_cache_metrics("anthropic", {"usage": {"input_tokens": 24, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 1800, "output_tokens": 18}})
        print(json.dumps(evaluate_two_round_report(r1, r2, (940.0, 280.0)), ensure_ascii=False, indent=2))
        return 0

    api_key = os.environ.get(args.api_key_env) or os.environ.get("OPENAI_API_KEY") or ""
    if not api_key:
        print(f"Error: set ${args.api_key_env} (or pass --offline-self-test) so no key is exposed in CLI history.", file=sys.stderr)
        return 2

    try:
        report = run_benchmark(protocol=args.protocol, base_url=args.base_url, api_key=api_key, model=args.model)
    except urllib.error.HTTPError as exc:
        print(f"HTTP {exc.code}: {exc.read().decode('utf-8', 'ignore')[:300]}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
