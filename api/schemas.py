"""Pydantic schemas for the CI/CD API."""

from pydantic import BaseModel, Field
from datetime import datetime


class PRSubmission(BaseModel):
    """PR submission request."""

    title: str = Field(..., description="PR title")
    description: str = Field("", description="PR description")
    base_branch: str = Field("main", description="Base branch to compare against")
    head_branch: str = Field("", description="Head branch with changes")
    diff_text: str = Field("", description="Raw diff text (alternative to branch-based diff)")
    run_all_tests: bool = Field(True, description="Whether to run all tests")


class TestRunRequest(BaseModel):
    """Request to run tests."""

    test_files: list[str] = Field(default_factory=list, description="Specific test files to run")
    run_all: bool = Field(True, description="Run all tests")


class PipelineStatus(BaseModel):
    """Pipeline status response."""

    run_id: str
    status: str  # "running", "passed", "failed"
    total_tests: int = 0
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    pass_rate: float = 0.0
    duration: float = 0.0
    timestamp: str = ""


class DiffAnalysisResponse(BaseModel):
    """Response for diff analysis."""

    changed_source_files: list[str]
    changed_test_files: list[str]
    mapped_test_files: list[str]
    unmapped_files: list[str]
    confidence: float
    total_tests_to_run: int
    all_tests_count: int
    mapping_details: dict[str, list[str]] = {}


class RiskScore(BaseModel):
    """LLM/heuristic risk scoring output."""

    score: int = Field(..., ge=0, le=100)
    level: str = Field(..., description="low|medium|high|critical")
    breaking_change_likely: bool = False
    confidence: float = Field(..., ge=0.0, le=1.0)
    signals: list[str] = Field(default_factory=list)
    explanation: str = Field("", description="Human-readable justification")
    model: str | None = None


class DiffAnalysisWithRiskResponse(DiffAnalysisResponse):
    """Diff analysis with risk scoring."""

    risk: RiskScore | None = None


class ReportResponse(BaseModel):
    """Response for report generation."""

    report_type: str
    report_path: str
    summary: dict


class HookCommitRequest(BaseModel):
    """Request from a post-commit hook."""

    repo_name: str = Field("", description="Name of the repository")
    repo_path: str = Field("", description="Absolute path to the repository")
    commit_hash: str = Field("", description="Full commit hash")
    branch: str = Field("", description="Branch name")
    commit_message: str = Field("", description="First line of commit message")
    diff_text: str = Field("", description="Diff introduced by the commit")


class ConnectedRepo(BaseModel):
    """A repository connected via hook."""

    name: str
    path: str
    connected_at: str
    api_url: str = "http://localhost:8000"


class HealthResponse(BaseModel):
    """Health check response."""

    status: str = "healthy"
    version: str = "0.1.0"
    timestamp: str = Field(default_factory=lambda: datetime.now().isoformat())


class FailureExplanationPayload(BaseModel):
    """ai-failure-explanation output for a failed pipeline run."""

    explanation: str
    likely_file: str = ""
    likely_component: str = ""
    confidence: float = Field(..., ge=0.0, le=1.0)
    model: str | None = None


class FailureExplanationResponse(BaseModel):
    """GET /runs/{run_id}/failure-explanation"""

    run_id: str
    failure_explanation: FailureExplanationPayload


class RcaLocationPayload(BaseModel):
    file_path: str
    line_start: int
    line_end: int
    reason: str = ""


class RcaPayload(BaseModel):
    status: str
    summary: str = ""
    likely_root_causes: list[RcaLocationPayload] = Field(default_factory=list)
    suggested_fix: str = ""
    confidence: float = Field(0.0, ge=0.0, le=1.0)
    model: str | None = None
    primary_file: str = ""
    primary_line: int | None = None
    attempts: int = 0
    error: str | None = None
    usage: dict[str, int] | None = None
    estimated_cost_usd: float | None = None


class RcaResponse(BaseModel):
    run_id: str
    rca: RcaPayload
