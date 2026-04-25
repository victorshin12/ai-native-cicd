"""Metrics collection and storage for CI pipeline runs."""

import json
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path


@dataclass
class TestMetric:
    """Metrics for a single test."""

    test_name: str
    test_file: str
    duration: float  # seconds
    status: str  # "passed", "failed", "error", "skipped"
    error_message: str = ""

    @property
    def passed(self) -> bool:
        return self.status == "passed"


@dataclass
class PipelineMetrics:
    """Aggregate metrics for a full pipeline run."""

    run_id: str
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    total_tests: int = 0
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    total_duration: float = 0.0
    test_metrics: list[TestMetric] = field(default_factory=list)
    commit_hash: str = ""
    branch: str = ""
    commit_message: str = ""
    # Optional risk scoring info persisted with the run (for hook-triggered commits)
    risk: dict | None = None
    # ai-failure-explanation (persisted when a recorded run has failures)
    failure_explanation: dict | None = None
    # Structured RCA result (LLM-only, fail-closed on repeated errors)
    rca_result: dict | None = None
    # Raw execution logs captured from pytest process output.
    raw_stdout: str = ""
    raw_stderr: str = ""

    # Dynamic test selection metrics
    # - selection_mode: "full" means the full suite was executed
    # - selection_mode: "subset" means only selected tests were executed
    selection_mode: str = "full"
    selected_test_count: int = 0
    full_test_count: int = 0
    full_suite_duration: float | None = None
    runtime_saved_pct: float | None = None

    @property
    def pass_rate(self) -> float:
        if self.total_tests == 0:
            return 0.0
        return round((self.passed / self.total_tests) * 100, 2)

    @property
    def success(self) -> bool:
        return self.failed == 0 and self.errors == 0

    def summary(self) -> dict:
        out = {
            "run_id": self.run_id,
            "timestamp": self.timestamp,
            "total_tests": self.total_tests,
            "passed": self.passed,
            "failed": self.failed,
            "errors": self.errors,
            "skipped": self.skipped,
            "pass_rate": f"{self.pass_rate}%",
            "total_duration": f"{self.total_duration:.3f}s",
            "success": self.success,
            "commit_hash": self.commit_hash,
            "branch": self.branch,
            "commit_message": self.commit_message,
            "selection_mode": self.selection_mode,
            "selected_test_count": self.selected_test_count,
            "full_test_count": self.full_test_count if self.full_test_count else None,
            "full_suite_duration": (
                f"{self.full_suite_duration:.3f}s" if self.full_suite_duration is not None else None
            ),
            "runtime_saved_pct": self.runtime_saved_pct,
        }
        if isinstance(self.risk, dict):
            # Keep history payload small and consistent.
            out["risk_score"] = self.risk.get("score")
            out["risk_level"] = self.risk.get("level")
            out["risk_breaking_change_likely"] = self.risk.get("breaking_change_likely")
            # Expose risk details so the frontend can display LLM results per run.
            out["risk_model"] = self.risk.get("model")
            out["risk_confidence"] = self.risk.get("confidence")
            out["risk_signals"] = self.risk.get("signals", [])
            out["risk_explanation"] = self.risk.get("explanation")
        if isinstance(self.failure_explanation, dict):
            out["has_ai_failure_explanation"] = True
            out["failure_likely_file"] = self.failure_explanation.get("likely_file") or None
        elif not self.success:
            # Failed run but no blob yet (legacy runs): UI can still offer raw report.
            out["has_ai_failure_explanation"] = False
        if isinstance(self.rca_result, dict):
            out["has_rca"] = bool(self.rca_result.get("status") == "success")
            out["rca_status"] = self.rca_result.get("status")
            out["rca_confidence"] = self.rca_result.get("confidence")
            out["rca_model"] = self.rca_result.get("model")
            out["rca_primary_file"] = self.rca_result.get("primary_file")
            out["rca_primary_line"] = self.rca_result.get("primary_line")
        return out


class MetricsCollector:
    """Collects and stores metrics from CI pipeline runs."""

    def __init__(self, storage_dir: str = "ci_reports"):
        self.storage_dir = Path(storage_dir)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self._history: list[PipelineMetrics] = []

    def record_pipeline_run(self, metrics: PipelineMetrics) -> None:
        """Record a pipeline run's metrics."""
        self._save_metrics(metrics)
        # Refresh in-memory history so subsequent reads see this run
        self._load_history()

    def get_baseline(self) -> PipelineMetrics | None:
        """Get the baseline (first recorded) metrics.

        Always reload from disk so new runs are visible without restarting the API.
        """
        self._load_history()
        return self._history[0] if self._history else None

    def get_latest(self) -> PipelineMetrics | None:
        """Get the most recent metrics.

        Always reload from disk so new runs are visible without restarting the API.
        """
        self._load_history()
        return self._history[-1] if self._history else None

    def get_history(self) -> list[PipelineMetrics]:
        """Get all recorded metrics.

        Always reload from disk so the history reflects all runs.
        """
        self._load_history()
        return self._history

    def compare_with_baseline(self, current: PipelineMetrics) -> dict:
        """Compare current metrics with the baseline."""
        baseline = self.get_baseline()
        if baseline is None:
            return {"message": "No baseline available", "current": current.summary()}

        duration_diff = current.total_duration - baseline.total_duration
        duration_pct = (
            (duration_diff / baseline.total_duration * 100) if baseline.total_duration > 0 else 0
        )

        return {
            "baseline": baseline.summary(),
            "current": current.summary(),
            "comparison": {
                "duration_change": f"{duration_diff:+.3f}s",
                "duration_change_pct": f"{duration_pct:+.2f}%",
                "test_count_change": current.total_tests - baseline.total_tests,
                "pass_rate_change": f"{current.pass_rate - baseline.pass_rate:+.2f}%",
                "faster": duration_diff < 0,
            },
        }

    def get_by_run_id(self, run_id: str) -> PipelineMetrics | None:
        """Get metrics for a specific run id."""
        self._load_history()
        for m in self._history:
            if m.run_id == run_id:
                return m
        return None

    def _save_metrics(self, metrics: PipelineMetrics) -> None:
        """Save metrics to a JSON file."""
        filepath = self.storage_dir / f"run_{metrics.run_id}.json"
        data = {
            "run_id": metrics.run_id,
            "timestamp": metrics.timestamp,
            "total_tests": metrics.total_tests,
            "passed": metrics.passed,
            "failed": metrics.failed,
            "errors": metrics.errors,
            "skipped": metrics.skipped,
            "total_duration": metrics.total_duration,
            "commit_hash": metrics.commit_hash,
            "branch": metrics.branch,
            "commit_message": metrics.commit_message,
            "pass_rate": metrics.pass_rate,
            "risk": metrics.risk,
            "selection_mode": metrics.selection_mode,
            "selected_test_count": metrics.selected_test_count,
            "full_test_count": metrics.full_test_count,
            "full_suite_duration": metrics.full_suite_duration,
            "runtime_saved_pct": metrics.runtime_saved_pct,
            "failure_explanation": metrics.failure_explanation,
            "rca_result": metrics.rca_result,
            "raw_stdout": metrics.raw_stdout,
            "raw_stderr": metrics.raw_stderr,
            "test_metrics": [
                {
                    "test_name": tm.test_name,
                    "test_file": tm.test_file,
                    "duration": tm.duration,
                    "status": tm.status,
                    "error_message": tm.error_message,
                }
                for tm in metrics.test_metrics
            ],
        }
        filepath.write_text(json.dumps(data, indent=2))

    def _load_history(self) -> None:
        """Load historical metrics from storage directory."""
        self._history = []
        if not self.storage_dir.exists():
            return

        for filepath in sorted(self.storage_dir.glob("run_*.json")):
            try:
                data = json.loads(filepath.read_text())
                test_metrics = [
                    TestMetric(
                        test_name=tm["test_name"],
                        test_file=tm["test_file"],
                        duration=tm["duration"],
                        status=tm["status"],
                        error_message=tm.get("error_message", ""),
                    )
                    for tm in data.get("test_metrics", [])
                ]
                metrics = PipelineMetrics(
                    run_id=data["run_id"],
                    timestamp=data["timestamp"],
                    total_tests=data["total_tests"],
                    passed=data["passed"],
                    failed=data["failed"],
                    errors=data["errors"],
                    skipped=data["skipped"],
                    total_duration=data["total_duration"],
                    test_metrics=test_metrics,
                    commit_hash=data.get("commit_hash", ""),
                    branch=data.get("branch", ""),
                    commit_message=data.get("commit_message", ""),
                    risk=data.get("risk"),
                    selection_mode=data.get("selection_mode", "full"),
                    selected_test_count=data.get("selected_test_count", data.get("total_tests", 0)),
                    full_test_count=data.get("full_test_count", 0),
                    full_suite_duration=data.get("full_suite_duration"),
                    runtime_saved_pct=data.get("runtime_saved_pct"),
                    failure_explanation=data.get("failure_explanation"),
                    rca_result=data.get("rca_result"),
                    raw_stdout=data.get("raw_stdout", ""),
                    raw_stderr=data.get("raw_stderr", ""),
                )
                self._history.append(metrics)
            except (json.JSONDecodeError, KeyError):
                continue
        self._history.sort(key=lambda m: m.timestamp)
