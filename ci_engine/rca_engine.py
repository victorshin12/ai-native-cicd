"""LLM-only RCA generation with retry-then-fail behavior."""

from __future__ import annotations

import json
import os
import random
import time
from dataclasses import asdict, dataclass
from typing import Any

import httpx  # type: ignore[import-not-found]

from ci_engine.rca import RcaEvidenceBundle

DEFAULT_TIMEOUT_S = 45.0
DEFAULT_MAX_RETRIES = 3


@dataclass(frozen=True)
class RcaLocation:
    file_path: str
    line_start: int
    line_end: int
    reason: str


@dataclass(frozen=True)
class RcaResult:
    status: str  # success|error
    summary: str
    likely_root_causes: list[RcaLocation]
    suggested_fix: str
    confidence: float
    model: str | None
    primary_file: str
    primary_line: int | None
    attempts: int
    error: str | None = None
    usage: dict[str, int] | None = None
    estimated_cost_usd: float | None = None
    latency_s: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "summary": self.summary,
            "likely_root_causes": [asdict(c) for c in self.likely_root_causes],
            "suggested_fix": self.suggested_fix,
            "confidence": self.confidence,
            "model": self.model,
            "primary_file": self.primary_file,
            "primary_line": self.primary_line,
            "attempts": self.attempts,
            "error": self.error,
            "usage": self.usage,
            "estimated_cost_usd": self.estimated_cost_usd,
            "latency_s": self.latency_s,
        }


def _openai_base_url() -> str:
    return os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")


def _openai_model() -> str:
    return os.getenv("OPENAI_MODEL", "gpt-4o-mini")


def _llm_enabled() -> bool:
    return bool(os.getenv("OPENAI_API_KEY")) or bool(os.getenv("OPENAI_BASE_URL"))


def _cost_estimate_usd(model: str, usage: dict[str, int]) -> float | None:
    # Approximate rates per 1M tokens (input, output).
    rates: dict[str, tuple[float, float]] = {
        "gpt-4o-mini": (0.15, 0.60),
        "gpt-4.1-mini": (0.40, 1.60),
    }
    prompt_tokens = int(usage.get("prompt_tokens", 0))
    completion_tokens = int(usage.get("completion_tokens", 0))
    if prompt_tokens < 0 or completion_tokens < 0:
        return None
    in_rate, out_rate = rates.get(model, rates["gpt-4o-mini"])
    usd = (prompt_tokens / 1_000_000.0) * in_rate + (completion_tokens / 1_000_000.0) * out_rate
    return round(usd, 6)


def _prompt(bundle: RcaEvidenceBundle) -> str:
    schema = {
        "summary": "2-6 sentences with exact root cause reasoning from provided evidence only",
        "likely_root_causes": [
            {
                "file_path": "path in changed_files or traceback",
                "line_start": "positive integer",
                "line_end": "positive integer >= line_start",
                "reason": "why this location is likely causal",
            }
        ],
        "suggested_fix": "concise fix direction tied to identified line(s)",
        "confidence": "number 0.0-1.0",
        "primary_file": "single most likely culprit file path",
        "primary_line": "integer or null",
    }
    rubric = """
You are a CI root-cause analysis engine.
Identify precise failure causes using only provided evidence.

Requirements:
- Return ONLY valid JSON with the required keys.
- Ground claims in failed test traces, changed lines, or prior explanation evidence.
- Do not invent files/lines not present in evidence.
- Prefer exact line spans from changed_line_ranges when possible.
- If uncertain, return low confidence and explain uncertainty.
""".strip()
    return (
        rubric
        + "\n\nRequired JSON schema:\n"
        + json.dumps(schema, indent=2)
        + "\n\nEvidence bundle:\n"
        + json.dumps(bundle.as_dict(), indent=2)
    )


def _parse_json(content: str) -> dict[str, Any]:
    data = json.loads(content)
    if not isinstance(data, dict):
        raise ValueError("RCA output is not a JSON object.")
    return data


def _normalize_locations(raw: Any) -> list[RcaLocation]:
    if not isinstance(raw, list):
        raise ValueError("likely_root_causes must be a list.")
    out: list[RcaLocation] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        file_path = str(item.get("file_path", "")).strip()
        if not file_path:
            continue
        try:
            line_start = max(1, int(item.get("line_start", 1)))
            line_end = max(line_start, int(item.get("line_end", line_start)))
        except (TypeError, ValueError):
            continue
        reason = str(item.get("reason", "")).strip()
        out.append(
            RcaLocation(
                file_path=file_path,
                line_start=line_start,
                line_end=line_end,
                reason=reason,
            )
        )
    if not out:
        raise ValueError("No valid likely_root_causes returned.")
    return out


def generate_rca_llm(
    bundle: RcaEvidenceBundle,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_retries: int = DEFAULT_MAX_RETRIES,
) -> RcaResult:
    if not _llm_enabled():
        return RcaResult(
            status="error",
            summary="",
            likely_root_causes=[],
            suggested_fix="",
            confidence=0.0,
            model=None,
            primary_file="",
            primary_line=None,
            attempts=0,
            error="LLM is not configured for RCA generation.",
        )

    model = _openai_model()
    base_url = _openai_base_url().rstrip("/")
    api_key = os.getenv("OPENAI_API_KEY")
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You output strict JSON only."},
            {"role": "user", "content": _prompt(bundle)},
        ],
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
    }

    last_error = "unknown error"
    for attempt in range(1, max_retries + 1):
        started = time.time()
        try:
            with httpx.Client(timeout=timeout_s) as client:
                response = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
                response.raise_for_status()
                data = response.json()

            content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
            parsed = _parse_json(str(content))
            locations = _normalize_locations(parsed.get("likely_root_causes"))
            summary = str(parsed.get("summary", "")).strip()
            suggested_fix = str(parsed.get("suggested_fix", "")).strip()
            if not summary:
                raise ValueError("RCA summary is empty.")
            primary_file = str(parsed.get("primary_file", "")).strip() or locations[0].file_path
            primary_line_raw = parsed.get("primary_line")
            primary_line: int | None
            if primary_line_raw is None:
                primary_line = locations[0].line_start
            else:
                primary_line = max(1, int(primary_line_raw))
            confidence = max(0.0, min(1.0, float(parsed.get("confidence", 0.0))))
            usage_raw = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            usage = {
                "prompt_tokens": int(usage_raw.get("prompt_tokens", 0)),
                "completion_tokens": int(usage_raw.get("completion_tokens", 0)),
                "total_tokens": int(usage_raw.get("total_tokens", 0)),
            }
            return RcaResult(
                status="success",
                summary=summary,
                likely_root_causes=locations,
                suggested_fix=suggested_fix,
                confidence=confidence,
                model=model,
                primary_file=primary_file,
                primary_line=primary_line,
                attempts=attempt,
                usage=usage,
                estimated_cost_usd=_cost_estimate_usd(model, usage),
                latency_s=round(time.time() - started, 4),
            )
        except Exception as exc:  # noqa: PERF203
            last_error = str(exc)
            if attempt >= max_retries:
                break
            sleep_s = min(2.5, 0.4 * (2 ** (attempt - 1))) + random.uniform(0.05, 0.2)
            time.sleep(sleep_s)

    return RcaResult(
        status="error",
        summary="",
        likely_root_causes=[],
        suggested_fix="",
        confidence=0.0,
        model=model,
        primary_file="",
        primary_line=None,
        attempts=max_retries,
        error=f"RCA LLM failed after {max_retries} attempts: {last_error}",
        latency_s=None,
    )
