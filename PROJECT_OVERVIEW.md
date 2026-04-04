## AI-Native CI/CD System – Project Overview

This document summarizes the current architecture and behavior of your AI‑native CI system as it exists now (after cleanup and refactoring away from the old `example_project`).

---

## 1. High-Level Concept

This project is a **local, AI-informed CI system** that:

- Lets you **connect any local git repository** with a single command.
- Installs a **post-commit git hook** into that repo.
- On every commit, the hook sends:
  - repo name + path
  - branch
  - commit hash
  - commit message
  - unified diff for that commit  
  to your **FastAPI backend**.
- The backend:
  - Parses the diff and maps changed files → tests (Diff Analyzer).
  - Runs tests via a **CI engine** (pytest-based).
  - Records detailed **per-run metrics and reports**.
- A **React + Tailwind dashboard** shows:
  - Connected repos
  - Recent pipeline runs (one row per commit)
  - Commit hash + message, status, tests, duration
  - Per-run JSON reports via `/reports/run/{run_id}`
  - **AI failure explanation** for failed runs (LLM when configured, with heuristic fallback)
  - A **Diff → Test Mapping** prototype panel to visualize mapping logic.

The system is fully local and self-contained; no external CI service is required.

---

## 2. Core Components

### 2.1 Hooks & Repository Connection

**Files:**

- `connect_repo.py`
- `disconnect_repo.py`
- `hooks/post-commit`
- `connections.json` (generated)

**Behavior:**

- `connect_repo.py /path/to/repo`
  - Verifies the target has a `.git` directory.
  - Installs a `post-commit` hook into `repo/.git/hooks/post-commit`.
  - Records the connection in `connections.json`:
    - `name`, `path`, `connected_at`, `api_url`.
  - If a hook already exists:
    - Backs it up to `.git/hooks/post-commit.bak`.

- `disconnect_repo.py /path/to/repo`
  - Removes **this tool’s** `post-commit` hook.
  - Restores `.bak` if it existed.
  - Removes the entry from `connections.json`.

- `hooks/post-commit` (template & generated hook content):
  - On each commit:
    - Gathers:
      - `REPO_NAME`, `REPO_PATH`
      - `COMMIT_HASH` (short + full)
      - `BRANCH`
      - `COMMIT_MSG` (first line)
    - Computes diff for the commit (against `HEAD~1` or empty tree).
    - Sends a POST to `AI_CICD_API/hook/commit` with:
      - `repo_name`, `repo_path`
      - `commit_hash`, `branch`
      - `commit_message`
      - `diff_text`
    - If the API server is up:
      - Receives JSON with pipeline results and prints:
        - `CI PASSED/FAILED`
        - `Tests: passed/total (pass_rate)`
        - `Duration`
        - Dashboard URL.
    - If the API is not up:
      - Prints a warning and skips CI for that commit.

This layer is the **integration glue** between arbitrary git repos and your CI system.

---

### 2.2 CI Engine (`ci_engine/`)

**Files:**

- `ci_engine/config.py` (`CIConfig`)
- `ci_engine/runner.py` (`CIRunner`)
- `ci_engine/metrics.py` (`TestMetric`, `PipelineMetrics`, `MetricsCollector`)
- `ci_engine/report.py` (`ReportGenerator`)
- `ci_engine/failure_explanation.py` – AI failure summaries for failed runs (OpenAI-compatible LLM + heuristic fallback; see §2.3)
- `ci_engine/load_env.py` – loads repo-root `.env` into the process (`python-dotenv`)

**Key behavior:**

- `CIConfig`
  - Defaults:
    - `project_root = "."`
    - `test_dir = "."`
    - `src_dir = "."`
  - CI is no longer bound to `example_project/`.

- `CIRunner`
  - `run_all_tests(test_files=None, commit_hash="", branch="", commit_message="")`
    - Builds a pytest command with JSON reporting.
    - Executes tests (either:
      - All tests under the configured `test_dir`, or
      - A subset if `test_files` is provided).
    - Parses the pytest JSON into `TestMetric` objects.
    - Aggregates into a `PipelineMetrics` object:
      - `run_id`
      - `timestamp`
      - `total_tests`, `passed`, `failed`, `errors`, `skipped`
      - `total_duration`
      - `commit_hash`, `branch`, `commit_message`.
    - Hands metrics to `MetricsCollector.record_pipeline_run`.
  - On **recorded failed** runs (`record` and not success), calls `explain_test_failures()` in `failure_explanation.py` and stores the result on `PipelineMetrics.failure_explanation` before `record_pipeline_run`.

- `MetricsCollector`
  - Saves each run to `ci_reports/run_<run_id>.json` with:
    - Summary fields (tests, duration, pass rate, commit info).
    - Full list of per-test metrics.
  - **No stale cache:** always reloads history from disk:
    - `get_history()`, `get_latest()`, `get_baseline()` all call `_load_history()`.
  - `get_by_run_id(run_id)` returns metrics for a specific run (or `None`).

- `ReportGenerator`
  - Can generate:
    - Baseline report from a run.
    - Comparison report vs. baseline.
    - Full report including slowest tests and per-file performance profile.
  - Used by the API’s `/reports/*` endpoints and `/reports/run/{run_id}`.

The CI engine is your **test execution and metrics heart**.

---

### 2.3 AI failure explanation (`ci_engine/failure_explanation.py`)

When a pipeline run has failing or errored tests, the system can attach a structured **`failure_explanation`** blob to the saved run JSON (`ci_reports/run_<run_id>.json`):

- **`explanation`** – short plain-English summary
- **`likely_file`**, **`likely_component`**, **`confidence`**
- **`model`** – OpenAI model id when the LLM path ran, or `"heuristic"` for the non-LLM fallback

**LLM path (`explain_failures_llm`):** If `OPENAI_API_KEY` or `OPENAI_BASE_URL` is set in the environment, the module POSTs to an OpenAI-compatible **`/v1/chat/completions`** endpoint (via **httpx**), sends a capped bundle of pytest tracebacks, and asks for strict JSON (`response_format: json_object`). Optional env: **`OPENAI_MODEL`** (default `gpt-4o-mini`), **`OPENAI_BASE_URL`**.

**Heuristic path (`explain_failures_heuristic`):** Used when LLM is not configured, the HTTP call fails, or the model returns invalid JSON.

**At CI record time:** `CIRunner` calls **`explain_test_failures()`**, which prefers the LLM when enabled.

**On dashboard fetch:** **`GET /runs/{run_id}/failure-explanation`** uses **`resolve_failure_explanation_for_run()`**. If the stored explanation is missing or was produced with **`model: "heuristic"`** (or legacy runs with no `model`), and the LLM is enabled, the API **calls the LLM again**, **overwrites** `failure_explanation` in the run file via `MetricsCollector.record_pipeline_run`, and returns the upgraded payload. If a non-heuristic `model` is already stored, the endpoint returns it without another LLM call.

**Environment loading:** Variables are read with **`os.getenv`**. A repo-root **`.env`** file is **not** loaded by Python automatically; **`ci_engine/load_env.load_repo_dotenv()`** is invoked at startup from **`api/main.py`** (before the FastAPI app is constructed) and from **`cli.py`** (after argument parsing) so `python cli.py serve`, uvicorn workers, and `python cli.py run` all see `OPENAI_*` keys from `.env`. Dependency: **`python-dotenv`** in `requirements.txt`.

---

### 2.4 Diff Analyzer (`diff_analyzer/`)

**Files:**

- `diff_analyzer/parser.py` (`DiffParser`, `FileDiff`, `HunkChange`)
- `diff_analyzer/mapper.py` (`TestMapper`, `MappingResult`)

**Key behavior:**

- `DiffParser`
  - Parses raw unified diff text into:
    - A list of `FileDiff` objects.
  - Each `FileDiff` describes:
    - `file_path`
    - `change_type` (added/modified/deleted/renamed)
    - `additions` / `deletions`
    - `hunks`: start line, added/removed lines.

- `TestMapper`
  - Maps **changed source files** to **tests** using:
    - Naming conventions (e.g. `src/auth/*` → `tests/test_auth.py`).
    - Import analysis (AST parse of test files).
  - Returns a `MappingResult`:
    - `changed_source_files`
    - `changed_test_files`
    - `mapped_test_files`
    - `unmapped_files`
    - `mapping_details` (which tests came from which source file)
    - `confidence` (0–1).

The diff analyzer is your **intelligence layer** for “which tests should we run for this change?” (in the MVP you still run all tests, but mapping is available for analysis and future optimization).

---

### 2.5 API Layer (`api/`)

**Files:**

- `api/main.py` (FastAPI app)
- `api/schemas.py` (Pydantic models)

**Important schemas:**

- `HookCommitRequest`
  - `repo_name`, `repo_path`
  - `commit_hash`, `branch`
  - `commit_message`
  - `diff_text`
- `PipelineStatus` (for `/tests/run`)
- `DiffAnalysisResponse` (for `/diff/analyze`)
- `ConnectedRepo` (for `/repos`).
- `FailureExplanationPayload` / `FailureExplanationResponse` (for `/runs/{run_id}/failure-explanation`).

**Startup:** `load_repo_dotenv()` runs at import time so `.env` in the repo root is applied before routes handle requests.

**Key endpoints:**

- `GET /health`
  - Simple `"healthy"` check.

- `POST /hook/commit`  
  Called by the post-commit hook.

  - Steps:
    1. Parse `diff_text` with `DiffParser`.
    2. Run `TestMapper` → `MappingResult`.
    3. Call `CIRunner.run_all_tests(...)` with:
       - Shortened `commit_hash`
       - `branch`
       - `commit_message`.
    4. Persist run JSON + baseline report.
  - Returns:
    - `status`: `"completed"`, `source`: `"hook"`.
    - Commit metadata and `pipeline` summary.
    - `diff_analysis` summary (mapped/unmapped tests, confidence).
    - `report_path` to the saved report JSON.

- `GET /metrics/history`
  - Returns:
    - `runs`: list of summarized runs (1 per commit/test run).
    - `total_runs`.

- `GET /reports/run/{run_id}`
  - Loads metrics for that `run_id`.
  - Generates a **full report** via `ReportGenerator.generate_full_report`.
  - Returns the report JSON (slowest tests, per-file stats, history context).

- `GET /repos`
  - Returns connections from `connections.json`:
    - Which repos are connected (by `connect_repo.py`).

- `GET /runs/{run_id}/failure-explanation`
  - For **failed** runs only.
  - Returns stored `failure_explanation` or upgrades a heuristic/missing explanation via **`resolve_failure_explanation_for_run`** (LLM + persist when configured).
  - Used by the dashboard **AI failure explanation** modal.

- Additional report endpoints:
  - `GET /reports/latest`, `/reports/baseline`, `/reports/comparison` (for CLI or manual analysis).

**CORS is enabled** so the React frontend can call these routes directly from `http://localhost:5173`.

---

## 3. Frontend (React Dashboard)

**Location:** `frontend/`  
**Key files:**

- `src/App.tsx`
- `src/api.ts`
- `src/components/Layout.tsx`, `Panel.tsx`, `StatsCards.tsx`

### 3.1 Layout

- Top header only (no side nav):
  - Title: **AI-Native CI/CD Dashboard**
  - Subtitle: **Connected repos · Commits · Test runs**
  - API status pill with `http://localhost:8000`.

### 3.2 Top metrics

Using `GET /metrics/history`:

- **Total Runs**
- **Latest Pass Rate**
- **Latest Duration**
- **Latest Tests**

Implementation details:

- `sortedRuns` = history runs sorted by `timestamp` descending.
- `latestRun = sortedRuns[0]`.

### 3.3 Diff → Test Mapping (Prototype Panel)

- A textarea where you can paste raw `git diff` output.
- Calls `POST /diff/analyze` with:
  - `diff_text` only (no branches).
- Displays:
  - Mapping **confidence**.
  - `tests to run / total tests`.
  - Changed source files.
  - Mapped test files.

This is a **prototype / explainer** for your test selection logic; the actual hook endpoint uses the same mapping under the hood.

### 3.4 Connected Repositories Panel

Using `GET /repos`:

- Shows each connected repo:
  - `name`
  - `path`
  - `connected_at`.
- When empty, shows setup instructions:

```bash
python connect_repo.py /path/to/your/repo
```

and/or copying `hooks/post-commit` manually.

### 3.5 Recent Pipeline Runs (Per-Commit View)

Using `GET /metrics/history`:

- Table columns:
  - **Run**:
    - `run_id`
    - `commit_hash` (short)
    - `commit_message` (truncated).
  - **Branch**
  - **Status** (pass/fail chip)
  - **Tests (pass rate)** (e.g., `175/175 (100.0%)`)
  - **Duration**
  - **Timestamp**
  - **Report**:
    - `JSON` link to `GET /reports/run/{run_id}`, using `API_BASE`.
  - When `has_ai_failure_explanation` is true (from history summary), an **AI failure explanation** control loads `GET /runs/{run_id}/failure-explanation` and shows explanation, likely file/component, confidence, and `model`.

Runs are sorted **newest → oldest** by `timestamp`.

---

## 4. Architecture Diagram

**File:** `diagrams/architecture.html`

Contains four Mermaid diagrams that now reflect the current design:

1. **System Overview**
   - Developer repos
   - Hooks + `connect_repo.py`
   - FastAPI API + diff analyzer + CI engine
   - Dashboard UI
   - Storage (`ci_reports/`, `connections.json`).

2. **Pipeline Data Flow (Commit → CI → Dashboard)**
   - `git commit` → post-commit hook → `/hook/commit` → diff mapping → CI run → metrics → dashboard fetches history + per-run reports.

3. **Component Architecture**
   - `hooks/`, `connect_repo.py`, `disconnect_repo.py`
   - `diff_analyzer/`, `ci_engine/`, `api/`, `frontend/`
   - `cli.py` connecting directly to the CI engine and reports.

4. **Future Roadmap (Weeks 1–10)**
   - Weeks 1–3: what you have now (static CI, mapping, metrics, reports, dashboard, hooks).
   - Weeks 4–6: LLM integration, risk scoring, dynamic test selection (implemented for hook-triggered runs).
   - Weeks 7–10: further failure intelligence and evaluation; **AI failure explanation** for failed runs is implemented (`failure_explanation.py` + `/runs/{run_id}/failure-explanation`).

Open this file in a browser to use in your slides or writeup.

---

## 5. What Was Removed / Simplified

- **`example_project/`** (old sample e-commerce app):
  - Completely deleted.
  - `CIConfig` updated so no code references it.
- **Build artifacts and caches:**
  - `ci_reports/` contents.
  - `__pycache__/` directories across modules.
  - `frontend/dist/`, `frontend/node_modules/` (reinstallable).
- **UI clutter:**
  - Sidebar tabs removed.
  - “Run Full Test Suite” panel removed from UI (you still have `python cli.py run --all`).
  - Extra stat cards (API base, last status) removed to keep metrics focused.

The result is a **lean, repo-connected CI system** with:

- Minimal but powerful backend (hooks + diff + CI + metrics + reports).
- A focused UI (connected repos, commits, and reports).
- An architecture diagram and markdown overview for documentation and presentations.

