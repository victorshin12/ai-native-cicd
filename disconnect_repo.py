#!/usr/bin/env python3
"""
Disconnect a Git repository from the AI-Native CI/CD system.

Usage:
    python disconnect_repo.py /path/to/your/repo

Removes the post-commit hook and connection record.
"""

import json
import sys
from pathlib import Path

CI_PROJECT_ROOT = Path(__file__).resolve().parent
CONNECTIONS_FILE = CI_PROJECT_ROOT / "connections.json"


def load_connections() -> dict:
    if CONNECTIONS_FILE.exists():
        return json.loads(CONNECTIONS_FILE.read_text())
    return {"repos": []}


def save_connections(data: dict) -> None:
    CONNECTIONS_FILE.write_text(json.dumps(data, indent=2))


def main():
    if len(sys.argv) < 2:
        print("Usage: python disconnect_repo.py /path/to/your/repo")
        print()
        # Show currently connected repos
        connections = load_connections()
        if connections["repos"]:
            print("Currently connected repos:")
            for repo in connections["repos"]:
                print(f"  • {repo['name']}  ({repo['path']})")
        else:
            print("No repos are currently connected.")
        sys.exit(1)

    repo_path = Path(sys.argv[1]).resolve()
    hook_file = repo_path / ".git" / "hooks" / "post-commit"

    removed_hook = False
    if hook_file.exists():
        content = hook_file.read_text()
        if "AI-Native CI/CD" in content:
            hook_file.unlink()
            removed_hook = True

            # Restore backup if one exists
            backup = hook_file.with_suffix(".bak")
            if backup.exists():
                backup.rename(hook_file)
                print(f"ℹ  Restored original post-commit hook from backup.")
        else:
            print(f"⚠  post-commit hook exists but was not installed by this tool.")
            print(f"   Leaving it untouched.")

    # Remove from connections
    connections = load_connections()
    original_count = len(connections["repos"])
    connections["repos"] = [
        r for r in connections["repos"] if r["path"] != str(repo_path)
    ]
    removed_record = len(connections["repos"]) < original_count
    save_connections(connections)

    if removed_hook or removed_record:
        print()
        print(f"✅  Disconnected: {repo_path.name}")
        if removed_hook:
            print(f"   Removed hook: {hook_file}")
        if removed_record:
            print(f"   Removed connection record.")
        print()
    else:
        print()
        print(f"ℹ  {repo_path.name} was not connected (no hook or record found).")
        print()


if __name__ == "__main__":
    main()
