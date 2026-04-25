"""FastAPI application for the AI-Native CI/CD System."""

from ci_engine.load_env import load_repo_dotenv

load_repo_dotenv()

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .schemas import (
    PRSubmission,
    TestRunRequest,
    PipelineStatus,
    DiffAnalysisResponse,
    DiffAnalysisWithRiskResponse,
    ReportResponse,
    HealthResponse,
    HookCommitRequest,
    ConnectedRepo,
    FailureExplanationResponse,
    FailureExplanationPayload,
    RcaResponse,
    RcaPayload,
)
import json
from pathlib import Path

from ci_engine.config import CIConfig
from ci_engine.runner import CIRunner
from ci_engine.metrics import MetricsCollector
from ci_engine.report import ReportGenerator
from ci_engine.risk_scoring import score_risk
from ci_engine.failure_explanation import resolve_failure_explanation_for_run
from ci_engine.rca import build_rca_evidence_bundle
from ci_engine.rca_engine import generate_rca_llm
from diff_analyzer.parser import DiffParser
from diff_analyzer.mapper import TestMapper
from diff_analyzer.llm_test_selector import select_tests_llm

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


def _detect_test_dir(repo_path: str, fallback: str) -> str:
    """
    Best-effort detection for where pytest tests live in a connected repo.

    The mapper expects `test_dir` to be relative to `project_root`.
    """
    repo = Path(repo_path)
    if (repo / "tests").is_dir():
        return "tests"
    if (repo / "example_project" / "tests").is_dir():
        return "example_project/tests"
    return fallback


def _selection_bounds_for_risk(risk_score: int, candidate_count: int) -> tuple[bool, int, int]:
    """
    Return (force_full, min_tests, max_tests) from risk score.

    This inverts the previous unsafe behavior by explicitly widening coverage
    as risk increases.
    """
    if candidate_count <= 0:
        return True, 0, 0
    # Enterprise-safe default: high risk should not run a tiny subset.
    if risk_score >= 75:
        return True, candidate_count, candidate_count
    if risk_score >= 60:
        min_tests = max(1, int(candidate_count * 0.7))
        max_tests = candidate_count
        return False, min_tests, max_tests
    if risk_score >= 35:
        min_tests = max(1, int(candidate_count * 0.5))
        max_tests = max(min_tests, int(candidate_count * 0.8))
        return False, min_tests, max_tests
    min_tests = 1
    max_tests = max(1, min(candidate_count, int(candidate_count * 0.4)))
    return False, min_tests, max_tests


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


@app.post("/diff/analyze", response_model=DiffAnalysisWithRiskResponse)
async def analyze_diff(pr: PRSubmission):
    """Analyze a diff and return file-to-test mapping + risk scoring."""
    try:
        if pr.diff_text:
            file_diffs = diff_parser.parse_diff_text(pr.diff_text)
        elif pr.head_branch:
            file_diffs = diff_parser.get_diff_between_branches(pr.base_branch, pr.head_branch)
        else:
            return DiffAnalysisWithRiskResponse(
                changed_source_files=[],
                changed_test_files=[],
                mapped_test_files=[],
                unmapped_files=[],
                confidence=1.0,
                total_tests_to_run=0,
                all_tests_count=len(test_mapper.get_all_test_files()),
                risk={
                    "score": 0,
                    "level": "low",
                    "breaking_change_likely": False,
                    "confidence": 0.9,
                    "signals": [],
                    "explanation": "Risk score **0/100** (low). No changes detected.",
                    "model": "heuristic",
                },
            )

        mapping = test_mapper.map_changes_to_tests(file_diffs)
        risk = score_risk(file_diffs)

        return DiffAnalysisWithRiskResponse(
            changed_source_files=mapping.changed_source_files,
            changed_test_files=mapping.changed_test_files,
            mapped_test_files=mapping.mapped_test_files,
            unmapped_files=mapping.unmapped_files,
            confidence=mapping.confidence,
            total_tests_to_run=len(mapping.all_test_files),
            all_tests_count=len(test_mapper.get_all_test_files()),
            mapping_details=mapping.mapping_details,
            risk={
                "score": risk.score,
                "level": risk.level,
                "breaking_change_likely": risk.breaking_change_likely,
                "confidence": risk.confidence,
                "signals": risk.signals,
                "explanation": risk.explanation,
                "model": risk.model,
            },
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


@app.get("/reports/final")
async def get_final_report(last_runs: int = 0):
    """Aggregate final metrics for project wrap-up."""
    history = metrics_collector.get_history()
    runs = history[-last_runs:] if last_runs and last_runs > 0 else history
    return report_generator.generate_final_report(runs)


@app.get("/runs/{run_id}/failure-explanation", response_model=FailureExplanationResponse)
async def get_failure_explanation(run_id: str):
    """
    Return ai-failure-explanation for a failed run.

    Uses the stored JSON when it already came from an LLM. If OPENAI_API_KEY or
    OPENAI_BASE_URL is set and the stored explanation is missing or heuristic-only,
    calls the LLM, persists the result, and returns it.
    """
    metrics = metrics_collector.get_by_run_id(run_id)
    if metrics is None:
        raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
    if metrics.success:
        raise HTTPException(
            status_code=404,
            detail="No failure explanation: this run did not fail any tests.",
        )
    blob = resolve_failure_explanation_for_run(metrics, metrics_collector)
    if not isinstance(blob, dict) or not blob:
        raise HTTPException(
            status_code=404,
            detail="No failure explanation could be produced for this run.",
        )
    try:
        payload = FailureExplanationPayload(**blob)
    except Exception:
        raise HTTPException(status_code=500, detail="Invalid failure_explanation payload on disk.")
    return FailureExplanationResponse(run_id=run_id, failure_explanation=payload)


@app.get("/runs/{run_id}/rca", response_model=RcaResponse)
async def get_rca(run_id: str):
    """Return structured root-cause analysis for a failed run."""
    metrics = metrics_collector.get_by_run_id(run_id)
    if metrics is None:
        raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
    if metrics.success:
        raise HTTPException(
            status_code=404,
            detail="No RCA available: this run did not fail any tests.",
        )
    blob = metrics.rca_result
    if not isinstance(blob, dict) or not blob:
        raise HTTPException(
            status_code=404,
            detail="No RCA generated for this run.",
        )
    try:
        payload = RcaPayload(**blob)
    except Exception:
        raise HTTPException(status_code=500, detail="Invalid RCA payload on disk.")
    return RcaResponse(run_id=run_id, rca=payload)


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
        hook_test_dir = _detect_test_dir(request.repo_path, config.test_dir)
        hook_test_mapper = TestMapper(
            project_root=request.repo_path,
            test_dir=hook_test_dir,
            src_dir=config.src_dir,
        )

        # Parse the diff
        file_diffs = diff_parser.parse_diff_text(request.diff_text) if request.diff_text else []

        # Map files to tests
        mapping = hook_test_mapper.map_changes_to_tests(file_diffs)

        # Risk scoring (persisted with the run + shown in dashboard history)
        risk = score_risk(file_diffs)
        risk_payload = {
            "score": risk.score,
            "level": risk.level,
            "breaking_change_likely": risk.breaking_change_likely,
            "confidence": risk.confidence,
            "signals": risk.signals,
            "explanation": risk.explanation,
            "model": risk.model,
        }

        # Guardrail: ensure the candidate/selected test paths exist in the connected repo.
        repo_root = Path(request.repo_path)
        candidate_tests = [
            t for t in mapping.all_test_files if (repo_root / t).is_file()
        ]

        force_full_from_risk, min_tests, max_tests = _selection_bounds_for_risk(
            risk.score, len(candidate_tests)
        )
        risk_payload["selection_policy"] = {
            "force_full_from_risk": force_full_from_risk,
            "min_tests": min_tests,
            "max_tests": max_tests,
            "candidate_tests": len(candidate_tests),
        }
        # Fallback rule: run the full suite for high/uncertain risk or no candidates.
        should_fallback_full = (
            force_full_from_risk
            or risk.level == "critical"
            or mapping.confidence < 0.25
            or len(candidate_tests) == 0
        )

        selected_tests = candidate_tests
        llm_confidence = 1.0

        if not should_fallback_full:
            selection = select_tests_llm(
                file_diffs,
                candidate_tests,
                risk_level=risk.level,
                risk_score=risk.score,
                max_tests=max_tests,
                min_tests=min_tests,
            )
            selected_tests = [
                t for t in selection.selected_tests if (repo_root / t).is_file()
            ]
            llm_confidence = selection.confidence

            if llm_confidence < 0.25 or len(selected_tests) < min_tests:
                should_fallback_full = True

        # Always run a full suite first to enable true side-by-side comparison.
        full_reference = ci_runner.run_all_tests(
            test_files=None,
            commit_hash=request.commit_hash[:8] if request.commit_hash else "hook",
            branch=request.branch or "unknown",
            commit_message=request.commit_message or "",
            risk=risk_payload,
            repo_path=request.repo_path or None,
            selection_mode="full",
            record=False,
            print_summary=False,
        )

        # Subset (or full fallback) run with runtime delta computed against the just-measured full run.
        full_suite_duration_reference = full_reference.total_duration
        full_test_count_reference = full_reference.total_tests

        if should_fallback_full:
            pipeline_metrics = ci_runner.run_all_tests(
                test_files=None,
                commit_hash=request.commit_hash[:8] if request.commit_hash else "hook",
                branch=request.branch or "unknown",
                commit_message=request.commit_message or "",
                risk=risk_payload,
                repo_path=request.repo_path or None,
                selection_mode="full",
                full_suite_duration_reference=full_suite_duration_reference,
                full_test_count_reference=full_test_count_reference,
            )
        else:
            pipeline_metrics = ci_runner.run_selective_tests(
                selected_tests,
                commit_hash=request.commit_hash[:8] if request.commit_hash else "hook",
                branch=request.branch or "unknown",
                commit_message=request.commit_message or "",
                repo_path=request.repo_path or None,
                risk=risk_payload,
                full_suite_duration_reference=full_suite_duration_reference,
                full_test_count_reference=full_test_count_reference,
            )

        defect_escape = (
            pipeline_metrics.selection_mode == "subset"
            and pipeline_metrics.success
            and (full_reference.failed > 0 or full_reference.errors > 0)
        )
        if isinstance(pipeline_metrics.risk, dict):
            pipeline_metrics.risk["defect_escape"] = defect_escape
            pipeline_metrics.risk["full_reference_failed"] = (
                full_reference.failed + full_reference.errors
            )
            pipeline_metrics.risk["full_reference_total_tests"] = full_reference.total_tests
            metrics_collector.record_pipeline_run(pipeline_metrics)

        if not pipeline_metrics.success:
            evidence = build_rca_evidence_bundle(
                pipeline_metrics,
                file_diffs=file_diffs,
                prior_explanation=pipeline_metrics.failure_explanation,
            )
            rca_result = generate_rca_llm(evidence)
            pipeline_metrics.rca_result = rca_result.as_dict()
            metrics_collector.record_pipeline_run(pipeline_metrics)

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
            "risk": risk_payload,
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
