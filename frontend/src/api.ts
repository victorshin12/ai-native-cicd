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
