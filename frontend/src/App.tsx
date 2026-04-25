import { useEffect, useState } from "react";
import { Layout } from "./components/Layout";
import { Panel } from "./components/Panel";
import { StatCard, StatsGrid } from "./components/StatsCards";
import {
  analyzeDiff,
  API_BASE,
  fetchMetricsHistory,
  fetchConnectedRepos,
  fetchRca,
  type ConnectedRepo,
  type DiffAnalysis,
  type HistoryResponse,
  type PipelineSummary,
  type RcaPayload,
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

  const [rcaModalRun, setRcaModalRun] = useState<PipelineSummary | null>(
    null,
  );
  const [rcaModalPayload, setRcaModalPayload] = useState<RcaPayload | null>(null);
  const [rcaModalLoading, setRcaModalLoading] = useState(false);
  const [rcaModalError, setRcaModalError] = useState<string | null>(null);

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

  async function openRca(run: PipelineSummary) {
    setRcaModalRun(run);
    setRcaModalPayload(null);
    setRcaModalError(null);
    setRcaModalLoading(true);
    try {
      const data = await fetchRca(run.run_id);
      setRcaModalPayload(data.rca);
    } catch {
      setRcaModalError(
        "Could not load RCA payload (run may predate this feature).",
      );
    } finally {
      setRcaModalLoading(false);
    }
  }

  function closeRcaModal() {
    setRcaModalRun(null);
    setRcaModalPayload(null);
    setRcaModalError(null);
    setRcaModalLoading(false);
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

  const risk = diffResult?.risk ?? null;
  const riskBadge =
    risk?.level === "critical"
      ? "bg-rose-500/15 text-rose-300 border-rose-500/30"
      : risk?.level === "high"
        ? "bg-orange-500/15 text-orange-300 border-orange-500/30"
        : risk?.level === "medium"
          ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
          : "bg-emerald-500/15 text-emerald-300 border-emerald-500/30";

  return (
    <Layout>
      {rcaModalRun && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="failure-modal-title"
          onClick={closeRcaModal}
        >
          <div
            className="max-h-[85vh] w-full max-w-lg overflow-auto rounded-2xl border border-slate-800 bg-slate-900 shadow-xl shadow-slate-950/80"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="border-b border-slate-800 px-4 py-3 flex items-start justify-between gap-2">
              <div>
                <h2
                  id="failure-modal-title"
                  className="text-sm font-semibold text-slate-100"
                >
                  Root cause analysis
                </h2>
                <p className="text-[11px] text-slate-500 font-mono mt-0.5">
                  Run {rcaModalRun.run_id}
                  {rcaModalRun.commit_hash
                    ? ` · ${rcaModalRun.commit_hash}`
                    : ""}
                </p>
              </div>
              <button
                type="button"
                onClick={closeRcaModal}
                className="rounded-lg px-2 py-1 text-xs text-slate-400 hover:bg-slate-800 hover:text-slate-200"
              >
                Close
              </button>
            </div>
            <div className="p-4 text-xs text-slate-300 space-y-3">
              {rcaModalLoading && (
                <p className="text-slate-400">Loading RCA…</p>
              )}
              {rcaModalError && (
                <p className="text-rose-400">{rcaModalError}</p>
              )}
              {rcaModalPayload && !rcaModalLoading && (
                <>
                  <p className="text-[13px] leading-relaxed text-slate-200">
                    {rcaModalPayload.status === "error"
                      ? rcaModalPayload.error || "RCA failed after retries."
                      : rcaModalPayload.summary}
                  </p>
                  <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 space-y-1.5">
                    <div className="text-[11px]">
                      <span className="text-slate-500">Primary file </span>
                      <span className="font-mono text-sky-300">
                        {rcaModalPayload.primary_file || "—"}
                      </span>
                    </div>
                    <div className="text-[11px]">
                      <span className="text-slate-500">Primary line </span>
                      <span className="font-mono text-slate-200">
                        {rcaModalPayload.primary_line ?? "—"}
                      </span>
                    </div>
                    {rcaModalPayload.status === "success" && (
                      <>
                        <div className="text-[11px] text-slate-500">
                          Suggested fix
                          <div className="mt-1 text-slate-200">
                            {rcaModalPayload.suggested_fix || "—"}
                          </div>
                        </div>
                        {rcaModalPayload.likely_root_causes.length > 0 && (
                          <div className="text-[11px] text-slate-500">
                            Identified lines
                            <div className="mt-1 space-y-1">
                              {rcaModalPayload.likely_root_causes.map((item) => (
                                <div key={`${item.file_path}:${item.line_start}:${item.line_end}`} className="rounded border border-slate-800 px-2 py-1">
                                  <div className="font-mono text-sky-300">
                                    {item.file_path}:{item.line_start}
                                    {item.line_end !== item.line_start ? `-${item.line_end}` : ""}
                                  </div>
                                  {item.reason && <div className="text-slate-300">{item.reason}</div>}
                                </div>
                              ))}
                            </div>
                          </div>
                        )}
                      </>
                    )}
                    <div className="text-[11px] text-slate-500">
                      Confidence{" "}
                      {(rcaModalPayload.confidence * 100).toFixed(0)}%
                      {rcaModalPayload.model
                        ? ` · model: ${rcaModalPayload.model}`
                        : ""}
                      {rcaModalPayload.status === "error" ? " · retry-exhausted" : ""}
                    </div>
                    {rcaModalPayload.usage && (
                      <div className="text-[11px] text-slate-500">
                        Tokens {rcaModalPayload.usage.total_tokens}
                        {typeof rcaModalPayload.estimated_cost_usd === "number"
                          ? ` · est $${rcaModalPayload.estimated_cost_usd.toFixed(6)}`
                          : ""}
                      </div>
                    )}
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      )}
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
              {risk && (
                <>
                  • Risk:{" "}
                  <span className="font-mono text-slate-100">
                    {risk.score}/100
                  </span>{" "}
                  <span
                    className={`ml-1 inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold ${riskBadge}`}
                  >
                    {risk.level.toUpperCase()}
                  </span>
                </>
              )}{" "}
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
            {risk && (
              <div className="md:col-span-2 rounded-xl border border-slate-800/80 bg-slate-950/40 p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <div className="text-[11px] font-semibold text-slate-100">
                    Risk scoring engine
                  </div>
                  <span className="text-[11px] text-slate-400">
                    Score{" "}
                    <span className="font-mono text-slate-100">
                      {risk.score}/100
                    </span>
                  </span>
                  <span
                    className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold ${riskBadge}`}
                  >
                    {risk.level.toUpperCase()}
                  </span>
                  {risk.model && (
                    <span className="text-[10px] text-slate-500 font-mono">
                      model={risk.model}
                    </span>
                  )}
                  {risk.breaking_change_likely && (
                    <span className="text-[10px] font-semibold text-rose-300">
                      breaking-change likely
                    </span>
                  )}
                  <span className="text-[10px] text-slate-500">
                    confidence {(risk.confidence * 100).toFixed(0)}%
                  </span>
                </div>
                {risk.explanation && (
                  <p className="mt-2 text-[11px] text-slate-300">
                    {risk.explanation}
                  </p>
                )}
                {risk.signals?.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {risk.signals.slice(0, 8).map((s) => (
                      <span
                        key={s}
                        className="rounded-full border border-slate-800/80 bg-slate-900/60 px-2 py-0.5 text-[10px] text-slate-300"
                      >
                        {s}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}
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
                  <th className="px-3 py-2 text-left font-medium">Risk</th>
                  <th className="px-3 py-2 text-left font-medium">Status</th>
                  <th className="px-3 py-2 text-left font-medium">
                    Tests (pass rate)
                  </th>
                  <th className="px-3 py-2 text-left font-medium">Duration</th>
                  <th className="px-3 py-2 text-left font-medium">Runtime Saved</th>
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
                      <td className="px-3 py-2 text-[11px]">
                        {typeof run.risk_score === "number" && run.risk_level ? (
                          <div className="flex flex-col gap-1">
                            <div className="flex items-center gap-2">
                              <span className="font-mono text-slate-100">
                                {run.risk_score}/100
                              </span>
                              <span
                                className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                                  run.risk_level === "critical"
                                    ? "bg-rose-500/15 text-rose-300 border-rose-500/30"
                                    : run.risk_level === "high"
                                      ? "bg-orange-500/15 text-orange-300 border-orange-500/30"
                                      : run.risk_level === "medium"
                                        ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
                                        : "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
                                }`}
                              >
                                {run.risk_level.toUpperCase()}
                              </span>
                              {run.risk_breaking_change_likely ? (
                                <span className="text-[10px] font-semibold text-rose-300">
                                  breaking
                                </span>
                              ) : null}
                            </div>

                            {run.risk_signals && run.risk_signals.length > 0 ? (
                              <div
                                className="text-[10px] text-slate-400 truncate"
                                title={`Signals:\n${run.risk_signals.join("\n")}${
                                  run.risk_model ? `\nModel: ${run.risk_model}` : ""
                                }${run.risk_explanation ? `\n\n${run.risk_explanation}` : ""}`}
                              >
                                {(() => {
                                  const preview = run.risk_signals!.slice(0, 2);
                                  const remaining =
                                    run.risk_signals!.length - preview.length;
                                  const suffix =
                                    remaining > 0 ? ` +${remaining} more` : "";
                                  const modelSuffix = run.risk_model
                                    ? ` (${run.risk_model})`
                                    : "";
                                  return `${preview.join(" • ")}${suffix}${modelSuffix}`;
                                })()}
                              </div>
                            ) : null}
                          </div>
                        ) : (
                          <span className="text-slate-500">—</span>
                        )}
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
                      <td className="px-3 py-2">
                        {typeof run.runtime_saved_pct === "number" ? (
                          <div className="flex flex-col">
                            <span
                              className={`font-mono ${
                                run.runtime_saved_pct >= 0
                                  ? "text-emerald-300"
                                  : "text-rose-300"
                              }`}
                            >
                              {run.runtime_saved_pct.toFixed(1)}%
                            </span>
                            <span className="text-[10px] text-slate-400">
                              {run.selected_test_count ?? "—"}/
                              {run.full_test_count ?? "—"} tests
                            </span>
                          </div>
                        ) : (
                          <span className="text-slate-500">—</span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-slate-400 whitespace-nowrap">
                        {run.timestamp}
                      </td>
                      <td className="px-3 py-2 text-slate-300 whitespace-nowrap">
                        <div className="flex flex-col gap-1 items-start">
                          <a
                            href={`${API_BASE}/reports/run/${run.run_id}`}
                            target="_blank"
                            rel="noreferrer"
                            className="text-[11px] text-sky-300 hover:text-sky-200 underline decoration-dotted"
                          >
                            JSON
                          </a>
                          {!run.success &&
                            (run.has_rca === true || run.rca_status === "error") && (
                              <button
                                type="button"
                                onClick={() => void openRca(run)}
                                className="text-[11px] font-medium text-violet-300 hover:text-violet-200 underline decoration-dotted"
                              >
                                RCA
                              </button>
                            )}
                        </div>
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

