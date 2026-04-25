"""CLI entry point for the AI-Native CI/CD System."""

import argparse
import json
import sys
from pathlib import Path

from ci_engine.config import CIConfig
from ci_engine.runner import CIRunner
from ci_engine.metrics import MetricsCollector
from ci_engine.report import ReportGenerator
from diff_analyzer.parser import DiffParser
from diff_analyzer.mapper import TestMapper


def main():
    parser = argparse.ArgumentParser(
        description="AI-Native CI/CD System - Intelligent CI pipeline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Run all tests and generate baseline report
  python cli.py run --all

  # Analyze diff between branches
  python cli.py analyze --base main --head feature-branch

  # Run tests with diff analysis
  python cli.py run --base main --head feature-branch

  # Analyze a diff from stdin/file
  python cli.py analyze --diff-file changes.diff

  # Generate comparison report
  python cli.py report --type comparison

  # Start the API server
  python cli.py serve
        """,
    )

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # ── Run command ──
    run_parser = subparsers.add_parser("run", help="Run CI pipeline (execute tests)")
    run_parser.add_argument("--all", action="store_true", help="Run all tests")
    run_parser.add_argument("--base", default="main", help="Base branch (default: main)")
    run_parser.add_argument("--head", default="", help="Head branch to compare")
    run_parser.add_argument("--test-files", nargs="*", help="Specific test files to run")
    run_parser.add_argument("--report", action="store_true", help="Generate report after run")

    # ── Analyze command ──
    analyze_parser = subparsers.add_parser("analyze", help="Analyze diff and map to tests")
    analyze_parser.add_argument("--base", default="main", help="Base branch")
    analyze_parser.add_argument("--head", default="", help="Head branch")
    analyze_parser.add_argument("--diff-file", help="Path to diff file")
    analyze_parser.add_argument("--json", action="store_true", help="Output as JSON")

    # ── Report command ──
    report_parser = subparsers.add_parser("report", help="Generate or view reports")
    report_parser.add_argument(
        "--type",
        choices=["baseline", "comparison", "full", "final"],
        default="full",
        help="Report type",
    )
    report_parser.add_argument("--save", action="store_true", help="Save report to file")
    report_parser.add_argument(
        "--last-runs",
        type=int,
        default=0,
        help="For --type final: use only the N most recent runs",
    )

    # ── Serve command ──
    serve_parser = subparsers.add_parser("serve", help="Start the API server")
    serve_parser.add_argument("--host", default="0.0.0.0", help="Host (default: 0.0.0.0)")
    serve_parser.add_argument("--port", type=int, default=8000, help="Port (default: 8000)")

    args = parser.parse_args()

    from ci_engine.load_env import load_repo_dotenv

    load_repo_dotenv()

    if args.command is None:
        parser.print_help()
        sys.exit(1)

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

    if args.command == "run":
        _handle_run(args, ci_runner, diff_parser, test_mapper, report_generator)
    elif args.command == "analyze":
        _handle_analyze(args, diff_parser, test_mapper)
    elif args.command == "report":
        _handle_report(args, metrics_collector, report_generator)
    elif args.command == "serve":
        _handle_serve(args)


def _handle_run(args, ci_runner, diff_parser, test_mapper, report_generator):
    """Handle the 'run' command."""
    commit_hash = ""
    branch = ""

    if args.head:
        # Get diff analysis first
        file_diffs = diff_parser.get_diff_between_branches(args.base, args.head)
        mapping = test_mapper.map_changes_to_tests(file_diffs)
        test_mapper.print_mapping(mapping)

        commit_hash = diff_parser.get_current_commit()
        branch = args.head
    else:
        try:
            commit_hash = diff_parser.get_current_commit()
            branch = diff_parser.get_current_branch()
        except Exception:
            pass

    if args.test_files:
        # Run specific test files
        metrics = ci_runner.run_selective_tests(
            args.test_files, commit_hash=commit_hash, branch=branch
        )
    else:
        # Run all tests (MVP default)
        metrics = ci_runner.run_all_tests(
            commit_hash=commit_hash, branch=branch
        )

    if args.report:
        report = report_generator.generate_baseline_report(metrics)
        report_generator.print_report(report)
        path = report_generator.save_report(report)
        print(f"  Report saved to: {path}")

    sys.exit(0 if metrics.success else 1)


def _handle_analyze(args, diff_parser, test_mapper):
    """Handle the 'analyze' command."""
    if args.diff_file:
        diff_text = Path(args.diff_file).read_text()
        file_diffs = diff_parser.parse_diff_text(diff_text)
    elif args.head:
        file_diffs = diff_parser.get_diff_between_branches(args.base, args.head)
    else:
        # Analyze staged changes
        file_diffs = diff_parser.get_diff_staged()

    mapping = test_mapper.map_changes_to_tests(file_diffs)

    if args.json:
        output = {
            "changed_source_files": mapping.changed_source_files,
            "changed_test_files": mapping.changed_test_files,
            "mapped_test_files": mapping.mapped_test_files,
            "unmapped_files": mapping.unmapped_files,
            "all_test_files": mapping.all_test_files,
            "confidence": mapping.confidence,
            "mapping_details": mapping.mapping_details,
        }
        print(json.dumps(output, indent=2))
    else:
        test_mapper.print_mapping(mapping)


def _handle_report(args, metrics_collector, report_generator):
    """Handle the 'report' command."""
    latest = metrics_collector.get_latest()

    if latest is None:
        print("No pipeline runs recorded yet. Run tests first with: python cli.py run --all")
        sys.exit(1)

    if args.type == "baseline":
        report = report_generator.generate_baseline_report(latest)
    elif args.type == "comparison":
        report = report_generator.generate_comparison_report(latest)
    elif args.type == "final":
        history = metrics_collector.get_history()
        runs = history[-args.last_runs:] if args.last_runs and args.last_runs > 0 else history
        report = report_generator.generate_final_report(runs)
    else:
        report = report_generator.generate_full_report(latest)

    report_generator.print_report(report)

    if args.save:
        path = report_generator.save_report(report)
        print(f"  Report saved to: {path}")


def _handle_serve(args):
    """Handle the 'serve' command."""
    import uvicorn

    print(f"\n  Starting AI-Native CI/CD API server on {args.host}:{args.port}")
    print(f"  API docs available at: http://{args.host}:{args.port}/docs\n")
    uvicorn.run("api.main:app", host=args.host, port=args.port, reload=True)


if __name__ == "__main__":
    main()
