"""CI Test Runner - Executes tests and collects results."""

import json
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from .config import CIConfig
from .metrics import MetricsCollector, PipelineMetrics, TestMetric


@dataclass
class TestResult:
    """Result from a single test run."""

    test_name: str
    test_file: str
    outcome: str  # passed, failed, error, skipped
    duration: float
    message: str = ""
    stdout: str = ""
    stderr: str = ""


class CIRunner:
    """Main CI runner that executes tests and collects metrics."""

    def __init__(self, config: CIConfig | None = None):
        self.config = config or CIConfig()
        self.metrics_collector = MetricsCollector(self.config.report_dir)

    def run_all_tests(
        self,
        test_files: list[str] | None = None,
        commit_hash: str = "",
        branch: str = "",
        commit_message: str = "",
        repo_path: str | None = None,
    ) -> PipelineMetrics:
        """
        Run all tests (or specified test files) and collect metrics.

        Args:
            test_files: Optional list of specific test files to run. If None, runs all.
            commit_hash: Git commit hash for this run.
            branch: Git branch name for this run.
            commit_message: Commit subject line (for display in UI/reports).

        Returns:
            PipelineMetrics with all results.
        """
        run_id = str(uuid.uuid4())[:8]
        start_time = time.time()

        # Build pytest command
        cmd = self._build_pytest_command(test_files=test_files, repo_path=repo_path)

        # Execute tests
        print(f"\n{'='*60}")
        print(f"  CI Pipeline Run: {run_id}")
        print(f"  Branch: {branch or 'unknown'}")
        print(f"  Commit: {commit_hash or 'unknown'}")
        print(f"{'='*60}")
        print(f"\n▶ Running tests...")

        result = self._execute_pytest(cmd, repo_path=repo_path)
        total_duration = time.time() - start_time

        # Parse results
        test_metrics = self._parse_results(result)

        # Build pipeline metrics
        passed = sum(1 for t in test_metrics if t.status == "passed")
        failed = sum(1 for t in test_metrics if t.status == "failed")
        errors = sum(1 for t in test_metrics if t.status == "error")
        skipped = sum(1 for t in test_metrics if t.status == "skipped")

        pipeline_metrics = PipelineMetrics(
            run_id=run_id,
            total_tests=len(test_metrics),
            passed=passed,
            failed=failed,
            errors=errors,
            skipped=skipped,
            total_duration=total_duration,
            test_metrics=test_metrics,
            commit_hash=commit_hash,
            branch=branch,
            commit_message=commit_message,
        )

        # Store metrics
        self.metrics_collector.record_pipeline_run(pipeline_metrics)

        # Print summary
        self._print_summary(pipeline_metrics)

        return pipeline_metrics

    def run_selective_tests(
        self,
        test_files: list[str],
        commit_hash: str = "",
        branch: str = "",
        commit_message: str = "",
        repo_path: str | None = None,
    ) -> PipelineMetrics:
        """Run only the specified test files (for dynamic test selection)."""
        return self.run_all_tests(
            test_files=test_files,
            commit_hash=commit_hash,
            branch=branch,
            commit_message=commit_message,
            repo_path=repo_path,
        )

    def _build_pytest_command(
        self, test_files: list[str] | None = None, repo_path: str | None = None
    ) -> list[str]:
        """Build the pytest command with JSON reporting."""
        report_path = Path(self.config.report_dir) / "test_results.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)

        cmd = [
            "python", "-m", "pytest",
            "--json-report",
            f"--json-report-file={report_path}",
            "--json-report-indent=2",
            "-v",
            f"--timeout={self.config.test_timeout}" if False else "",  # timeout optional
        ]
        # Remove empty strings
        cmd = [c for c in cmd if c]

        if test_files:
            # If explicit test files are provided, use them as-is (relative to cwd)
            cmd.extend(test_files)
        elif not repo_path:
            # Fallback to configured test directory when no repo_path is given
            cmd.append(self.config.test_dir)

        return cmd

    def _execute_pytest(self, cmd: list[str], repo_path: str | None = None) -> dict:
        """Execute pytest and return parsed JSON results."""
        try:
            process = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.config.test_timeout,
                cwd=Path(repo_path) if repo_path else None,
            )

            # Read JSON report (stored under the CI project's report directory)
            report_path = Path(self.config.report_dir) / "test_results.json"
            if report_path.exists():
                return json.loads(report_path.read_text())
            else:
                # Fallback: parse from stdout
                return {
                    "summary": {},
                    "tests": [],
                    "exitcode": process.returncode,
                    "stdout": process.stdout,
                    "stderr": process.stderr,
                }
        except subprocess.TimeoutExpired:
            return {
                "summary": {},
                "tests": [],
                "exitcode": -1,
                "error": "Test execution timed out",
            }
        except Exception as e:
            return {
                "summary": {},
                "tests": [],
                "exitcode": -1,
                "error": str(e),
            }

    def _parse_results(self, result: dict) -> list[TestMetric]:
        """Parse pytest JSON results into TestMetric objects."""
        test_metrics = []

        for test in result.get("tests", []):
            nodeid = test.get("nodeid", "unknown")
            # Extract file and test name from nodeid (e.g., "tests/test_auth.py::TestClass::test_method")
            parts = nodeid.split("::")
            test_file = parts[0] if parts else "unknown"
            test_name = "::".join(parts[1:]) if len(parts) > 1 else nodeid

            outcome = test.get("outcome", "unknown")
            duration = test.get("duration", 0.0)

            # Get error message if failed
            error_msg = ""
            if outcome in ("failed", "error"):
                call_info = test.get("call", {})
                if isinstance(call_info, dict):
                    crash = call_info.get("crash", {})
                    error_msg = crash.get("message", "") if isinstance(crash, dict) else ""
                    if not error_msg:
                        longrepr = call_info.get("longrepr", "")
                        if isinstance(longrepr, str):
                            error_msg = longrepr[:500]

            test_metrics.append(
                TestMetric(
                    test_name=test_name,
                    test_file=test_file,
                    duration=duration,
                    status=outcome,
                    error_message=error_msg,
                )
            )

        return test_metrics

    def _print_summary(self, metrics: PipelineMetrics) -> None:
        """Print a formatted summary of the pipeline run."""
        status = "✅ PASSED" if metrics.success else "❌ FAILED"

        print(f"\n{'─'*60}")
        print(f"  Pipeline Result: {status}")
        print(f"{'─'*60}")
        print(f"  Total Tests:   {metrics.total_tests}")
        print(f"  Passed:        {metrics.passed}")
        print(f"  Failed:        {metrics.failed}")
        print(f"  Errors:        {metrics.errors}")
        print(f"  Skipped:       {metrics.skipped}")
        print(f"  Pass Rate:     {metrics.pass_rate}%")
        print(f"  Duration:      {metrics.total_duration:.3f}s")
        print(f"{'─'*60}")

        if metrics.failed > 0 or metrics.errors > 0:
            print("\n  Failed Tests:")
            for tm in metrics.test_metrics:
                if tm.status in ("failed", "error"):
                    print(f"    ✗ {tm.test_file}::{tm.test_name}")
                    if tm.error_message:
                        print(f"      → {tm.error_message[:200]}")
            print()
