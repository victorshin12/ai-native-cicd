"""File-to-test mapper - determines which tests to run based on changed files."""

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

from .parser import FileDiff, ChangeType


@dataclass
class MappingResult:
    """Result of mapping changed files to test files."""

    changed_source_files: list[str] = field(default_factory=list)
    changed_test_files: list[str] = field(default_factory=list)
    mapped_test_files: list[str] = field(default_factory=list)
    unmapped_files: list[str] = field(default_factory=list)
    mapping_details: dict[str, list[str]] = field(default_factory=dict)
    confidence: float = 1.0  # 0.0 to 1.0

    @property
    def all_test_files(self) -> list[str]:
        """Get all test files to run (mapped + directly changed)."""
        return list(set(self.mapped_test_files + self.changed_test_files))

    @property
    def has_unmapped(self) -> bool:
        return len(self.unmapped_files) > 0


class TestMapper:
    """Maps changed source files to relevant test files."""

    # Conventional mapping patterns
    NAMING_PATTERNS = [
        # src/module/file.py -> tests/test_module.py
        lambda src, test_dir: (
            Path(test_dir) / f"test_{Path(src).parent.name}.py"
        ),
        # src/auth/authentication.py -> tests/test_auth.py
        lambda src, test_dir: (
            Path(test_dir) / f"test_{Path(src).parts[-2] if len(Path(src).parts) >= 2 else Path(src).stem}.py"
        ),
        # src/module/file.py -> tests/test_file.py
        lambda src, test_dir: (
            Path(test_dir) / f"test_{Path(src).stem}.py"
        ),
    ]

    def __init__(self, project_root: str = ".", test_dir: str = "example_project/tests",
                 src_dir: str = "example_project/src"):
        self.project_root = Path(project_root)
        self.test_dir = Path(test_dir)
        self.src_dir = Path(src_dir)
        self._import_map: dict[str, set[str]] | None = None

    def map_changes_to_tests(self, file_diffs: list[FileDiff]) -> MappingResult:
        """
        Map a set of file changes to the test files that should be run.

        Uses multiple strategies:
        1. Direct test file changes → run those tests
        2. Naming convention mapping (src/auth/* → tests/test_auth.py)
        3. Import analysis (which test files import the changed module)
        4. Integration tests always run if any source changes detected
        """
        result = MappingResult()

        for diff in file_diffs:
            if not diff.file_path.endswith(".py"):
                continue

            if diff.is_test_file:
                result.changed_test_files.append(diff.file_path)
            elif diff.is_source_file:
                result.changed_source_files.append(diff.file_path)

                # Try to map to test files
                mapped = self._find_test_files(diff)
                if mapped:
                    result.mapped_test_files.extend(mapped)
                    result.mapping_details[diff.file_path] = mapped
                else:
                    result.unmapped_files.append(diff.file_path)

        # Always include integration tests if any source files changed
        if result.changed_source_files:
            integration_test = str(self.test_dir / "test_integration.py")
            if (
                self.project_root / integration_test
            ).exists() and integration_test not in result.mapped_test_files:
                result.mapped_test_files.append(integration_test)

        # Deduplicate
        result.mapped_test_files = list(set(result.mapped_test_files))
        result.changed_test_files = list(set(result.changed_test_files))

        # Calculate confidence
        result.confidence = self._calculate_confidence(result)

        return result

    def _find_test_files(self, diff: FileDiff) -> list[str]:
        """Find test files for a given source file change."""
        found_tests = []

        # Strategy 1: Naming convention
        convention_tests = self._find_by_naming_convention(diff.file_path)
        found_tests.extend(convention_tests)

        # Strategy 2: Import analysis
        import_tests = self._find_by_imports(diff.file_path)
        found_tests.extend(import_tests)

        return list(set(found_tests))

    def _find_by_naming_convention(self, source_path: str) -> list[str]:
        """Find test files based on naming conventions."""
        found = []
        for pattern_fn in self.NAMING_PATTERNS:
            try:
                test_path = pattern_fn(source_path, str(self.test_dir))
                full_path = self.project_root / test_path
                if full_path.exists():
                    found.append(str(test_path))
            except (IndexError, ValueError):
                continue
        return found

    def _find_by_imports(self, source_path: str) -> list[str]:
        """Find test files that import the changed source module."""
        if self._import_map is None:
            self._build_import_map()

        # Convert source path to module name
        module_name = self._path_to_module(source_path)
        if not module_name:
            return []

        found = []
        for test_file, imports in self._import_map.items():
            for imp in imports:
                if module_name in imp or Path(source_path).stem in imp:
                    found.append(test_file)
                    break

        return found

    def _build_import_map(self) -> None:
        """Build a map of test file → set of imported modules."""
        self._import_map = {}
        test_dir_full = self.project_root / self.test_dir

        if not test_dir_full.exists():
            return

        for test_file in test_dir_full.glob("test_*.py"):
            relative_path = str(test_file.relative_to(self.project_root))
            imports = self._extract_imports(test_file)
            self._import_map[relative_path] = imports

    def _extract_imports(self, file_path: Path) -> set[str]:
        """Extract all import statements from a Python file."""
        imports = set()
        try:
            source = file_path.read_text()
            tree = ast.parse(source)

            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        imports.add(alias.name)
                elif isinstance(node, ast.ImportFrom):
                    if node.module:
                        imports.add(node.module)
        except (SyntaxError, FileNotFoundError, OSError):
            # Fallback: regex-based import extraction
            try:
                source = file_path.read_text()
                for match in re.finditer(
                    r"^(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))",
                    source,
                    re.MULTILINE,
                ):
                    module = match.group(1) or match.group(2)
                    if module:
                        imports.add(module)
            except (FileNotFoundError, OSError):
                pass

        return imports

    def _path_to_module(self, file_path: str) -> str:
        """Convert a file path to a Python module path."""
        path = Path(file_path)
        # Remove extension
        parts = list(path.with_suffix("").parts)
        # Filter out common non-module directories
        parts = [p for p in parts if p not in (".", "..", "__pycache__")]
        return ".".join(parts)

    def _calculate_confidence(self, result: MappingResult) -> float:
        """Calculate confidence score for the mapping."""
        if not result.changed_source_files:
            return 1.0

        total = len(result.changed_source_files)
        mapped = total - len(result.unmapped_files)

        if total == 0:
            return 1.0

        return round(mapped / total, 2)

    def get_all_test_files(self) -> list[str]:
        """Get all test files in the test directory."""
        test_dir_full = self.project_root / self.test_dir
        if not test_dir_full.exists():
            return []
        return [
            str(f.relative_to(self.project_root))
            for f in test_dir_full.glob("test_*.py")
        ]

    def print_mapping(self, result: MappingResult) -> None:
        """Print a formatted mapping result."""
        print(f"\n{'─'*60}")
        print(f"  File-to-Test Mapping Results")
        print(f"{'─'*60}")
        print(f"  Changed source files: {len(result.changed_source_files)}")
        print(f"  Changed test files:   {len(result.changed_test_files)}")
        print(f"  Mapped test files:    {len(result.mapped_test_files)}")
        print(f"  Unmapped files:       {len(result.unmapped_files)}")
        print(f"  Confidence:           {result.confidence:.0%}")

        if result.mapping_details:
            print(f"\n  Mapping Details:")
            for src, tests in result.mapping_details.items():
                print(f"    {src} →")
                for t in tests:
                    print(f"      • {t}")

        if result.unmapped_files:
            print(f"\n  ⚠ Unmapped files (will trigger full test run):")
            for f in result.unmapped_files:
                print(f"    • {f}")

        print(f"\n  Tests to run ({len(result.all_test_files)}):")
        for t in sorted(result.all_test_files):
            print(f"    → {t}")
        print(f"{'─'*60}\n")
