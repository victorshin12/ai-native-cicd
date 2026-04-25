## AI-Native CI/CD – Instructions to Test (Also Compatible for AI Agents)

---

## 1. Project Purpose (Mental Model)

This repo implements a **local CI system** that:

- Connects to any local git repository via a helper script.
- Installs a **post-commit hook** that sends commit + diff data to a FastAPI backend.
- Runs tests via a custom CI engine (`ci_engine/`).
- Stores per-run metrics + JSON reports in `ci_reports/`.
- Exposes a **React dashboard** that shows:
  - Connected repos
  - Recent pipeline runs (one row per commit)
  - Commit hash + message
  - Per-run JSON report links
  - A prototype **Diff → Test Mapping** visualizer.
  - **AI failure explanation** for failed runs (dashboard modal; LLM when `OPENAI_*` is configured).

You should **not** recreate generic CI/CD scaffolding; instead, work with and extend this specific design.

---

## 2. Repository Layout (What Matters)

Top-level directories and files:

- `api/` – FastAPI app
  - `main.py` – defines endpoints:
    - `/hook/commit` (post-commit hook entry)
    - `/metrics/history` (run history for dashboard)
    - `/reports/run/{run_id}` (per-run report)
    - `/runs/{run_id}/failure-explanation` (AI failure explanation for failed runs)
    - `/runs/{run_id}/rca` (Root Cause Analysis payload for a run)
    - `/repos` (connected repos)
    - `/health`, `/reports/*` (misc health/reports)
  - Calls `load_repo_dotenv()` at import so repo-root `.env` is loaded (see §3.3).
  - `schemas.py` – Pydantic models (`HookCommitRequest`, `DiffAnalysisResponse`, `FailureExplanationPayload`, `RcaPayload`, etc.).

- `ci_engine/` – core CI system
  - `config.py` – `CIConfig` (paths, report_dir, etc.). Defaults to `"."` (no `example_project`).
  - `runner.py` – `CIRunner`:
    - Builds and executes pytest command (with JSON).
    - Produces `PipelineMetrics` (run_id, tests, commit metadata).
  - `metrics.py` – `TestMetric`, `PipelineMetrics`, `MetricsCollector`:
    - Saves runs as `ci_reports/run_*.json`.
    - Always reloads from disk in `get_history/get_latest/get_baseline`.
    - `get_by_run_id(run_id)` for per-run reports.
  - `report.py` – `ReportGenerator`:
    - Baseline, comparison, and full reports given `PipelineMetrics`.
  - `failure_explanation.py` – `explain_test_failures`, `explain_failures_llm`, `explain_failures_heuristic`, `resolve_failure_explanation_for_run` (LLM via OpenAI-compatible HTTP + heuristic fallback).
  - `rca.py` – builds structured RCA evidence from failed tests + diff context (`build_rca_evidence_bundle`).
  - `rca_engine.py` – LLM RCA generation with schema validation, normalization, retries/backoff (`generate_rca_llm`).
  - `load_env.py` – `load_repo_dotenv()` loads `.env` from the repository root (`python-dotenv`).

- `diff_analyzer/`
  - `parser.py` – `DiffParser` (parses unified diffs into `FileDiff`/`HunkChange`).
  - `mapper.py` – `TestMapper` (maps changed files → tests via naming + AST imports).

- `frontend/` – React + Vite + Tailwind dashboard
  - `src/App.tsx` – main UI:
    - Fetches `/metrics/history` and `/repos`.
    - Shows top stats, connected repos, recent runs.
    - Provides a **Diff → Test Mapping (Prototype)** panel (calls `/diff/analyze`).
    - Adds **per-run JSON links** to `/reports/run/{run_id}`.
    - **AI failure explanation** modal (`fetchFailureExplanation` → `GET /runs/{run_id}/failure-explanation`) for failed runs when the history row exposes it.
  - `src/api.ts` – client for the FastAPI API (exported `API_BASE`).
  - `src/components/Layout.tsx` – header-only layout (no sidebar).
  - `src/components/Panel.tsx`, `src/components/StatsCards.tsx`.
  - Config files: `package.json`, `vite.config.ts`, `tsconfig*.json`, `tailwind.config.cjs`.

- `hooks/`
  - `post-commit` – template for git’s `post-commit` hook (shell script).

- Root helper scripts:
  - `connect_repo.py` – installs `post-commit` hook into a target repo and records it in `connections.json`.
  - `disconnect_repo.py` – removes the hook and connection record.
  - `cli.py` – CLI for:
    - `python cli.py run` (run CI engine via CLI)
    - `python cli.py report` (view reports)
    - `python cli.py serve` (start API server).

- Docs and metadata:
  - `PROJECT_OVERVIEW.md` – detailed architectural overview (read this for deeper context).
  - `diagrams/architecture.html` – Mermaid diagrams of the architecture.
  - `requirements.txt` – Python dependencies (FastAPI, pytest, etc.).
  - `pyproject.toml` – Python project config.

**Removed/irrelevant:**

- `example_project/` – deleted; CI is no longer coupled to that sample app.
- Build artifacts (`ci_reports/`, `frontend/dist/`) and caches (`__pycache__/`) are disposable.

---

## 3. How to Set Up the Environment

### 3.1 Python backend

Assume the working dir is the repo root (replace the path with your local clone path):

```bash
cd /path/to/ai_native_cicd
```

Install backend dependencies (Python 3.10+ recommended):

```bash
pip install -r requirements.txt
```

If you need an isolated environment, create and activate a venv **before** installing.

### 3.2 Frontend

From the `frontend/` directory (inside this repo):

```bash
cd /path/to/ai_native_cicd/frontend
npm install
```

This populates `frontend/node_modules/` (should not be committed).

### 3.3 Optional: `.env` and LLM configuration

Create a **`.env`** file in the **repository root** of `ai_native_cicd` (same directory as `cli.py`). It is listed in `.gitignore`; do not commit secrets.

Python does not read `.env` automatically. The project loads it via **`ci_engine/load_env.load_repo_dotenv()`**:

- **`api/main.py`** – called at module import (before FastAPI routes), so `python cli.py serve` and uvicorn reload workers see the variables.
- **`cli.py`** – called after `argparse`, so `python cli.py run` and other CLI commands see them.

**AI failure explanation** and other LLM features use **`os.getenv`**. Typical variables:

| Variable | Role |
|----------|------|
| `OPENAI_API_KEY` | Bearer token for `https://api.openai.com/v1` (or your gateway). |
| `OPENAI_BASE_URL` | Optional; override API base (e.g. OpenAI-compatible proxy or local server). If set alone, some setups work without a key. |
| `OPENAI_MODEL` | Optional; default `gpt-4o-mini`. |

If neither `OPENAI_API_KEY` nor `OPENAI_BASE_URL` is set after load, failure explanation uses the **heuristic** path only (`model: "heuristic"` in the stored JSON).

The same `OPENAI_*` variables are also used by **Root Cause Analysis (RCA)** for failed hook-triggered runs (see §7.5). If LLM settings are unavailable, RCA returns a structured error payload instead of crashing the pipeline.

Dependency: **`python-dotenv`** (in `requirements.txt`).

---

## 4. How to Run the System

### 4.1 Start the API server

From the repo root:

```bash
cd /path/to/ai_native_cicd
python cli.py serve
```

Behavior:

- Starts FastAPI via uvicorn at `http://0.0.0.0:8000`.
- Loads repo-root `.env` on import (see §3.3).
- Logs requests like `POST /hook/commit`, `GET /metrics/history`, etc.
- Required for:
  - Git hooks to trigger CI.
  - Frontend dashboard to fetch data.

Health check:

```bash
curl -s http://localhost:8000/health
```

You should see JSON: `{"status":"healthy", ...}`.

### 4.2 Start the React dashboard

From `frontend/`:

```bash
cd /path/to/ai_native_cicd/frontend
npm run dev
```

Then open in a browser:

- `http://localhost:5173`

The dashboard will:

- Call `GET /metrics/history` to show overall stats and recent runs.
- Call `GET /repos` to list connected repos.
- For failed runs with `has_ai_failure_explanation`, call `GET /runs/{run_id}/failure-explanation` when the user opens **AI failure explanation** (see §7.4).
- For failed runs with RCA data, call `GET /runs/{run_id}/rca` when the user opens **Root Cause Analysis** details (see §7.5).

---

## 5. How to Connect a Repo and Trigger CI

### 5.1 Connect a repository

Pick a local repo to connect, e.g. `/path/to/demo_app`.

From the CI project root:

```bash
cd /path/to/ai_native_cicd
python connect_repo.py /path/to/demo_app
```

What this does:

- Ensures `/Users/victorshin/Desktop/repos/demo_app` is a git repo.
- Writes a `post-commit` hook into:
  - `/Users/victorshin/Desktop/repos/demo_app/.git/hooks/post-commit`.
- Records the connection in `connections.json`.

To inspect connections:

- Use `GET /repos`:

```bash
curl -s http://localhost:8000/repos | python -m json.tool
```

### 5.2 Make a commit and watch CI run

In the connected repo:

```bash
cd /path/to/demo_app
# Make some edit(s)
git add .
git commit -m "feat: add power function"
```

On commit:

- The hook prints:

```text
AI-Native CI/CD – analyzing commit <short_hash>
✅  CI PASSED
   Tests: X/X passed (YY.Y%)
   Duration: 0.XXXs
   Dashboard: http://localhost:5173
   Risk: <score> (<level>) [<model>]
   Risk Signals: <signal_1> | <signal_2> | ...
```

- The API server logs a `POST /hook/commit` and a new pipeline run (with a generated run_id).
- A new `ci_reports/run_<run_id>.json` is created.
- If the run fails, the API also attempts **LLM Root Cause Analysis** and persists `rca_result` in that run JSON.

#### Dynamic Test Selection (hook-triggered runs)
For commits triggered via the connected repo git hook (`/hook/commit`), the system performs **Dynamic Test Selection**:

- Parse the commit diff into `FileDiff` objects (`diff_analyzer/parser.py`).
- Build candidate tests using `TestMapper` (`diff_analyzer/mapper.py`) but **scoped to the connected repo**.
- Apply fallback to run the full suite when:
  - `risk.level` is `critical`, OR
  - `mapping.confidence < 0.25`, OR
  - no candidate tests are found.
- If fallback is not triggered:
  - use the LLM test selector (`diff_analyzer/llm_test_selector.py`) to choose a subset of candidate tests
  - fall back to full suite if the LLM returns an empty/low-confidence selection.

Runtime comparison:
- The API measures a **full-suite runtime first** (not recorded), then runs the subset (or full fallback).
- It computes `runtime_saved_pct` as:
  - `(full_suite_duration - subset_duration) / full_suite_duration * 100`

On the dashboard:

- Refresh `http://localhost:5173`:
  - **Connected Repositories** will list the repo.
  - **Recent Pipeline Runs** will show a new row:
    - Run ID
    - Commit hash (short)
    - Commit message
    - Branch
    - Status
    - Tests / pass rate
    - Duration
    - Timestamp
    - `JSON` link for a per-run report.

### 5.3 Disconnect a repository

From the CI project root:

```bash
cd /path/to/ai_native_cicd
python disconnect_repo.py /path/to/demo_app
```

This:

- Removes the hook from the target repo.
- Removes its entry from `connections.json`.

---

## 6. How to Run and Debug CI Manually (Without Hooks)

If needed, you can invoke the CI engine **directly** via the CLI:

```bash
cd /path/to/ai_native_cicd
python cli.py run --all --report
```

This:

- Runs all tests configured in `CIConfig.test_dir` (default `"."`).
- Writes a new `run_*.json` and baseline report to `ci_reports/`.

To view/compare reports:

```bash
python cli.py report --type full --save
python cli.py report --type comparison --save
```

If you see odd behavior in the dashboard:

- Check API logs (look for `GET /metrics/history`).
- Inspect raw JSON:

```bash
curl -s http://localhost:8000/metrics/history | python -m json.tool
```

If no new runs appear:

- Confirm the hook is installed (`.git/hooks/post-commit` exists).
- Confirm the API is reachable from that machine (`curl /health`).

---

## 7. How to Extend or Modify Behavior

### 7.1 Changing how tests are run

To modify how tests are discovered or executed:

- Edit `ci_engine/config.py` (`CIConfig`) to adjust paths/timeouts.
- Edit `ci_engine/runner.py`:
  - `_build_pytest_command` for CLI flags.
  - `_execute_pytest` if you need more control (e.g., environment vars).

Be careful not to break JSON report generation; `CIRunner` expects `pytest-json-report` output.

### 7.2 Changing how mapping works

Modify `diff_analyzer/mapper.py`:

- Adjust or add mapping strategies.
- Use AST or more sophisticated heuristics.

The API responses for mapping are:

- `POST /diff/analyze` (for the prototype UI).
- `POST /hook/commit` (internal; uses mapping + LLM test selection with fallback, and computes runtime savings).

### 7.3 UI Changes

Main places to modify:

- `frontend/src/App.tsx` – layout and main logic.
- `frontend/src/api.ts` – API URLs and types.
- `frontend/src/components/*` – presentation and layout.

After editing:

- For dev: `npm run dev`.
- For production build: `npm run build` (output to `frontend/dist/`).

### 7.4 AI failure explanation (`ci_engine/failure_explanation.py`)

**When it runs**

- **Record time:** If `CIRunner` records a run and it is not successful, it sets `PipelineMetrics.failure_explanation` using **`explain_test_failures(test_metrics)`**, then saves via `MetricsCollector.record_pipeline_run`. That function prefers **`explain_failures_llm`** when `OPENAI_API_KEY` or `OPENAI_BASE_URL` is set (after `.env` load); otherwise **`explain_failures_heuristic`**. LLM failures fall back to heuristic.

- **Read time (dashboard/API):** **`GET /runs/{run_id}/failure-explanation`** calls **`resolve_failure_explanation_for_run(metrics, metrics_collector)`**. If the stored blob is already from an LLM (non-heuristic `model` field), it returns it. If the explanation is **missing** or **heuristic-only** (`model` is `"heuristic"` or absent) and the LLM is enabled, it calls **`explain_failures_llm`**, updates `metrics.failure_explanation`, **rewrites** `ci_reports/run_<run_id>.json`, and returns the new payload. This upgrades runs that were first recorded without API keys after you add `.env` and restart the server.

**Implementation notes**

- LLM calls use **httpx** to `POST {OPENAI_BASE_URL}/chat/completions` with `response_format: {"type": "json_object"}`.
- Failure output is bundled with size limits (`MAX_FAILURES_IN_BUNDLE`, per-message and total character caps) to control cost.

**Manual check**

```bash
curl -s "http://localhost:8000/runs/<run_id>/failure-explanation" | python -m json.tool
```

Use a `run_id` from a **failed** run (`success: false` in history).

### 7.5 Root Cause Analysis (RCA) (`ci_engine/rca.py`, `ci_engine/rca_engine.py`)

RCA is a separate feature from failure explanation: it tries to identify likely root-cause file/line locations and suggest a fix using diff-aware evidence.

**When it runs**

- RCA is generated in `POST /hook/commit` for **failed hook-triggered runs**. The API builds evidence with `build_rca_evidence_bundle(...)`, calls `generate_rca_llm(...)`, and stores the result in `PipelineMetrics.rca_result`.
- `python cli.py run` (manual CLI path) does not currently generate RCA directly.

**Evidence input to RCA**

The evidence bundle includes:

- run metadata (`run_id`, commit hash, branch, commit message)
- failed test tuples and trace snippets
- changed files, changed line ranges, and candidate symbols from the parsed diff
- prior failure explanation (if available)
- trimmed `stdout`/`stderr` from test execution

This keeps RCA grounded in both code changes and failure output.

**Output shape**

RCA result is structured JSON with fields such as:

- `status` (`ok` or `error`)
- `summary`
- `likely_root_causes` (file + line ranges + reason)
- `suggested_fix`
- `confidence`
- `primary_file`, `primary_line`
- metadata (`model`, `attempts`, `usage`, `estimated_cost_usd`, `latency_s`, optional `error`)

Fetch RCA for a run:

```bash
curl -s "http://localhost:8000/runs/<run_id>/rca" | python -m json.tool
```

**LLM config and resilience**

- Uses the same `.env` variables: `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL`.
- Default timeout per RCA LLM attempt: **45s**.
- Retry policy: up to **3 attempts** with exponential backoff + jitter.
- On repeated failure, RCA returns a structured `status: "error"` payload so API responses and history remain stable.

**Where RCA appears**

- Stored in each run JSON (`ci_reports/run_<run_id>.json`) as `rca_result`.
- Included in report generation payloads.
- Exposed in run history summaries via RCA status fields (e.g., `has_rca`, `rca_status`, `rca_primary_file`).

---

## 8. Cleanup & Non-Essential Files

An AI agent should treat the following as **non-critical** (can be safely deleted/recreated) unless explicitly requested:

- `ci_reports/` – run history and reports (recreated by CI).
- `__pycache__/` – Python bytecode caches.
- `frontend/dist/` – built frontend assets.
- `frontend/node_modules/` – reinstallable via `npm install`.

Docs:

- `PROJECT_OVERVIEW.md` – don’t modify unless asked; it’s for human/AI docs.
- `diagrams/architecture.html` – update if architecture changes, but not required for functionality.

---

## 9. Summary for AI Agents

If you’re an AI coding agent, your **default workflow** should be:

1. **Read** `PROJECT_OVERVIEW.md` and this `INSTRUCTIONS.md`.
2. **Install** dependencies:
   - `pip install -r requirements.txt`
   - `cd frontend && npm install`
3. **Run**:
   - `python cli.py serve` (backend)
   - `npm run dev` (frontend, in `frontend/`)
4. **Connect** a test repo:
   - `python connect_repo.py /absolute/path/to/repo`
5. **Trigger CI**:
   - Make commits in the connected repo; verify hook and dashboard behavior.
6. **Inspect**:
   - `GET /metrics/history` and `GET /reports/run/{run_id}`.
   - For failed runs: `GET /runs/{run_id}/failure-explanation` (see §7.4).
   - For failed hook-triggered runs: `GET /runs/{run_id}/rca` (see §7.5).
7. **Modify/extend**:
   - CI behavior in `ci_engine/` (including `failure_explanation.py`, `rca.py`, and `rca_engine.py` for AI diagnostics).
   - Diff mapping in `diff_analyzer/`.
   - API behavior in `api/`.
   - UI in `frontend/`.

Always prefer editing existing components over replacing them, to maintain the intended architecture. If in doubt about intent, consult `PROJECT_OVERVIEW.md` and `diagrams/architecture.html` before making large-scale changes.
