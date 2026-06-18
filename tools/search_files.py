"""
tools/search_files.py — Search the workspace by filename or file content.
"""

import os
import fnmatch
from .registry import Tool

# Maximum results returned
MAX_RESULTS = 50
# Skip binary-looking files when searching content
SKIP_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".svg",
    ".pdf", ".zip", ".tar", ".gz", ".rar", ".7z",
    ".exe", ".dll", ".so", ".dylib", ".bin", ".pyc",
    ".woff", ".woff2", ".ttf", ".eot",
    ".mp3", ".mp4", ".wav", ".avi", ".mov",
}
SKIP_DIRS = {
    "__pycache__", ".git", "node_modules", ".venv", "venv",
    "env", ".env", "dist", "build",
}


class SearchFilesTool(Tool):
    """Search the workspace by filename glob or text content."""

    def __init__(self, workspace_dir: str) -> None:
        self._workspace = os.path.abspath(workspace_dir)

    @property
    def name(self) -> str:
        return "search_files"

    @property
    def description(self) -> str:
        return (
            "Search workspace files. "
            "Mode 'by_name': find files matching a glob pattern (e.g. '*.py', 'App*'). "
            "Mode 'by_content': find files containing a specific text string."
        )

    @property
    def parameters(self) -> dict:
        return {
            "mode": {
                "type": "string",
                "description": "Search mode: 'by_name' or 'by_content'.",
            },
            "query": {
                "type": "string",
                "description": (
                    "For 'by_name': a glob pattern like '*.py' or 'index.*'. "
                    "For 'by_content': the exact text string to search for."
                ),
            },
            "case_sensitive": {
                "type": "boolean",
                "description": "Whether the search is case-sensitive. Default: false.",
            },
        }

    def execute(self, args: dict) -> str:
        mode = args.get("mode", "").strip().lower()
        query = args.get("query", "").strip()
        case_sensitive = args.get("case_sensitive", False)

        if not query:
            return "[ERROR] 'query' argument is required."
        if mode not in ("by_name", "by_content"):
            return "[ERROR] 'mode' must be 'by_name' or 'by_content'."

        if mode == "by_name":
            return self._search_by_name(query, case_sensitive)
        else:
            return self._search_by_content(query, case_sensitive)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _search_by_name(self, pattern: str, case_sensitive: bool) -> str:
        """Find files whose name matches a glob pattern."""
        matches = []
        for root, dirs, files in os.walk(self._workspace):
            # Prune skipped dirs in-place
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]

            for fname in files:
                if case_sensitive:
                    match = fnmatch.fnmatch(fname, pattern)
                else:
                    match = fnmatch.fnmatch(fname.lower(), pattern.lower())

                if match:
                    rel = os.path.relpath(os.path.join(root, fname), self._workspace)
                    matches.append(rel)
                    if len(matches) >= MAX_RESULTS:
                        break
            if len(matches) >= MAX_RESULTS:
                break

        if not matches:
            return f"[OK] No files found matching pattern: '{pattern}'"

        result = f"Found {len(matches)} file(s) matching '{pattern}':\n"
        result += "\n".join(f"  {m}" for m in matches)
        if len(matches) == MAX_RESULTS:
            result += f"\n  ... (results capped at {MAX_RESULTS})"
        return result

    def _search_by_content(self, text: str, case_sensitive: bool) -> str:
        """Find files containing the specified text."""
        hits = []  # list of (rel_path, line_number, line_content)

        search_text = text if case_sensitive else text.lower()

        for root, dirs, files in os.walk(self._workspace):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]

            for fname in files:
                ext = os.path.splitext(fname)[1].lower()
                if ext in SKIP_EXTENSIONS:
                    continue

                fpath = os.path.join(root, fname)
                rel = os.path.relpath(fpath, self._workspace)

                try:
                    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                        for lineno, line in enumerate(f, 1):
                            hay = line if case_sensitive else line.lower()
                            if search_text in hay:
                                hits.append((rel, lineno, line.rstrip()))
                                if len(hits) >= MAX_RESULTS:
                                    break
                except Exception:
                    continue

                if len(hits) >= MAX_RESULTS:
                    break

        if not hits:
            return f"[OK] No matches found for: '{text}'"

        lines = [f"Found {len(hits)} match(es) for '{text}':\n"]
        for rel_path, lineno, content in hits:
            lines.append(f"  {rel_path}:{lineno}  →  {content}")

        if len(hits) == MAX_RESULTS:
            lines.append(f"\n  ... (results capped at {MAX_RESULTS})")

        return "\n".join(lines)
