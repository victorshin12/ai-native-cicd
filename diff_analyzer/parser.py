"""Git diff parser - extracts changed files and their modifications."""

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from enum import Enum


class ChangeType(Enum):
    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"
    RENAMED = "renamed"


@dataclass
class HunkChange:
    """A single hunk of changes within a file."""

    start_line: int
    end_line: int
    added_lines: list[str] = field(default_factory=list)
    removed_lines: list[str] = field(default_factory=list)


@dataclass
class FileDiff:
    """Represents changes to a single file."""

    file_path: str
    change_type: ChangeType
    hunks: list[HunkChange] = field(default_factory=list)
    old_path: str = ""  # For renames
    additions: int = 0
    deletions: int = 0

    @property
    def total_changes(self) -> int:
        return self.additions + self.deletions

    @property
    def is_test_file(self) -> bool:
        name = Path(self.file_path).name
        return name.startswith("test_") or name.endswith("_test.py")

    @property
    def is_source_file(self) -> bool:
        return self.file_path.endswith(".py") and not self.is_test_file

    @property
    def module_path(self) -> str:
        """Extract module path (e.g., 'src/auth' from 'example_project/src/auth/authentication.py')."""
        path = Path(self.file_path)
        parts = path.parts
        # Find the src directory and return the module path
        for i, part in enumerate(parts):
            if part == "src" and i + 1 < len(parts):
                return str(Path(*parts[i : -1]))
        return str(path.parent)


class DiffParser:
    """Parses git diffs to extract file changes."""

    def __init__(self, repo_path: str = "."):
        self.repo_path = Path(repo_path)

    def get_diff_between_branches(
        self, base_branch: str = "main", head_branch: str = "HEAD"
    ) -> list[FileDiff]:
        """Get diff between two branches."""
        diff_output = self._run_git_diff(base_branch, head_branch)
        return self.parse_diff_text(diff_output)

    def get_diff_for_commit(self, commit_hash: str) -> list[FileDiff]:
        """Get diff for a specific commit."""
        diff_output = self._run_git_command(["git", "diff", f"{commit_hash}~1", commit_hash])
        return self.parse_diff_text(diff_output)

    def get_diff_staged(self) -> list[FileDiff]:
        """Get diff for staged changes."""
        diff_output = self._run_git_command(["git", "diff", "--cached"])
        return self.parse_diff_text(diff_output)

    def get_diff_unstaged(self) -> list[FileDiff]:
        """Get diff for unstaged changes."""
        diff_output = self._run_git_command(["git", "diff"])
        return self.parse_diff_text(diff_output)

    def get_changed_files(
        self, base_branch: str = "main", head_branch: str = "HEAD"
    ) -> list[str]:
        """Get list of changed file paths between branches."""
        output = self._run_git_command(
            ["git", "diff", "--name-only", base_branch, head_branch]
        )
        return [line.strip() for line in output.strip().split("\n") if line.strip()]

    def parse_diff_text(self, diff_text: str) -> list[FileDiff]:
        """Parse raw git diff text into structured FileDiff objects."""
        if not diff_text.strip():
            return []

        file_diffs = []
        current_file = None
        current_hunk = None

        for line in diff_text.split("\n"):
            # New file diff header
            if line.startswith("diff --git"):
                if current_file:
                    if current_hunk:
                        current_file.hunks.append(current_hunk)
                    file_diffs.append(current_file)

                # Extract file path from diff header
                parts = line.split(" b/")
                file_path = parts[-1] if len(parts) > 1 else ""
                current_file = FileDiff(
                    file_path=file_path,
                    change_type=ChangeType.MODIFIED,
                )
                current_hunk = None

            # File status indicators
            elif line.startswith("new file"):
                if current_file:
                    current_file.change_type = ChangeType.ADDED

            elif line.startswith("deleted file"):
                if current_file:
                    current_file.change_type = ChangeType.DELETED

            elif line.startswith("rename from"):
                if current_file:
                    current_file.change_type = ChangeType.RENAMED
                    current_file.old_path = line.split("rename from ")[-1]

            # Hunk header (@@ -start,count +start,count @@)
            elif line.startswith("@@"):
                if current_file and current_hunk:
                    current_file.hunks.append(current_hunk)

                # Parse hunk header
                try:
                    parts = line.split("@@")[1].strip()
                    new_part = parts.split("+")[1].split(",")[0] if "+" in parts else "1"
                    start_line = int(new_part)
                except (IndexError, ValueError):
                    start_line = 1

                current_hunk = HunkChange(start_line=start_line, end_line=start_line)

            # Added lines
            elif line.startswith("+") and not line.startswith("+++"):
                if current_file:
                    current_file.additions += 1
                if current_hunk:
                    current_hunk.added_lines.append(line[1:])
                    current_hunk.end_line += 1

            # Removed lines
            elif line.startswith("-") and not line.startswith("---"):
                if current_file:
                    current_file.deletions += 1
                if current_hunk:
                    current_hunk.removed_lines.append(line[1:])

        # Don't forget the last file
        if current_file:
            if current_hunk:
                current_file.hunks.append(current_hunk)
            file_diffs.append(current_file)

        return file_diffs

    def _run_git_diff(self, base: str, head: str) -> str:
        """Run git diff between two refs."""
        return self._run_git_command(["git", "diff", base, head])

    def _run_git_command(self, cmd: list[str]) -> str:
        """Execute a git command and return output."""
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                cwd=self.repo_path,
            )
            return result.stdout
        except Exception as e:
            print(f"Git command failed: {e}")
            return ""

    def get_current_branch(self) -> str:
        """Get current git branch name."""
        output = self._run_git_command(["git", "rev-parse", "--abbrev-ref", "HEAD"])
        return output.strip()

    def get_current_commit(self) -> str:
        """Get current git commit hash."""
        output = self._run_git_command(["git", "rev-parse", "HEAD"])
        return output.strip()[:8]
