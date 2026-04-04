"""
ai-failure-explanation: turn pytest failure snippets into plain-English summaries.

Dual mode: OpenAI-compatible LLM (strict JSON) when configured, else heuristic fallback.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from typing import Any

import httpx  # type: ignore[import-not-found]

from .metrics import MetricsCollector, PipelineMetrics, TestMetric

MAX_FAILURES_IN_BUNDLE = 8
MAX_CHARS_PER_MESSAGE = 4000
MAX_BUNDLE_CHARS = 24000


@dataclass(frozen=True)
class FailureExplanationResult:
    explanation: str
    likely_file: str
    likely_component: str
    confidence: float
    model: str | None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _llm_enabled() -> bool:
    return bool(os.getenv("OPENAI_API_KEY")) or bool(os.getenv("OPENAI_BASE_URL"))


def _openai_base_url() -> str:
    return os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")


def _openai_model() -> str:
    return os.getenv("OPENAI_MODEL", "gpt-4o-mini")


def _parse_llm_json(text: str) -> dict[str, Any] | None:
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def _failed_tests(test_metrics: list[TestMetric]) -> list[TestMetric]:
    return [t for t in test_metrics if t.status in ("failed", "error")]


def build_failure_bundle(test_metrics: list[TestMetric]) -> str:
    """Concatenate failure traces with caps for LLM cost."""
    failures = _failed_tests(test_metrics)[:MAX_FAILURES_IN_BUNDLE]
    parts: list[str] = []
    total = 0
    for i, tm in enumerate(failures, 1):
        msg = (tm.error_message or "(no message)").strip()
        if len(msg) > MAX_CHARS_PER_MESSAGE:
            msg = msg[: MAX_CHARS_PER_MESSAGE - 20] + "\n... [truncated]"
        block = f"--- Failure {i} ---\nfile: {tm.test_file}\ntest: {tm.test_name}\nstatus: {tm.status}\n\n{msg}\n"
        if total + len(block) > MAX_BUNDLE_CHARS:
            parts.append("... [additional failures omitted for size]\n")
            break
        parts.append(block)
        total += len(block)
    return "".join(parts).strip() or "(no failure output)"


_FILE_RE = re.compile(r'File "([^"]+)"', re.MULTILINE)


def _heuristic_likely_file(messages: str, fallback_test_file: str) -> str:
    matches = _FILE_RE.findall(messages)
    if matches:
        # Prefer the last frame in the traceback (often closest to the error).
        return matches[-1]
    return fallback_test_file or "unknown"


def _heuristic_component(messages: str) -> str:
    lines = [ln.strip() for ln in messages.splitlines() if ln.strip()]
    if not lines:
        return ""
    last = lines[-1]
    # E.g. AssertionError: expected x
    if ":" in last and len(last) < 200:
        return last.split(":", 1)[0].strip() if last.split(":", 1)[0].strip() else last[:120]
    return last[:120]


def explain_failures_heuristic(test_metrics: list[TestMetric]) -> FailureExplanationResult:
    failures = _failed_tests(test_metrics)
    if not failures:
        return FailureExplanationResult(
            explanation="No failed or errored tests were recorded for this run.",
            likely_file="",
            likely_component="",
            confidence=0.9,
            model="heuristic",
        )

    bundle = build_failure_bundle(test_metrics)
    primary = failures[0]
    likely_file = _heuristic_likely_file(bundle, primary.test_file)
    likely_component = _heuristic_component(primary.error_message or bundle)

    n = len(failures)
    names = ", ".join(f"{f.test_file}::{f.test_name}" for f in failures[:3])
    if n > 3:
        names += f", and {n - 3} more"

    explanation = (
        f"This run reported {n} failing or errored test(s): {names}. "
        f"The first failure points most strongly at `{likely_file}`"
        + (f" (component/hint: {likely_component})." if likely_component else ".")
        + " Review the traceback and assertion message above for the exact line and expectation."
    )

    return FailureExplanationResult(
        explanation=explanation,
        likely_file=likely_file,
        likely_component=likely_component,
        confidence=0.55,
        model="heuristic",
    )


def _failure_prompt(bundle: str) -> str:
    schema = {
        "explanation": "2-5 sentences, plain English: what happened and why the test failed",
        "likely_file": "single file path most relevant to the failure, or empty string if unknown",
        "likely_component": "function, class, or symbol name if inferable, else short phrase or empty",
        "confidence": "number 0.0-1.0",
    }
    rubric = """
You explain CI test failures to engineers. Input is pytest-style output: tracebacks and error messages.

Return ONLY valid JSON. No markdown, no extra keys.

Rules:
- Say what failed in plain English (assertion, exception type, missing attribute, etc.).
- Highlight the most likely source file path if visible in the trace; otherwise use the test file.
- Do not invent file paths not present in the input.
- Do not diagnose across multiple systems or suggest multi-step root-cause analysis beyond the given text.
""".strip()
    return (
        rubric
        + "\n\nRequired JSON schema:\n"
        + json.dumps(schema, indent=2)
        + "\n\nFailure bundle:\n"
        + bundle
    )


def explain_failures_llm(test_metrics: list[TestMetric], timeout_s: float = 45.0) -> FailureExplanationResult:
    failures = _failed_tests(test_metrics)
    bundle = build_failure_bundle(test_metrics)
    prompt = _failure_prompt(bundle)

    base_url = _openai_base_url().rstrip("/")
    model = _openai_model()
    headers: dict[str, str] = {"Content-Type": "application/json"}
    api_key = os.getenv("OPENAI_API_KEY")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You output strict JSON only."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }

    with httpx.Client(timeout=timeout_s) as client:
        resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()

    content = (
        data.get("choices", [{}])[0].get("message", {}).get("content", "")
    )
    parsed = _parse_llm_json(content)
    if not parsed:
        return explain_failures_heuristic(test_metrics)

    explanation = str(parsed.get("explanation", "")).strip()
    likely_file = str(parsed.get("likely_file", "")).strip()
    likely_component = str(parsed.get("likely_component", "")).strip()
    try:
        confidence = float(parsed.get("confidence", 0.7))
    except (TypeError, ValueError):
        confidence = 0.7
    confidence = max(0.0, min(1.0, confidence))

    if not explanation:
        return explain_failures_heuristic(test_metrics)

    if not likely_file and failures:
        likely_file = failures[0].test_file

    return FailureExplanationResult(
        explanation=explanation,
        likely_file=likely_file,
        likely_component=likely_component,
        confidence=confidence,
        model=model,
    )


def explain_test_failures(test_metrics: list[TestMetric]) -> FailureExplanationResult:
    """Produce ai-failure-explanation output for failed/error tests."""
    if not _failed_tests(test_metrics):
        return FailureExplanationResult(
            explanation="No failed or errored tests were recorded for this run.",
            likely_file="",
            likely_component="",
            confidence=1.0,
            model="heuristic",
        )
    if _llm_enabled():
        try:
            return explain_failures_llm(test_metrics)
        except Exception:
            return explain_failures_heuristic(test_metrics)
    return explain_failures_heuristic(test_metrics)


def _is_heuristic_explanation(blob: dict | None) -> bool:
    if not isinstance(blob, dict):
        return True
    m = blob.get("model")
    return m == "heuristic" or m is None


def resolve_failure_explanation_for_run(
    metrics: PipelineMetrics, collector: MetricsCollector
) -> dict:
    """
    Return the failure_explanation dict for a failed run, persisting when upgraded.

    - When OPENAI_API_KEY or OPENAI_BASE_URL is set, calls the OpenAI-compatible
      chat API (explain_failures_llm) if there is no stored explanation or the
      stored one is heuristic-only.
    - Otherwise fills missing explanations with the heuristic path.
    """
    if not _failed_tests(metrics.test_metrics):
        return {}

    blob = metrics.failure_explanation
    if isinstance(blob, dict) and not _is_heuristic_explanation(blob):
        return blob

    if _llm_enabled():
        try:
            result = explain_failures_llm(metrics.test_metrics)
            metrics.failure_explanation = result.as_dict()
            collector.record_pipeline_run(metrics)
            return metrics.failure_explanation
        except Exception:
            pass

    if isinstance(blob, dict) and blob.get("model") == "heuristic":
        return blob

    result = explain_failures_heuristic(metrics.test_metrics)
    metrics.failure_explanation = result.as_dict()
    collector.record_pipeline_run(metrics)
    return metrics.failure_explanation
