"""
tools/list_directory.py — List files and directories in the workspace.
"""

import os
from .registry import Tool

# Maximum depth for recursive listing
MAX_DEPTH = 5

# Directories to always skip
SKIP_DIRS = {
    "__pycache__", ".git", "node_modules", ".venv", "venv",
    "env", ".env", "dist", "build", ".idea", ".vscode",
}


class ListDirectoryTool(Tool):
    """List the contents of a directory as a tree."""

    def __init__(self, workspace_dir: str) -> None:
        self._workspace = os.path.abspath(workspace_dir)

    @property
    def name(self) -> str:
        return "list_directory"

    @property
    def description(self) -> str:
        return (
            "List files and folders in the workspace as a tree. "
            "Useful for understanding project structure before making changes."
        )

    @property
    def parameters(self) -> dict:
        return {
            "path": {
                "type": "string",
                "description": (
                    "Directory path relative to the workspace root. "
                    "Use '.' or leave empty to list the workspace root."
                ),
            },
            "depth": {
                "type": "integer",
                "description": f"How many levels deep to recurse. Default 3, max {MAX_DEPTH}.",
            },
        }

    def execute(self, args: dict) -> str:
        rel_path = args.get("path", ".").strip() or "."
        depth = args.get("depth", 3)

        try:
            depth = min(int(depth), MAX_DEPTH)
        except (TypeError, ValueError):
            depth = 3

        abs_path = self._resolve(rel_path)
        if abs_path is None:
            return f"[ERROR] Path '{rel_path}' is outside the workspace."

        if not os.path.exists(abs_path):
            return f"[ERROR] Directory not found: {rel_path}"

        if not os.path.isdir(abs_path):
            return f"[ERROR] '{rel_path}' is a file, not a directory. Use read_file instead."

        lines = [f"📁 {rel_path}/"]
        self._walk(abs_path, lines, prefix="", current_depth=0, max_depth=depth)

        if len(lines) == 1:
            lines.append("  (empty directory)")

        return "\n".join(lines)

    def _walk(
        self,
        directory: str,
        lines: list,
        prefix: str,
        current_depth: int,
        max_depth: int,
    ) -> None:
        if current_depth >= max_depth:
            return

        try:
            entries = sorted(os.listdir(directory))
        except PermissionError:
            lines.append(f"{prefix}  [permission denied]")
            return

        # Dirs first, then files
        dirs = [e for e in entries if os.path.isdir(os.path.join(directory, e)) and e not in SKIP_DIRS]
        files = [e for e in entries if os.path.isfile(os.path.join(directory, e))]

        all_entries = dirs + files
        for i, entry in enumerate(all_entries):
            is_last = i == len(all_entries) - 1
            connector = "└── " if is_last else "├── "
            child_prefix = prefix + ("    " if is_last else "│   ")
            full_path = os.path.join(directory, entry)

            if os.path.isdir(full_path):
                lines.append(f"{prefix}{connector}📁 {entry}/")
                self._walk(full_path, lines, child_prefix, current_depth + 1, max_depth)
            else:
                size = os.path.getsize(full_path)
                size_str = self._fmt_size(size)
                lines.append(f"{prefix}{connector}📄 {entry} ({size_str})")

    @staticmethod
    def _fmt_size(size: int) -> str:
        if size < 1024:
            return f"{size} B"
        elif size < 1024 * 1024:
            return f"{size // 1024} KB"
        else:
            return f"{size // (1024 * 1024)} MB"

    def _resolve(self, relative_path: str) -> str | None:
        abs_path = os.path.normpath(os.path.join(self._workspace, relative_path))
        # Allow workspace root itself
        if abs_path == self._workspace or abs_path.startswith(self._workspace + os.sep):
            return abs_path
        return None
