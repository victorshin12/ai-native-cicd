"""CI Engine configuration."""

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class CIConfig:
    """Configuration for the CI engine."""

    # Project paths (default to this repository root)
    # For hook-triggered runs, tests are executed in the connected repo instead.
    project_root: str = "."
    test_dir: str = "."
    src_dir: str = "."

    # Test runner settings
    test_framework: str = "pytest"
    test_timeout: int = 300  # 5 minutes
    verbose: bool = True

    # Report settings
    report_dir: str = "ci_reports"
    report_format: str = "json"  # json, html

    # Metrics
    collect_metrics: bool = True
    baseline_file: str = "ci_reports/baseline_metrics.json"

    # Git settings
    git_repo_path: str = "."

    def get_test_path(self) -> Path:
        return Path(self.test_dir)

    def get_src_path(self) -> Path:
        return Path(self.src_dir)

    def get_report_path(self) -> Path:
        path = Path(self.report_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path
