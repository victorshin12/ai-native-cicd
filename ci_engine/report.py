"""Report generation for CI pipeline runs."""

import json
from datetime import datetime
from pathlib import Path

from .metrics import MetricsCollector, PipelineMetrics
from .final_metrics import aggregate_final_metrics


class ReportGenerator:
    """Generates performance reports for CI pipeline runs."""

    def __init__(self, metrics_collector: MetricsCollector):
        self.metrics = metrics_collector

    def generate_baseline_report(self, current: PipelineMetrics) -> dict:
        """Generate a baseline report from a pipeline run."""
        report = {
            "report_type": "baseline",
            "generated_at": datetime.now().isoformat(),
            "pipeline_summary": current.summary(),
            "risk": current.risk,
            "failure_explanation": current.failure_explanation,
            "rca_result": current.rca_result,
            "test_details": self._get_test_details(current),
            "performance_profile": self._get_performance_profile(current),
        }
        return report

    def generate_comparison_report(self, current: PipelineMetrics) -> dict:
        """Generate a comparison report against the baseline."""
        comparison = self.metrics.compare_with_baseline(current)
        baseline = self.metrics.get_baseline()

        report = {
            "report_type": "comparison",
            "generated_at": datetime.now().isoformat(),
            "comparison": comparison,
            "current_test_details": self._get_test_details(current),
        }

        if baseline:
            report["baseline_test_details"] = self._get_test_details(baseline)
            report["per_test_comparison"] = self._compare_test_durations(baseline, current)

        return report

    def generate_full_report(self, current: PipelineMetrics) -> dict:
        """Generate a comprehensive report with baseline and history."""
        history = self.metrics.get_history()

        report = {
            "report_type": "full",
            "generated_at": datetime.now().isoformat(),
            "current_run": current.summary(),
            "risk": current.risk,
            "failure_explanation": current.failure_explanation,
            "rca_result": current.rca_result,
            "test_details": self._get_test_details(current),
            "performance_profile": self._get_performance_profile(current),
            "history_summary": [m.summary() for m in history],
        }

        baseline = self.metrics.get_baseline()
        if baseline:
            report["comparison_with_baseline"] = self.metrics.compare_with_baseline(current)

        return report

    def generate_final_report(self, runs: list[PipelineMetrics]) -> dict:
        """Generate final project report from a selected run set."""
        # Metrics aggregates intentionally ignore empty runs (0 tests collected) because they skew averages.
        valid_runs = [r for r in runs if r.total_tests > 0]
        aggregates = aggregate_final_metrics(runs).as_dict()
        return {
            "report_type": "final",
            "generated_at": datetime.now().isoformat(),
            "total_runs": len(valid_runs),
            "excluded_runs": max(0, len(runs) - len(valid_runs)),
            "raw_total_runs": len(runs),
            "metrics": aggregates,
            "runs": [r.summary() for r in valid_runs],
        }

    def save_report(self, report: dict, output_dir: str = "ci_reports") -> str:
        """Save a report to a JSON file."""
        out_path = Path(output_dir)
        out_path.mkdir(parents=True, exist_ok=True)

        filename = f"report_{report['report_type']}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        filepath = out_path / filename
        filepath.write_text(json.dumps(report, indent=2))
        return str(filepath)

    def print_report(self, report: dict) -> None:
        """Print a formatted report to console."""
        report_type = report.get("report_type", "unknown")
        print(f"\n{'='*70}")
        print(f"  CI Performance Report ({report_type.upper()})")
        print(f"  Generated: {report.get('generated_at', 'unknown')}")
        print(f"{'='*70}")

        if "pipeline_summary" in report:
            self._print_summary_section(report["pipeline_summary"])

        if "comparison" in report and isinstance(report["comparison"], dict):
            comp = report["comparison"]
            if "comparison" in comp:
                self._print_comparison_section(comp["comparison"])

        if "performance_profile" in report:
            self._print_performance_profile(report["performance_profile"])

        print(f"{'='*70}\n")

    def _get_test_details(self, metrics: PipelineMetrics) -> list[dict]:
        """Get detailed info for each test."""
        return sorted(
            [
                {
                    "test_name": tm.test_name,
                    "test_file": tm.test_file,
                    "duration": f"{tm.duration:.4f}s",
                    "duration_raw": tm.duration,
                    "status": tm.status,
                    "error_message": tm.error_message,
                }
                for tm in metrics.test_metrics
            ],
            key=lambda x: x["duration_raw"],
            reverse=True,
        )

    def _get_performance_profile(self, metrics: PipelineMetrics) -> dict:
        """Generate performance profile (slowest tests, distribution by file, etc.)."""
        # Group by file
        by_file: dict[str, list] = {}
        for tm in metrics.test_metrics:
            by_file.setdefault(tm.test_file, []).append(tm)

        file_stats = {}
        for file, tests in by_file.items():
            durations = [t.duration for t in tests]
            file_stats[file] = {
                "test_count": len(tests),
                "total_duration": f"{sum(durations):.4f}s",
                "avg_duration": f"{sum(durations)/len(durations):.4f}s",
                "passed": sum(1 for t in tests if t.status == "passed"),
                "failed": sum(1 for t in tests if t.status == "failed"),
            }

        # Top 10 slowest tests
        slowest = sorted(metrics.test_metrics, key=lambda t: t.duration, reverse=True)[:10]

        return {
            "by_file": file_stats,
            "slowest_tests": [
                {
                    "test": f"{t.test_file}::{t.test_name}",
                    "duration": f"{t.duration:.4f}s",
                    "status": t.status,
                }
                for t in slowest
            ],
            "avg_test_duration": (
                f"{metrics.total_duration / metrics.total_tests:.4f}s"
                if metrics.total_tests > 0
                else "N/A"
            ),
        }

    def _compare_test_durations(
        self, baseline: PipelineMetrics, current: PipelineMetrics
    ) -> list[dict]:
        """Compare individual test durations between baseline and current."""
        baseline_map = {
            f"{tm.test_file}::{tm.test_name}": tm.duration for tm in baseline.test_metrics
        }
        comparisons = []

        for tm in current.test_metrics:
            key = f"{tm.test_file}::{tm.test_name}"
            baseline_dur = baseline_map.get(key)
            if baseline_dur is not None:
                diff = tm.duration - baseline_dur
                pct = (diff / baseline_dur * 100) if baseline_dur > 0 else 0
                comparisons.append(
                    {
                        "test": key,
                        "baseline_duration": f"{baseline_dur:.4f}s",
                        "current_duration": f"{tm.duration:.4f}s",
                        "change": f"{diff:+.4f}s",
                        "change_pct": f"{pct:+.2f}%",
                    }
                )

        return sorted(comparisons, key=lambda x: abs(float(x["change"][:-1])), reverse=True)

    def _print_summary_section(self, summary: dict) -> None:
        """Print the summary section."""
        print(f"\n  ── Pipeline Summary ──")
        for key, value in summary.items():
            print(f"    {key:20s}: {value}")

    def _print_comparison_section(self, comparison: dict) -> None:
        """Print the comparison section."""
        print(f"\n  ── Comparison with Baseline ──")
        for key, value in comparison.items():
            print(f"    {key:25s}: {value}")

    def _print_performance_profile(self, profile: dict) -> None:
        """Print performance profile."""
        print(f"\n  ── Performance Profile ──")
        print(f"    Average test duration: {profile.get('avg_test_duration', 'N/A')}")
        print(f"\n    Slowest Tests:")
        for i, t in enumerate(profile.get("slowest_tests", [])[:5], 1):
            print(f"      {i}. {t['test']} ({t['duration']})")
        print(f"\n    By File:")
        for file, stats in profile.get("by_file", {}).items():
            print(
                f"      {file}: {stats['test_count']} tests, "
                f"{stats['total_duration']}, {stats['passed']}/{stats['test_count']} passed"
            )
