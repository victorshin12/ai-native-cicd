"""Load `.env` from the repository root (OPENAI_API_KEY, etc.)."""

from pathlib import Path


def load_repo_dotenv() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env")
