import { useEffect, useState } from "react";
import { Layout } from "./components/Layout";
import { Panel } from "./components/Panel";
import { StatCard, StatsGrid } from "./components/StatsCards";
import {
  analyzeDiff,
  API_BASE,
  fetchMetricsHistory,
  fetchConnectedRepos,
  type ConnectedRepo,
  type DiffAnalysis,
  type HistoryResponse,
} from "./api";

function App() {
  const [history, setHistory] = useState<HistoryResponse | null>(null);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);

  const [diffText, setDiffText] = useState("");
  const [diffResult, setDiffResult] = useState<DiffAnalysis | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [diffError, setDiffError] = useState<string | null>(null);

  const [repos, setRepos] = useState<ConnectedRepo[]>([]);

  useEffect(() => {
    void loadHistory();
    void loadRepos();
  }, []);

  async function loadRepos() {
    try {
      const data = await fetchConnectedRepos();
      setRepos(data.repos);
    } catch {
      // API may not be up yet; ignore
    }
  }

  async function loadHistory() {
    try {
      setHistoryLoading(true);
      setHistoryError(null);
      const data = await fetchMetricsHistory();
      setHistory(data);
    } catch (err) {
      setHistoryError("Failed to load metrics history.");
    } finally {
      setHistoryLoading(false);
    }
  }

  async function handleAnalyzeDiff() {
    if (!diffText.trim()) {
      setDiffError("Paste a git diff to analyze.");
      return;
    }
    try {
      setDiffLoading(true);
      setDiffError(null);
      const result = await analyzeDiff(diffText);
      setDiffResult(result);
    } catch (err) {
      setDiffError("Failed to analyze diff.");
    } finally {
      setDiffLoading(false);
    }
  }

  const sortedRuns =
    history?.runs
      .slice()
      .sort(
        (a, b) =>
          new Date(b.timestamp).getTime() - new Date(a.timestamp).getTime(),
      ) ?? [];

  const latestRun = sortedRuns[0];

  return (
    <Layout>
      <StatsGrid>
        <StatCard
          label="Total Runs"
          value={history?.total_runs ?? "—"}
          description="Number of CI pipeline executions"
        />
        <StatCard
          label="Latest Pass Rate"
          value={
            latestRun
              ? typeof latestRun.pass_rate === "string"
                ? latestRun.pass_rate
                : `${latestRun.pass_rate}%`
              : "—"
          }
          description={latestRun ? `Run ${latestRun.run_id}` : "No runs yet"}
        />
        <StatCard
          label="Latest Duration"
          value={latestRun ? latestRun.total_duration : "—"}
          description="End-to-end test time"
        />
        <StatCard
          label="Latest Tests"
          value={latestRun ? latestRun.total_tests : "—"}
          description="Total tests in most recent run"
        />
      </StatsGrid>

      <Panel
        title="Diff → Test Mapping (Prototype)"
        description="Paste a git diff to see which tests the analyzer would select."
      >
        <textarea
          className="w-full h-32 text-xs font-mono rounded-lg border border-slate-800 bg-slate-950/60 px-2 py-2 text-slate-100 placeholder:text-slate-500 focus:outline-none focus:ring-1 focus:ring-sky-500"
          placeholder="Paste output of: git diff HEAD~1..HEAD"
          value={diffText}
          onChange={(e) => setDiffText(e.target.value)}
        />
        <div className="mt-2 flex items-center justify-between gap-2">
          <button
            type="button"
            onClick={handleAnalyzeDiff}
            disabled={diffLoading}
            className="inline-flex items-center gap-2 rounded-lg bg-sky-500 px-3 py-1.5 text-xs font-semibold text-slate-950 shadow-md shadow-sky-500/40 hover:bg-sky-400 disabled:opacity-60 disabled:cursor-not-allowed"
          >
            {diffLoading ? "Analyzing…" : "Analyze diff"}
          </button>
          {diffResult && (
            <div className="text-[11px] text-slate-300">
              Confidence:{" "}
              <span className="font-semibold text-emerald-300">
                {(diffResult.confidence * 100).toFixed(0)}%
              </span>{" "}
              • Tests to run:{" "}
              <span className="font-mono">
                {diffResult.total_tests_to_run} / {diffResult.all_tests_count}
              </span>
            </div>
          )}
        </div>
        {diffError && (
          <p className="mt-2 text-xs text-rose-400">{diffError}</p>
        )}
        {diffResult && (
          <div className="mt-3 grid gap-3 text-xs md:grid-cols-2">
            <div>
              <div className="font-semibold mb-1 text-slate-100">
                Changed source files
              </div>
              <ul className="space-y-1 max-h-28 overflow-auto pr-1">
                {diffResult.changed_source_files.map((f) => (
                  <li key={f} className="font-mono text-[11px] text-slate-300">
                    {f}
                  </li>
                ))}
                {diffResult.changed_source_files.length === 0 && (
                  <li className="text-slate-500 italic">
                    No source files detected in diff.
                  </li>
                )}
              </ul>
            </div>
            <div>
              <div className="font-semibold mb-1 text-slate-100">
                Tests to run
              </div>
              <ul className="space-y-1 max-h-28 overflow-auto pr-1">
                {diffResult.mapped_test_files.map((t) => (
                  <li key={t} className="font-mono text-[11px] text-emerald-300">
                    {t}
                  </li>
                ))}
                {diffResult.mapped_test_files.length === 0 && (
                  <li className="text-slate-500 italic">
                    No mapped tests (this would fall back to full suite).
                  </li>
                )}
              </ul>
            </div>
          </div>
        )}
      </Panel>

      {/* ── Connected Repositories ────────────────────────── */}
      <Panel
        title="Connected Repositories"
        description="Repos linked via post-commit hook. Commits in these repos automatically trigger the CI pipeline."
      >
        {repos.length === 0 ? (
          <div className="text-xs text-slate-400 space-y-2">
            <p>No repositories connected yet.</p>
            <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-1">
              <p className="text-slate-200 font-semibold text-[11px]">Connect a repo:</p>
              <code className="block text-[11px] text-sky-300 font-mono">
                python connect_repo.py /path/to/your/repo
              </code>
              <p className="text-[11px] text-slate-500 pt-1">
                Or copy <span className="font-mono text-slate-400">hooks/post-commit</span> into
                your repo's <span className="font-mono text-slate-400">.git/hooks/</span> directory.
              </p>
            </div>
          </div>
        ) : (
          <div className="space-y-2">
            {repos.map((repo) => (
              <div
                key={repo.path}
                className="flex items-center gap-3 rounded-lg border border-slate-800/80 bg-slate-950/40 px-3 py-2"
              >
                <span className="h-2 w-2 rounded-full bg-emerald-400 shrink-0" />
                <div className="min-w-0 flex-1">
                  <div className="text-xs font-semibold text-slate-100 truncate">
                    {repo.name}
                  </div>
                  <div className="text-[11px] text-slate-400 font-mono truncate">
                    {repo.path}
                  </div>
                </div>
                <div className="text-[11px] text-slate-500 whitespace-nowrap shrink-0">
                  {new Date(repo.connected_at).toLocaleDateString()}
                </div>
              </div>
            ))}
            <p className="text-[11px] text-slate-500 pt-1">
              Commits in these repos will appear as pipeline runs below.
            </p>
          </div>
        )}
      </Panel>

      <Panel
        title="Recent Pipeline Runs"
        description="History from the metrics collector, mirrored from the CLI runs."
      >
        {historyLoading && (
          <p className="text-xs text-slate-400">Loading history…</p>
        )}
        {historyError && (
          <p className="text-xs text-rose-400">{historyError}</p>
        )}
        {!historyLoading && history && history.total_runs === 0 && (
          <p className="text-xs text-slate-400">
            No runs recorded yet. Use the button above or the CLI to create a
            baseline.
          </p>
        )}
        {history && history.total_runs > 0 && (
          <div className="overflow-auto rounded-lg border border-slate-800/80 bg-slate-950/40">
            <table className="min-w-full text-xs">
              <thead className="bg-slate-900/80 text-slate-300">
                <tr>
                  <th className="px-3 py-2 text-left font-medium">Run</th>
                  <th className="px-3 py-2 text-left font-medium">Branch</th>
                  <th className="px-3 py-2 text-left font-medium">Status</th>
                  <th className="px-3 py-2 text-left font-medium">
                    Tests (pass rate)
                  </th>
                  <th className="px-3 py-2 text-left font-medium">Duration</th>
                  <th className="px-3 py-2 text-left font-medium">Timestamp</th>
                  <th className="px-3 py-2 text-left font-medium">Report</th>
                </tr>
              </thead>
              <tbody>
                {sortedRuns.map((run) => (
                    <tr
                      key={run.run_id}
                      className="border-t border-slate-800/70 hover:bg-slate-900/60"
                    >
                      <td className="px-3 py-2 font-mono text-[11px] text-slate-100">
                        <div>{run.run_id}</div>
                        {run.commit_hash && (
                          <div className="text-[10px] text-slate-500">
                            {run.commit_hash}
                          </div>
                        )}
                        {run.commit_message && (
                          <div className="text-[10px] text-slate-400 truncate">
                            {run.commit_message}
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-2 text-[11px] text-slate-300">
                        {run.branch || "—"}
                      </td>
                      <td className="px-3 py-2">
                        {run.success ? (
                          <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-300">
                            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
                            Passed
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 rounded-full bg-rose-500/10 px-2 py-0.5 text-[11px] font-medium text-rose-300">
                            <span className="h-1.5 w-1.5 rounded-full bg-rose-400" />
                            Failed
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-slate-200">
                        {run.passed}/{run.total_tests}{" "}
                        <span className="text-slate-400">
                          (
                          {typeof run.pass_rate === "string"
                            ? run.pass_rate
                            : `${run.pass_rate.toFixed(1)}%`}
                          )
                        </span>
                      </td>
                      <td className="px-3 py-2 text-slate-200">
                        {run.total_duration}
                      </td>
                      <td className="px-3 py-2 text-slate-400 whitespace-nowrap">
                        {run.timestamp}
                      </td>
                      <td className="px-3 py-2 text-slate-300 whitespace-nowrap">
                        <a
                          href={`${API_BASE}/reports/run/${run.run_id}`}
                          target="_blank"
                          rel="noreferrer"
                          className="text-[11px] text-sky-300 hover:text-sky-200 underline decoration-dotted"
                        >
                          JSON
                        </a>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
    </Layout>
  );
}

export default App;

