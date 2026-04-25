"""RCA evidence parsing from CI run artifacts and git diffs."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from ci_engine.metrics import PipelineMetrics
from diff_analyzer.parser import FileDiff

MAX_TRACE_SNIPPET_CHARS = 4000
MAX_LOG_CHARS = 12000

_SYMBOL_RE = re.compile(r"^\s*(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)")


@dataclass(frozen=True)
class FailedTestEvidence:
    test_file: str
    test_name: str
    status: str
    error_message: str


@dataclass(frozen=True)
class RcaEvidenceBundle:
    run_id: str
    commit_hash: str
    branch: str
    commit_message: str
    failed_tests: list[FailedTestEvidence]
    trace_snippets: list[str]
    changed_files: list[str]
    changed_line_ranges: dict[str, list[dict[str, int]]]
    candidate_functions: dict[str, list[str]]
    prior_explanation: dict[str, Any] | None
    raw_stdout: str
    raw_stderr: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "commit_hash": self.commit_hash,
            "branch": self.branch,
            "commit_message": self.commit_message,
            "failed_tests": [asdict(t) for t in self.failed_tests],
            "trace_snippets": self.trace_snippets,
            "changed_files": self.changed_files,
            "changed_line_ranges": self.changed_line_ranges,
            "candidate_functions": self.candidate_functions,
            "prior_explanation": self.prior_explanation,
            "raw_stdout": self.raw_stdout,
            "raw_stderr": self.raw_stderr,
        }


def _trim(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 20] + "\n... [truncated]"


def _extract_candidate_symbols(file_diff: FileDiff) -> list[str]:
    symbols: list[str] = []
    for hunk in file_diff.hunks:
        for line in hunk.added_lines + hunk.removed_lines:
            match = _SYMBOL_RE.match(line)
            if match:
                symbols.append(match.group(1))
    # Keep order but deduplicate.
    seen: set[str] = set()
    out: list[str] = []
    for symbol in symbols:
        if symbol not in seen:
            seen.add(symbol)
            out.append(symbol)
    return out


def _extract_changed_line_ranges(file_diff: FileDiff) -> list[dict[str, int]]:
    ranges: list[dict[str, int]] = []
    for hunk in file_diff.hunks:
        start_line = max(1, int(hunk.start_line))
        end_line = max(start_line, int(hunk.end_line))
        ranges.append({"start_line": start_line, "end_line": end_line})
    return ranges


def build_rca_evidence_bundle(
    metrics: PipelineMetrics,
    file_diffs: list[FileDiff],
    prior_explanation: dict[str, Any] | None = None,
) -> RcaEvidenceBundle:
    failed_tests = [
        FailedTestEvidence(
            test_file=tm.test_file,
            test_name=tm.test_name,
            status=tm.status,
            error_message=_trim(tm.error_message or "", MAX_TRACE_SNIPPET_CHARS),
        )
        for tm in metrics.test_metrics
        if tm.status in ("failed", "error")
    ]
    trace_snippets = [t.error_message for t in failed_tests if t.error_message]
    changed_files = [d.file_path for d in file_diffs]
    changed_line_ranges = {
        d.file_path: _extract_changed_line_ranges(d) for d in file_diffs
    }
    candidate_functions = {
        d.file_path: _extract_candidate_symbols(d) for d in file_diffs
    }
    effective_prior = prior_explanation if prior_explanation is not None else metrics.failure_explanation

    return RcaEvidenceBundle(
        run_id=metrics.run_id,
        commit_hash=metrics.commit_hash,
        branch=metrics.branch,
        commit_message=metrics.commit_message,
        failed_tests=failed_tests,
        trace_snippets=trace_snippets,
        changed_files=changed_files,
        changed_line_ranges=changed_line_ranges,
        candidate_functions=candidate_functions,
        prior_explanation=effective_prior if isinstance(effective_prior, dict) else None,
        raw_stdout=_trim(metrics.raw_stdout, MAX_LOG_CHARS),
        raw_stderr=_trim(metrics.raw_stderr, MAX_LOG_CHARS),
    )
