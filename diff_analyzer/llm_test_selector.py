"""
LLM-assisted test selection for Dynamic Test Selection.

Given:
- changed file diffs (parsed into FileDiff objects)
- a candidate list of pytest test file paths

Return:
- a selected subset of test file paths
- a confidence score (0.0-1.0)

If the LLM is disabled or returns invalid output, fall back to heuristic
selection (the provided candidate tests).
"""

from __future__ import annotations

import os
import json
from dataclasses import dataclass
from typing import Any

import httpx  # type: ignore[import-not-found]

from diff_analyzer.parser import FileDiff

_SELECTION_CACHE: dict[str, "TestSelection"] = {}


@dataclass(frozen=True)
class TestSelection:
    selected_tests: list[str]
    confidence: float
    explanation: str
    model: str | None = None


def _clamp_float(n: float, lo: float, hi: float) -> float:
    try:
        v = float(n)
    except (TypeError, ValueError):
        v = lo
    return max(lo, min(hi, v))


def _llm_enabled() -> bool:
    # Matches the check used by risk scoring.
    return bool(os.getenv("OPENAI_API_KEY")) or bool(os.getenv("OPENAI_BASE_URL"))


def _openai_base_url() -> str:
    return os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")


def _openai_model() -> str:
    # Allow dedicated model override for selection latency tuning.
    return os.getenv("OPENAI_TEST_SELECTOR_MODEL", os.getenv("OPENAI_MODEL", "gpt-4o-mini"))


def _build_prompt(
    file_diffs: list[FileDiff],
    candidate_tests: list[str],
    risk_level: str | None,
    max_tests: int,
) -> str:
    changed_files = [
        {"path": d.file_path, "type": d.change_type.value, "additions": d.additions, "deletions": d.deletions}
        for d in file_diffs
    ]

    # Keep prompt concise; test lists can be large.
    candidate_preview = candidate_tests[:200]

    rubric = f"""
You are a test selection engine for a local pytest suite.

Task:
Choose the smallest subset of `candidate_tests` that should cover the changed code.

Rules:
- You MUST only select tests from `candidate_tests`.
- If you are uncertain or cannot infer coverage, return an empty list and low confidence.
- Prefer tests that correspond to changed modules by filename/import patterns.
- Return at most {max_tests} tests.

If `risk_level` is 'critical', be conservative (prefer selecting more tests).
If `risk_level` is 'low', be more aggressive (select fewer tests).
"""

    schema = {
        "selected_tests": f"array of strings (subset of candidate_tests, <= {max_tests})",
        "confidence": "number 0.0-1.0 (higher means you are confident selected tests cover changes)",
        "explanation": "short justification of the selection",
    }

    return (
        rubric.strip()
        + "\n\nRisk level (may be null):\n"
        + json.dumps({"risk_level": risk_level}, indent=2)
        + "\n\nChanged files:\n"
        + json.dumps(changed_files, indent=2)
        + "\n\nCandidate tests (first 200 shown if longer):\n"
        + json.dumps(candidate_preview, indent=2)
        + "\n\nRequired JSON schema:\n"
        + json.dumps(schema, indent=2)
    )


def _parse_llm_json(text: str) -> dict[str, Any] | None:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    return data


def select_tests_llm(
    file_diffs: list[FileDiff],
    candidate_tests: list[str],
    *,
    risk_level: str | None = None,
    risk_score: int | None = None,
    max_tests: int = 15,
    min_tests: int = 1,
    timeout_s: float = 20.0,
) -> TestSelection:
    """
    LLM selection with deterministic fallback.

    Returns `confidence=0.0` when LLM output is invalid so callers treat it as
    uncertainty and can fall back to running the full suite.
    """
    if not candidate_tests:
        return TestSelection(
            selected_tests=[],
            confidence=0.0,
            explanation="No candidate tests available to select from.",
            model=None,
        )

    if not _llm_enabled():
        # Heuristic fallback: run the candidate set as-is.
        return TestSelection(
            selected_tests=candidate_tests,
            confidence=1.0,
            explanation="LLM disabled; using heuristic candidate tests.",
            model="heuristic",
        )

    base_url = _openai_base_url().rstrip("/")
    model = _openai_model()
    min_tests = max(0, min(min_tests, len(candidate_tests)))

    changed_key = [
        {
            "path": d.file_path,
            "type": d.change_type.value,
            "a": d.additions,
            "d": d.deletions,
        }
        for d in file_diffs
    ]
    cache_key = json.dumps(
        {
            "changed": changed_key,
            "candidates": sorted(candidate_tests),
            "risk_level": risk_level,
            "risk_score": risk_score,
            "max_tests": max_tests,
            "min_tests": min_tests,
            "model": model,
        },
        sort_keys=True,
    )
    cached = _SELECTION_CACHE.get(cache_key)
    if cached is not None:
        return cached

    prompt = _build_prompt(
        file_diffs=file_diffs,
        candidate_tests=candidate_tests,
        risk_level=risk_level,
        max_tests=max_tests,
    )
    if risk_score is not None:
        prompt += "\n\nRisk score:\n" + json.dumps({"risk_score": risk_score}, indent=2)
    if min_tests > 0:
        prompt += (
            "\n\nSafety floor:\n"
            + json.dumps(
                {
                    "minimum_tests_required": min_tests,
                    "rule": "If uncertain, select at least this many high-value tests from candidate_tests.",
                },
                indent=2,
            )
        )

    headers: dict[str, str] = {"Content-Type": "application/json"}
    api_key = os.getenv("OPENAI_API_KEY")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "Return ONLY valid JSON."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
    }

    try:
        with httpx.Client(timeout=timeout_s) as client:
            resp = client.post(f"{base_url}/chat/completions", headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

        content = (
            data.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
        )
        parsed = _parse_llm_json(content)
        if not parsed:
            raise ValueError("LLM returned invalid JSON.")

        selected = parsed.get("selected_tests", [])
        confidence = _clamp_float(parsed.get("confidence", 0.0), 0.0, 1.0)
        explanation = str(parsed.get("explanation", "")).strip()

        if not isinstance(selected, list) or any(not isinstance(x, str) for x in selected):
            return TestSelection(
                selected_tests=candidate_tests,
                confidence=0.0,
                explanation="LLM returned non-list selected_tests; falling back.",
                model=model,
            )

        selected_clean = [x for x in selected if x in candidate_tests]
        if not selected_clean:
            return TestSelection(
                selected_tests=[],
                confidence=0.0,
                explanation=explanation or "LLM selected no tests (uncertain).",
                model=model,
            )

        # Enforce max_tests by truncation. If truncation occurs, caller will still
        # have the LLM's confidence signal; conservative fallbacks are handled elsewhere.
        selected_clean = selected_clean[:max_tests]
        if len(selected_clean) < min_tests:
            selected_clean = candidate_tests[:min_tests]

        result = TestSelection(
            selected_tests=selected_clean,
            confidence=confidence,
            explanation=explanation or "LLM selected tests based on changed files.",
            model=model,
        )
        _SELECTION_CACHE[cache_key] = result
        return result
    except Exception as e:
        # Uncertainty fallback.
        return TestSelection(
            selected_tests=candidate_tests,
            confidence=0.0,
            explanation=f"LLM test selection failed; falling back. Reason: {e}",
            model=model,
        )

