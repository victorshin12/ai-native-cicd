"""FastAPI application for the AI-Native CI/CD System."""

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .schemas import (
    PRSubmission,
    TestRunRequest,
    PipelineStatus,
    DiffAnalysisResponse,
    ReportResponse,
    HealthResponse,
    HookCommitRequest,
    ConnectedRepo,
)
import json
from pathlib import Path

from ci_engine.config import CIConfig
from ci_engine.runner import CIRunner
from ci_engine.metrics import MetricsCollector
from ci_engine.report import ReportGenerator
from diff_analyzer.parser import DiffParser
from diff_analyzer.mapper import TestMapper

app = FastAPI(
    title="AI-Native CI/CD System",
    description=(
        "Intelligent CI/CD pipeline with risk-aware PR analysis, "
        "dynamic test selection, and AI failure explanation."
    ),
    version="0.1.0",
)

# Allow browser frontends (e.g., React dev server at localhost:5173)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize components
config = CIConfig()
ci_runner = CIRunner(config)
diff_parser = DiffParser(config.git_repo_path)
test_mapper = TestMapper(
    project_root=config.git_repo_path,
    test_dir=config.test_dir,
    src_dir=config.src_dir,
)
metrics_collector = MetricsCollector(config.report_dir)
report_generator = ReportGenerator(metrics_collector)


@app.get("/health", response_model=HealthResponse)
async def health_check():
    """Health check endpoint."""
    return HealthResponse()


@app.post("/pr/submit")
async def submit_pr(pr: PRSubmission):
    """
    Submit a PR for CI analysis and testing.

    This endpoint:
    1. Parses the diff (from branches or raw text)
    2. Maps changed files to test files
    3. Runs all tests (static CI MVP)
    4. Generates a performance report
    """
    try:
        # Step 1: Parse diff
        if pr.diff_text:
            file_diffs = diff_parser.parse_diff_text(pr.diff_text)
        elif pr.head_branch:
            file_diffs = diff_parser.get_diff_between_branches(pr.base_branch, pr.head_branch)
        else:
            file_diffs = []

        # Step 2: Map files to tests
        mapping = test_mapper.map_changes_to_tests(file_diffs)

        # Step 3: Run tests (MVP runs all tests)
        commit_hash = diff_parser.get_current_commit() if pr.head_branch else "manual"
        branch = pr.head_branch or "manual"

        if pr.run_all_tests:
            pipeline_metrics = ci_runner.run_all_tests(
                commit_hash=commit_hash, branch=branch
            )
        else:
            test_files = mapping.all_test_files or None
            pipeline_metrics = ci_runner.run_all_tests(
                test_files=test_files, commit_hash=commit_hash, branch=branch
            )

        # Step 4: Generate report
        report = report_generator.generate_baseline_report(pipeline_metrics)
        report_path = report_generator.save_report(report)

        return {
            "status": "completed",
            "pr_title": pr.title,
            "pipeline": pipeline_metrics.summary(),
            "diff_analysis": {
                "changed_source_files": mapping.changed_source_files,
                "changed_test_files": mapping.changed_test_files,
                "mapped_test_files": mapping.mapped_test_files,
                "unmapped_files": mapping.unmapped_files,
                "confidence": mapping.confidence,
            },
            "report_path": report_path,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/tests/run", response_model=PipelineStatus)
async def run_tests(request: TestRunRequest):
    """Run tests and return results."""
    try:
        if request.run_all or not request.test_files:
            metrics = ci_runner.run_all_tests()
        else:
            metrics = ci_runner.run_selective_tests(request.test_files)

        return PipelineStatus(
            run_id=metrics.run_id,
            status="passed" if metrics.success else "failed",
            total_tests=metrics.total_tests,
            passed=metrics.passed,
            failed=metrics.failed,
            errors=metrics.errors,
            skipped=metrics.skipped,
            pass_rate=metrics.pass_rate,
            duration=metrics.total_duration,
            timestamp=metrics.timestamp,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/diff/analyze", response_model=DiffAnalysisResponse)
async def analyze_diff(pr: PRSubmission):
    """Analyze a diff and return file-to-test mapping (without running tests)."""
    try:
        if pr.diff_text:
            file_diffs = diff_parser.parse_diff_text(pr.diff_text)
        elif pr.head_branch:
            file_diffs = diff_parser.get_diff_between_branches(pr.base_branch, pr.head_branch)
        else:
            return DiffAnalysisResponse(
                changed_source_files=[],
                changed_test_files=[],
                mapped_test_files=[],
                unmapped_files=[],
                confidence=1.0,
                total_tests_to_run=0,
                all_tests_count=len(test_mapper.get_all_test_files()),
            )

        mapping = test_mapper.map_changes_to_tests(file_diffs)

        return DiffAnalysisResponse(
            changed_source_files=mapping.changed_source_files,
            changed_test_files=mapping.changed_test_files,
            mapped_test_files=mapping.mapped_test_files,
            unmapped_files=mapping.unmapped_files,
            confidence=mapping.confidence,
            total_tests_to_run=len(mapping.all_test_files),
            all_tests_count=len(test_mapper.get_all_test_files()),
            mapping_details=mapping.mapping_details,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/reports/latest")
async def get_latest_report():
    """Get the latest pipeline report."""
    latest = metrics_collector.get_latest()
    if latest is None:
        raise HTTPException(status_code=404, detail="No pipeline runs recorded yet")

    report = report_generator.generate_full_report(latest)
    return report


@app.get("/reports/baseline")
async def get_baseline_report():
    """Get the baseline report."""
    baseline = metrics_collector.get_baseline()
    if baseline is None:
        raise HTTPException(status_code=404, detail="No baseline recorded yet")

    report = report_generator.generate_baseline_report(baseline)
    return report


@app.get("/reports/comparison")
async def get_comparison_report():
    """Get comparison between latest run and baseline."""
    latest = metrics_collector.get_latest()
    if latest is None:
        raise HTTPException(status_code=404, detail="No pipeline runs recorded yet")

    report = report_generator.generate_comparison_report(latest)
    return report


@app.get("/reports/run/{run_id}")
async def get_report_for_run(run_id: str):
    """Get a full report for a specific pipeline run by run_id."""
    metrics = metrics_collector.get_by_run_id(run_id)
    if metrics is None:
        raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
    report = report_generator.generate_full_report(metrics)
    return report


@app.get("/metrics/history")
async def get_metrics_history():
    """Get historical metrics for all pipeline runs."""
    history = metrics_collector.get_history()
    return {"runs": [m.summary() for m in history], "total_runs": len(history)}


# ── Hook endpoint (called by post-commit hooks in connected repos) ──────────


@app.post("/hook/commit")
async def hook_commit(request: HookCommitRequest):
    """
    Receive a commit from a connected repository's post-commit hook.

    This endpoint:
    1. Parses the diff from the commit
    2. Maps changed files to test files
    3. Runs all tests (static CI MVP)
    4. Returns pipeline results (shown in the terminal and dashboard)
    """
    try:
        # Parse the diff
        file_diffs = diff_parser.parse_diff_text(request.diff_text) if request.diff_text else []

        # Map files to tests
        mapping = test_mapper.map_changes_to_tests(file_diffs)

        # Run all tests (MVP: static CI)
        pipeline_metrics = ci_runner.run_all_tests(
            commit_hash=request.commit_hash[:8] if request.commit_hash else "hook",
            branch=request.branch or "unknown",
            commit_message=request.commit_message or "",
            repo_path=request.repo_path or None,
        )

        # Generate report
        report = report_generator.generate_baseline_report(pipeline_metrics)
        report_path = report_generator.save_report(report)

        return {
            "status": "completed",
            "source": "hook",
            "repo_name": request.repo_name,
            "commit_hash": request.commit_hash,
            "commit_message": request.commit_message,
            "branch": request.branch,
            "pipeline": pipeline_metrics.summary(),
            "diff_analysis": {
                "changed_source_files": mapping.changed_source_files,
                "changed_test_files": mapping.changed_test_files,
                "mapped_test_files": mapping.mapped_test_files,
                "unmapped_files": mapping.unmapped_files,
                "confidence": mapping.confidence,
            },
            "report_path": report_path,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── Connected repos management ──────────────────────────────────────────────

CONNECTIONS_FILE = Path(__file__).resolve().parent.parent / "connections.json"


def _load_connections() -> dict:
    if CONNECTIONS_FILE.exists():
        try:
            return json.loads(CONNECTIONS_FILE.read_text())
        except json.JSONDecodeError:
            return {"repos": []}
    return {"repos": []}


@app.get("/repos")
async def list_connected_repos():
    """List all repositories connected via hooks."""
    data = _load_connections()
    return data


@app.delete("/repos/disconnect")
async def disconnect_repo(repo_path: str):
    """Remove a repo from the connections list (does NOT remove the git hook)."""
    data = _load_connections()
    original = len(data["repos"])
    data["repos"] = [r for r in data["repos"] if r["path"] != repo_path]
    if len(data["repos"]) < original:
        CONNECTIONS_FILE.write_text(json.dumps(data, indent=2))
        return {"status": "disconnected", "repo_path": repo_path}
    raise HTTPException(status_code=404, detail=f"Repo not found: {repo_path}")
