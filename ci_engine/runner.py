"""CI Test Runner - Executes tests and collects results."""

import json
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from .config import CIConfig
from .failure_explanation import explain_test_failures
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
        risk: dict | None = None,
        repo_path: str | None = None,
        selection_mode: str = "full",
        full_suite_duration_reference: float | None = None,
        full_test_count_reference: int | None = None,
        record: bool = True,
        print_summary: bool = True,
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
        cmd, report_path = self._build_pytest_command(
            test_files=test_files, repo_path=repo_path
        )

        # Execute tests
        if print_summary:
            print(f"\n{'='*60}")
            print(f"  CI Pipeline Run: {run_id}")
            print(f"  Branch: {branch or 'unknown'}")
            print(f"  Commit: {commit_hash or 'unknown'}")
            print(f"{'='*60}")
            print(f"\n▶ Running tests...")

        result = self._execute_pytest(cmd, report_path=report_path, repo_path=repo_path)
        total_duration = time.time() - start_time

        # Parse results
        test_metrics = self._parse_results(result)

        # Build pipeline metrics
        selected_test_count = len(test_metrics)
        passed = sum(1 for t in test_metrics if t.status == "passed")
        failed = sum(1 for t in test_metrics if t.status == "failed")
        errors = sum(1 for t in test_metrics if t.status == "error")
        skipped = sum(1 for t in test_metrics if t.status == "skipped")

        full_test_count = selected_test_count
        full_suite_duration = total_duration
        runtime_saved_pct: float | None = None

        # If the caller provided a reference full-suite duration, compute runtime delta.
        if full_suite_duration_reference and full_suite_duration_reference > 0:
            full_suite_duration = full_suite_duration_reference
            if full_test_count_reference is not None:
                full_test_count = int(full_test_count_reference)
            else:
                full_test_count = selected_test_count
            runtime_saved_pct = round(
                ((full_suite_duration_reference - total_duration) / full_suite_duration_reference) * 100,
                2,
            )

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
            risk=risk,
            selection_mode=selection_mode,
            selected_test_count=selected_test_count,
            full_test_count=full_test_count,
            full_suite_duration=full_suite_duration,
            runtime_saved_pct=runtime_saved_pct,
            raw_stdout=str(result.get("stdout", "")),
            raw_stderr=str(result.get("stderr", "")),
        )

        if record and not pipeline_metrics.success:
            pipeline_metrics.failure_explanation = explain_test_failures(
                pipeline_metrics.test_metrics
            ).as_dict()

        # Store metrics
        if record:
            self.metrics_collector.record_pipeline_run(pipeline_metrics)

        # Print summary
        if print_summary:
            self._print_summary(pipeline_metrics)

        return pipeline_metrics

    def run_selective_tests(
        self,
        test_files: list[str],
        commit_hash: str = "",
        branch: str = "",
        commit_message: str = "",
        repo_path: str | None = None,
        risk: dict | None = None,
        full_suite_duration_reference: float | None = None,
        full_test_count_reference: int | None = None,
        record: bool = True,
        print_summary: bool = True,
    ) -> PipelineMetrics:
        """Run only the specified test files (for dynamic test selection)."""
        return self.run_all_tests(
            test_files=test_files,
            commit_hash=commit_hash,
            branch=branch,
            commit_message=commit_message,
            repo_path=repo_path,
            risk=risk,
            selection_mode="subset",
            full_suite_duration_reference=full_suite_duration_reference,
            full_test_count_reference=full_test_count_reference,
            record=record,
            print_summary=print_summary,
        )

    def _build_pytest_command(
        self, test_files: list[str] | None = None, repo_path: str | None = None
    ) -> tuple[list[str], Path]:
        """Build the pytest command with JSON reporting."""
        # Use an absolute report path so the file is readable regardless of cwd.
        report_path = (Path(self.config.report_dir) / "test_results.json").resolve()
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

        return cmd, report_path

    def _execute_pytest(
        self, cmd: list[str], report_path: Path, repo_path: str | None = None
    ) -> dict:
        """Execute pytest and return parsed JSON results."""
        try:
            process = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.config.test_timeout,
                cwd=Path(repo_path) if repo_path else None,
            )

            if report_path.exists():
                parsed = json.loads(report_path.read_text())
                parsed["stdout"] = process.stdout
                parsed["stderr"] = process.stderr
                parsed["exitcode"] = process.returncode
                return parsed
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
        test_metrics: list[TestMetric] = []

        # Some pytest-json-report versions populate `tests`, but others leave it empty
        # and instead provide detailed results under `collectors`.
        direct_tests = result.get("tests") or []
        if isinstance(direct_tests, list) and direct_tests:
            for test in direct_tests:
                nodeid = test.get("nodeid", "unknown")
                # Extract file and test name from nodeid (e.g., "tests/test_auth.py::test_x")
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
                        error_msg = (
                            crash.get("message", "") if isinstance(crash, dict) else ""
                        )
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

        collectors = result.get("collectors") or []
        if not isinstance(collectors, list) or not collectors:
            return []

        seen: set[tuple[str, str]] = set()

        def _split_nodeid(nodeid: str) -> tuple[str, str]:
            # Example: "tests/test_string_utils.py::test_reverse"
            if "::" not in nodeid:
                return nodeid, nodeid
            file_part, name_part = nodeid.split("::", 1)
            return file_part, name_part

        for collector in collectors:
            if not isinstance(collector, dict):
                continue

            outcome = collector.get("outcome", "unknown")
            nodeid = collector.get("nodeid", "unknown")
            items = collector.get("result") or []

            # Pull per-function test items when present.
            if isinstance(items, list) and items:
                for item in items:
                    if not isinstance(item, dict):
                        continue

                    item_nodeid = item.get("nodeid", "")
                    item_type = item.get("type")

                    # `collectors` often include both Modules and Functions; only Functions map to real tests.
                    # Function nodeid format includes `::`.
                    if not isinstance(item_nodeid, str) or "::" not in item_nodeid:
                        continue
                    if item_type not in (None, "Function", "TestCase"):
                        continue

                    test_file, test_name = _split_nodeid(item_nodeid)
                    key = (test_file, test_name)
                    if key in seen:
                        continue
                    seen.add(key)

                    error_msg = ""
                    if outcome in ("failed", "error"):
                        longrepr = collector.get("longrepr", "")
                        if isinstance(longrepr, str) and longrepr:
                            error_msg = longrepr[:500]

                    test_metrics.append(
                        TestMetric(
                            test_name=test_name,
                            test_file=test_file,
                            duration=0.0,
                            status=outcome,
                            error_message=error_msg,
                        )
                    )

                continue

            # If the module fails to import, pytest-json-report may not list individual test cases.
            # In that case, we synthesize a single failing metric so the dashboard doesn't show 0/0.
            if outcome in ("failed", "error"):
                test_file = nodeid if isinstance(nodeid, str) else "unknown"
                key = (test_file, "__import__")
                if key not in seen:
                    seen.add(key)
                    longrepr = collector.get("longrepr", "")
                    error_msg = longrepr[:500] if isinstance(longrepr, str) else ""
                    test_metrics.append(
                        TestMetric(
                            test_name="__import__",
                            test_file=test_file,
                            duration=0.0,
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
