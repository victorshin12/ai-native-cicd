import axios from "axios";

export const API_BASE = "http://localhost:8000";

export interface PipelineSummary {
  run_id: string;
  timestamp: string;
  total_tests: number;
  passed: number;
  failed: number;
  errors: number;
  skipped: number;
  pass_rate: string | number;
  total_duration: string;
  success: boolean;
  commit_hash: string;
  branch: string;
  commit_message?: string;
  risk_score?: number | null;
  risk_level?: RiskLevel | null;
  risk_breaking_change_likely?: boolean | null;
  risk_model?: string | null;
  risk_confidence?: number | null;
  risk_signals?: string[];
  risk_explanation?: string | null;
  selection_mode?: "full" | "subset" | null;
  selected_test_count?: number | null;
  full_test_count?: number | null;
  full_suite_duration?: string | null;
  runtime_saved_pct?: number | null;
  has_ai_failure_explanation?: boolean;
  failure_likely_file?: string | null;
  has_rca?: boolean;
  rca_status?: "success" | "error" | null;
  rca_confidence?: number | null;
  rca_model?: string | null;
  rca_primary_file?: string | null;
  rca_primary_line?: number | null;
}

export interface HistoryResponse {
  runs: PipelineSummary[];
  total_runs: number;
}

export interface DiffAnalysis {
  changed_source_files: string[];
  changed_test_files: string[];
  mapped_test_files: string[];
  unmapped_files: string[];
  confidence: number;
  total_tests_to_run: number;
  all_tests_count: number;
  mapping_details: Record<string, string[]>;
  risk?: RiskScore | null;
}

export type RiskLevel = "low" | "medium" | "high" | "critical";

export interface RiskScore {
  score: number; // 0-100
  level: RiskLevel;
  breaking_change_likely: boolean;
  confidence: number; // 0.0-1.0
  signals: string[];
  explanation: string;
  model?: string | null;
}

export async function fetchMetricsHistory(): Promise<HistoryResponse> {
  const res = await axios.get<HistoryResponse>(`${API_BASE}/metrics/history`);
  return res.data;
}

export async function analyzeDiff(diffText: string): Promise<DiffAnalysis> {
  const res = await axios.post<DiffAnalysis>(`${API_BASE}/diff/analyze`, {
    title: "UI diff",
    description: "",
    base_branch: "main",
    head_branch: "",
    diff_text: diffText,
    run_all_tests: false,
  });
  return res.data;
}

export interface RunTestsResponse {
  run_id: string;
  status: string;
  total_tests: number;
  passed: number;
  failed: number;
  errors: number;
  skipped: number;
  pass_rate: number;
  duration: number;
  timestamp: string;
}

export async function runAllTests(): Promise<RunTestsResponse> {
  const res = await axios.post<RunTestsResponse>(`${API_BASE}/tests/run`, {
    run_all: true,
    test_files: [],
  });
  return res.data;
}

/* ── Connected repos ───────────────────────────────────── */

export interface ConnectedRepo {
  name: string;
  path: string;
  connected_at: string;
  api_url: string;
}

export interface ConnectedReposResponse {
  repos: ConnectedRepo[];
}

export async function fetchConnectedRepos(): Promise<ConnectedReposResponse> {
  const res = await axios.get<ConnectedReposResponse>(`${API_BASE}/repos`);
  return res.data;
}

/* ── ai-failure-explanation ─────────────────────────────── */

export interface FailureExplanationPayload {
  explanation: string;
  likely_file: string;
  likely_component: string;
  confidence: number;
  model?: string | null;
}

export interface FailureExplanationApiResponse {
  run_id: string;
  failure_explanation: FailureExplanationPayload;
}

export async function fetchFailureExplanation(
  runId: string,
): Promise<FailureExplanationApiResponse> {
  const res = await axios.get<FailureExplanationApiResponse>(
    `${API_BASE}/runs/${runId}/failure-explanation`,
  );
  return res.data;
}

export interface RcaLocationPayload {
  file_path: string;
  line_start: number;
  line_end: number;
  reason: string;
}

export interface RcaPayload {
  status: "success" | "error";
  summary: string;
  likely_root_causes: RcaLocationPayload[];
  suggested_fix: string;
  confidence: number;
  model?: string | null;
  primary_file: string;
  primary_line?: number | null;
  attempts: number;
  error?: string | null;
  usage?: {
    prompt_tokens: number;
    completion_tokens: number;
    total_tokens: number;
  } | null;
  estimated_cost_usd?: number | null;
}

export interface RcaApiResponse {
  run_id: string;
  rca: RcaPayload;
}

export async function fetchRca(runId: string): Promise<RcaApiResponse> {
  const res = await axios.get<RcaApiResponse>(`${API_BASE}/runs/${runId}/rca`);
  return res.data;
}
