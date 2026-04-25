"""Final-report metrics for the demo pipeline."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from ci_engine.metrics import PipelineMetrics

_FAULT_TAG_RE = re.compile(r"fault:([^\s:]+):(\d+)")


@dataclass(frozen=True)
class AggregatedFinalMetrics:
    # Number of valid runs (total_tests > 0) used for the aggregates below.
    run_count: int
    # Number of input runs with total_tests == 0 (e.g. empty collection runs).
    excluded_runs: int
    test_execution_speedup_seconds: float
    average_test_reduction_ratio: float
    average_cost_per_commit_usd: float
    average_tokens_per_commit: float
    defect_escape_rate: float
    risk_score_correlation: float | None
    rca_precision: float | None
    confidence_calibration_mae: float | None
    fallback_activation_rate: float

    def as_dict(self) -> dict:
        return {
            "run_count": self.run_count,
            "excluded_runs": self.excluded_runs,
            "test_execution_speedup_seconds": self.test_execution_speedup_seconds,
            "average_test_reduction_ratio": self.average_test_reduction_ratio,
            "average_cost_per_commit_usd": self.average_cost_per_commit_usd,
            "average_tokens_per_commit": self.average_tokens_per_commit,
            "defect_escape_rate": self.defect_escape_rate,
            "risk_score_correlation": self.risk_score_correlation,
            "rca_precision": self.rca_precision,
            "confidence_calibration_mae": self.confidence_calibration_mae,
            "fallback_activation_rate": self.fallback_activation_rate,
        }


def _safe_div(n: float, d: float) -> float:
    if d == 0:
        return 0.0
    return n / d


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2 or len(ys) < 2 or len(xs) != len(ys):
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=False))
    den_x = math.sqrt(sum((x - mean_x) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - mean_y) ** 2 for y in ys))
    den = den_x * den_y
    if den == 0:
        return None
    return round(num / den, 4)


def _parse_ground_truth(commit_message: str) -> tuple[str, int] | None:
    match = _FAULT_TAG_RE.search(commit_message or "")
    if not match:
        return None
    return match.group(1), int(match.group(2))


def _rca_matches_ground_truth(rca_blob: dict, gt_file: str, gt_line: int) -> bool:
    primary_file = str(rca_blob.get("primary_file", ""))
    primary_line = int(rca_blob.get("primary_line", 0) or 0)
    if primary_file.endswith(gt_file) and primary_line > 0 and abs(primary_line - gt_line) <= 5:
        return True

    locations = rca_blob.get("likely_root_causes")
    if not isinstance(locations, list):
        return False
    for loc in locations:
        if not isinstance(loc, dict):
            continue
        file_path = str(loc.get("file_path", ""))
        if not file_path.endswith(gt_file):
            continue
        line_start = int(loc.get("line_start", 0) or 0)
        line_end = int(loc.get("line_end", 0) or 0)
        if line_start <= 0 or line_end <= 0:
            continue
        if line_start <= gt_line <= line_end:
            return True
        if abs(line_start - gt_line) <= 5 or abs(line_end - gt_line) <= 5:
            return True
    return False


def aggregate_final_metrics(history: list[PipelineMetrics]) -> AggregatedFinalMetrics:
    if not history:
        return AggregatedFinalMetrics(
            run_count=0,
            excluded_runs=0,
            test_execution_speedup_seconds=0.0,
            average_test_reduction_ratio=0.0,
            average_cost_per_commit_usd=0.0,
            average_tokens_per_commit=0.0,
            defect_escape_rate=0.0,
            risk_score_correlation=None,
            rca_precision=None,
            confidence_calibration_mae=None,
            fallback_activation_rate=0.0,
        )

    valid_runs = [r for r in history if r.total_tests > 0]
    excluded_runs = max(0, len(history) - len(valid_runs))
    if not valid_runs:
        return AggregatedFinalMetrics(
            run_count=0,
            excluded_runs=excluded_runs,
            test_execution_speedup_seconds=0.0,
            average_test_reduction_ratio=0.0,
            average_cost_per_commit_usd=0.0,
            average_tokens_per_commit=0.0,
            defect_escape_rate=0.0,
            risk_score_correlation=None,
            rca_precision=None,
            confidence_calibration_mae=None,
            fallback_activation_rate=0.0,
        )

    net_speedup = 0.0
    reduction_values: list[float] = []
    cost_values: list[float] = []
    token_values: list[float] = []
    defect_escapes = 0
    evaluated_escapes = 0
    risk_scores: list[float] = []
    breadth_values: list[float] = []
    rca_correct = 0
    rca_total = 0
    calibration_errors: list[float] = []
    fallback_count = 0
    rca_runs = 0

    for run in valid_runs:
        full_count = run.full_test_count if run.full_test_count else run.total_tests
        if full_count > 0:
            reduction_values.append(1.0 - (run.total_tests / full_count))
            breadth_values.append(run.total_tests / full_count)

        full_duration = run.full_suite_duration if run.full_suite_duration else run.total_duration
        # Test-only speedup: compare test execution durations only.
        # AI/API latency is intentionally excluded from this metric.
        runtime_saved = full_duration - run.total_duration
        net_speedup += runtime_saved

        rca_blob = run.rca_result if isinstance(run.rca_result, dict) else {}

        if isinstance(run.risk, dict) and isinstance(run.risk.get("score"), int):
            risk_scores.append(float(run.risk.get("score")))

        if run.selection_mode == "subset":
            eval_blob = run.risk if isinstance(run.risk, dict) else {}
            if "defect_escape" in eval_blob:
                evaluated_escapes += 1
                if bool(eval_blob.get("defect_escape", False)):
                    defect_escapes += 1

        if isinstance(rca_blob, dict) and rca_blob:
            rca_runs += 1
            if rca_blob.get("model") == "heuristic":
                fallback_count += 1
            usage = rca_blob.get("usage") if isinstance(rca_blob.get("usage"), dict) else {}
            token_values.append(float(usage.get("total_tokens", 0) or 0))
            cost_values.append(float(rca_blob.get("estimated_cost_usd", 0.0) or 0.0))

            gt = _parse_ground_truth(run.commit_message)
            if gt:
                rca_total += 1
                gt_file, gt_line = gt
                correct = _rca_matches_ground_truth(rca_blob, gt_file, gt_line)
                if correct:
                    rca_correct += 1
                conf = float(rca_blob.get("confidence", 0.0) or 0.0)
                calibration_errors.append(abs(conf - (1.0 if correct else 0.0)))

    aligned = min(len(risk_scores), len(breadth_values))
    risk_corr = _pearson(risk_scores[:aligned], breadth_values[:aligned]) if aligned >= 2 else None
    rca_precision = _safe_div(rca_correct, rca_total) if rca_total > 0 else None
    calibration = sum(calibration_errors) / len(calibration_errors) if calibration_errors else None
    fallback_activation_rate = _safe_div(fallback_count, rca_runs) if rca_runs else 0.0

    return AggregatedFinalMetrics(
        run_count=len(valid_runs),
        excluded_runs=excluded_runs,
        test_execution_speedup_seconds=round(net_speedup, 4),
        average_test_reduction_ratio=round(sum(reduction_values) / len(reduction_values), 4)
        if reduction_values
        else 0.0,
        average_cost_per_commit_usd=round(sum(cost_values) / len(cost_values), 6) if cost_values else 0.0,
        average_tokens_per_commit=round(sum(token_values) / len(token_values), 2) if token_values else 0.0,
        defect_escape_rate=round(_safe_div(defect_escapes, evaluated_escapes), 4),
        risk_score_correlation=risk_corr,
        rca_precision=round(rca_precision, 4) if rca_precision is not None else None,
        confidence_calibration_mae=round(calibration, 4) if calibration is not None else None,
        fallback_activation_rate=round(fallback_activation_rate, 4),
    )
