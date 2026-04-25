"""
LLM-powered risk scoring engine (with deterministic fallback).

Given parsed git diffs, produce:
- quantitative risk score (0-100)
- human-readable explanation justifying the score

If no LLM credentials are configured, a heuristic scorer is used so the feature
works for demos out of the box.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any, Literal

import httpx  # type: ignore[import-not-found]

from diff_analyzer.parser import FileDiff, ChangeType


RiskLevel = Literal["low", "medium", "high", "critical"]
_RISK_CACHE: dict[str, RiskScoreResult] = {}


@dataclass(frozen=True)
class RiskScoreResult:
    score: int  # 0-100
    level: RiskLevel
    explanation: str
    signals: list[str]
    breaking_change_likely: bool
    confidence: float  # 0.0-1.0
    model: str | None = None  # e.g. "gpt-4.1-mini" or "heuristic"


def _clamp_int(n: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(n)))


def _level_from_score(score: int) -> RiskLevel:
    if score >= 85:
        return "critical"
    if score >= 60:
        return "high"
    if score >= 35:
        return "medium"
    return "low"


def _is_sensitive_path(path: str) -> bool:
    p = path.lower()
    sensitive = (
        "auth",
        "login",
        "permission",
        "rbac",
        "acl",
        "crypto",
        "encrypt",
        "jwt",
        "session",
        "payment",
        "billing",
        "invoice",
        "webhook",
        "migration",
        "schema",
        "db",
        "database",
        "infra",
        "deploy",
        "docker",
        "kubernetes",
        "helm",
        "terraform",
        "ci",
        ".github",
        "requirements",
        "package-lock",
        "package.json",
        "pyproject.toml",
        "config",
        "settings",
        "secrets",
    )
    return any(s in p for s in sensitive)


def _added_code_complexity_signals(added_lines: list[str]) -> int:
    # Extremely light-weight proxy signals for logic/complexity.
    joined = "\n".join(added_lines)
    tokens = 0
    tokens += len(re.findall(r"\b(if|elif|else)\b", joined))
    tokens += len(re.findall(r"\b(for|while)\b", joined))
    tokens += len(re.findall(r"\b(try|except|raise)\b", joined))
    tokens += len(re.findall(r"\b(and|or)\b", joined))
    tokens += len(re.findall(r"==|!=|<=|>=|<|>", joined))
    tokens += len(re.findall(r"\basync\b|\bawait\b", joined))
    tokens += len(re.findall(r"\bthread\b|\block\b|\bmutex\b|\bqueue\b", joined, flags=re.I))
    tokens += len(re.findall(r"\btimeout\b|\bretry\b|\bbackoff\b", joined, flags=re.I))
    return tokens


def _build_diff_summary(file_diffs: list[FileDiff], max_files: int = 40) -> dict[str, Any]:
    files = []
    for d in file_diffs[:max_files]:
        added_preview: list[str] = []
        removed_preview: list[str] = []
        for h in d.hunks[:3]:
            added_preview.extend(h.added_lines[:6])
            removed_preview.extend(h.removed_lines[:4])
        files.append(
            {
                "path": d.file_path,
                "change_type": d.change_type.value,
                "additions": d.additions,
                "deletions": d.deletions,
                "is_test_file": d.is_test_file,
                "module_path": d.module_path,
                "added_preview": added_preview,
                "removed_preview": removed_preview,
            }
        )
    total_add = sum(d.additions for d in file_diffs)
    total_del = sum(d.deletions for d in file_diffs)
    changed_files = len(file_diffs)
    return {
        "changed_files": changed_files,
        "total_additions": total_add,
        "total_deletions": total_del,
        "files": files,
        "truncated": len(file_diffs) > max_files,
    }


def score_risk_heuristic(file_diffs: list[FileDiff]) -> RiskScoreResult:
    changed_files = len(file_diffs)
    total_add = sum(d.additions for d in file_diffs)
    total_del = sum(d.deletions for d in file_diffs)
    total_churn = total_add + total_del

    sensitive_files = [d for d in file_diffs if _is_sensitive_path(d.file_path)]
    test_files = [d for d in file_diffs if d.is_test_file]
    source_files = [d for d in file_diffs if not d.is_test_file]

    deleted_files = sum(1 for d in file_diffs if d.change_type == ChangeType.DELETED)
    renamed_files = sum(1 for d in file_diffs if d.change_type == ChangeType.RENAMED)

    complexity = 0
    for d in file_diffs:
        for h in d.hunks:
            complexity += _added_code_complexity_signals(h.added_lines)

    score = 10
    signals: list[str] = []

    # Breadth / churn
    if changed_files >= 10:
        score += 20
        signals.append("Many files changed (broad surface area).")
    elif changed_files >= 5:
        score += 12
        signals.append("Several files changed (moderate surface area).")

    if total_churn >= 800:
        score += 25
        signals.append("Large diff (high churn).")
    elif total_churn >= 250:
        score += 15
        signals.append("Medium-to-large diff (moderate churn).")
    elif total_churn >= 80:
        score += 8
        signals.append("Moderate diff size.")

    # Sensitive paths
    if sensitive_files:
        score += min(25, 8 + 3 * len(sensitive_files))
        signals.append("Touches sensitive areas (auth/config/infra/deps/db/etc.).")

    # Breaking-change proxies
    breaking_change_likely = False
    if deleted_files > 0:
        score += min(15, 6 + 3 * deleted_files)
        signals.append("Deletes files/sections (possible breaking change).")
        breaking_change_likely = True

    if renamed_files > 0:
        score += min(10, 4 + 2 * renamed_files)
        signals.append("Renames files (may break imports/paths).")
        breaking_change_likely = True

    if total_del > 0 and total_del >= total_add * 1.5 and total_del >= 60:
        score += 10
        signals.append("More deletions than additions (refactor/removal risk).")
        breaking_change_likely = True

    # Complexity proxy
    if complexity >= 120:
        score += 18
        signals.append("Significant new logic complexity added.")
    elif complexity >= 50:
        score += 10
        signals.append("Moderate new logic complexity added.")

    # Tests reduce risk a bit
    if source_files and not test_files:
        score += 10
        signals.append("No tests changed alongside source changes.")
    elif test_files and source_files:
        score -= 7
        signals.append("Includes test updates alongside source changes.")

    score = _clamp_int(score, 0, 100)
    level = _level_from_score(score)

    explanation_parts = [
        f"Risk score **{score}/100** ({level}).",
        f"Changed {changed_files} files with {total_add} additions and {total_del} deletions.",
    ]
    if signals:
        explanation_parts.append("Key signals: " + " ".join(signals))

    return RiskScoreResult(
        score=score,
        level=level,
        explanation=" ".join(explanation_parts),
        signals=signals[:8],
        breaking_change_likely=breaking_change_likely,
        confidence=0.55,
        model="heuristic",
    )


def _llm_enabled() -> bool:
    return bool(os.getenv("OPENAI_API_KEY")) or bool(os.getenv("OPENAI_BASE_URL"))


def _openai_base_url() -> str:
    # Support both OpenAI and OpenAI-compatible gateways.
    return os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")


def _openai_model() -> str:
    # Allow a faster/cheaper dedicated model for pre-execution risk scoring.
    return os.getenv("OPENAI_RISK_MODEL", os.getenv("OPENAI_MODEL", "gpt-4o-mini"))


def _risk_prompt(summary: dict[str, Any]) -> str:
    schema = {
        "score": "integer 0-100",
        "level": "one of: low|medium|high|critical",
        "breaking_change_likely": "boolean",
        "confidence": "number 0.0-1.0 (your confidence in this assessment)",
        "signals": "array of 3-8 short strings, each a risk factor",
        "explanation": "1-4 sentences, plain English justification",
        "score_breakdown": {
            "breadth_files_touched": "0-25",
            "churn_lines_changed": "0-25",
            "logic_complexity": "0-25",
            "breaking_change_potential": "0-25",
        },
    }

    rubric = """
You are a CI risk scoring engine. Your job is to score the RISK of a code change.

Return ONLY valid JSON matching the required schema. No markdown, no extra keys.

Scoring rubric (0-100 total):
- breadth_files_touched (0-25): more files/modules → higher risk
- churn_lines_changed (0-25): more additions/deletions → higher risk
- logic_complexity (0-25): more branching/async/error-handling/security-critical logic → higher risk
- breaking_change_potential (0-25): deletions, renames, API signature changes, config/dependency changes → higher risk

Guidelines:
- Prefer consistency and structure over creativity.
- If changes touch auth/security/payments/infra/deps/db/migrations, treat as higher risk.
- Test additions/updates can reduce risk slightly, but cannot override major breaking-change signals.
- Level mapping: low 0-34, medium 35-59, high 60-84, critical 85-100.
""".strip()

    return (
        rubric
        + "\n\nRequired JSON schema:\n"
        + json.dumps(schema, indent=2)
        + "\n\nDiff summary (input):\n"
        + json.dumps(summary, indent=2)
    )


def _parse_llm_json(text: str) -> dict[str, Any] | None:
    try:
        data = json.loads(text)
        if not isinstance(data, dict):
            return None
        return data
    except json.JSONDecodeError:
        return None


def score_risk_llm(file_diffs: list[FileDiff], timeout_s: float = 20.0) -> RiskScoreResult:
    """
    LLM-backed risk scoring.

    Uses an OpenAI-compatible Chat Completions endpoint.
    Env vars:
    - OPENAI_API_KEY (optional if your OPENAI_BASE_URL doesn't require it)
    - OPENAI_BASE_URL (default https://api.openai.com/v1)
    - OPENAI_MODEL (default gpt-4o-mini)
    """
    summary = _build_diff_summary(file_diffs)
    cache_key = json.dumps(summary, sort_keys=True)
    cached = _RISK_CACHE.get(cache_key)
    if cached is not None:
        return cached
    prompt = _risk_prompt(summary)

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
        data.get("choices", [{}])[0]
        .get("message", {})
        .get("content", "")
    )
    parsed = _parse_llm_json(content)
    if not parsed:
        # If model returns invalid JSON for any reason, fall back.
        return score_risk_heuristic(file_diffs)

    score = _clamp_int(int(parsed.get("score", 0)), 0, 100)
    level = parsed.get("level")
    if level not in ("low", "medium", "high", "critical"):
        level = _level_from_score(score)

    signals = parsed.get("signals") if isinstance(parsed.get("signals"), list) else []
    signals = [str(s) for s in signals][:10]
    # Make it explicit in the UI/history when the LLM path was used.
    signals.insert(0, f"Risk scored with LLM ({model}).")

    explanation = str(parsed.get("explanation", "")).strip()
    if not explanation:
        explanation = f"Risk score {score}/100 ({level})."

    breaking = bool(parsed.get("breaking_change_likely", False))
    conf_raw = parsed.get("confidence", 0.6)
    try:
        confidence = float(conf_raw)
    except (TypeError, ValueError):
        confidence = 0.6
    confidence = max(0.0, min(1.0, confidence))

    result = RiskScoreResult(
        score=score,
        level=level,  # type: ignore[assignment]
        explanation=explanation,
        signals=signals[:8],
        breaking_change_likely=breaking,
        confidence=confidence,
        model=model,
    )
    _RISK_CACHE[cache_key] = result
    return result


def score_risk(file_diffs: list[FileDiff]) -> RiskScoreResult:
    if not file_diffs:
        return RiskScoreResult(
            score=0,
            level="low",
            explanation="Risk score **0/100** (low). No changes detected.",
            signals=[],
            breaking_change_likely=False,
            confidence=0.9,
            model="heuristic",
        )
    if _llm_enabled():
        try:
            return score_risk_llm(file_diffs)
        except Exception:
            return score_risk_heuristic(file_diffs)
    return score_risk_heuristic(file_diffs)

