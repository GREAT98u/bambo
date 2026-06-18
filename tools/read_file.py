"""
tools/read_file.py — Read a file from the workspace.
"""

import os
from .registry import Tool

# Maximum file size to read (1 MB)
MAX_FILE_SIZE = 1 * 1024 * 1024  # bytes


class ReadFileTool(Tool):
    """Reads the contents of a file in the workspace."""

    def __init__(self, workspace_dir: str) -> None:
        self._workspace = os.path.abspath(workspace_dir)
        # Also allow access to the agent root (parent of workspace)
        self._agent_root = os.path.dirname(self._workspace)

    @property
    def name(self) -> str:
        return "read_file"

    @property
    def description(self) -> str:
        return (
            "Read the full contents of a file. Returns text with line numbers. "
            "Paths are relative to workspace. Use '../filename' to access files "
            "in the agent directory (e.g. '../agent.md')."
        )

    @property
    def parameters(self) -> dict:
        return {
            "path": {
                "type": "string",
                "description": (
                    "Path to the file, relative to workspace root. "
                    "Use '../filename' for files in the parent agent directory."
                ),
            }
        }

    def execute(self, args: dict) -> str:
        path = args.get("path", "").strip()
        if not path:
            return "[ERROR] 'path' argument is required."

        abs_path = self._resolve(path)
        if abs_path is None:
            return f"[ERROR] Path '{path}' is outside the workspace. Only workspace files are accessible."

        if not os.path.exists(abs_path):
            return f"[ERROR] File not found: {path}"

        if not os.path.isfile(abs_path):
            return f"[ERROR] '{path}' is a directory, not a file. Use list_directory instead."

        size = os.path.getsize(abs_path)
        if size > MAX_FILE_SIZE:
            return (
                f"[ERROR] File '{path}' is too large ({size // 1024} KB). "
                f"Max allowed: {MAX_FILE_SIZE // 1024} KB."
            )

        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except Exception as e:
            return f"[ERROR] Could not read file: {e}"

        # Return with line numbers for easier reference when editing
        numbered = "".join(f"{i+1:4d} | {line}" for i, line in enumerate(lines))
        return f"File: {path} ({len(lines)} lines)\n\n{numbered}"

    def _resolve(self, relative_path: str) -> str | None:
        """
        Resolve a relative path.
        Allowed roots: workspace dir OR agent root (one level up, for reading agent.md etc.)
        Returns None if the resolved path escapes both allowed roots.
        """
        abs_path = os.path.normpath(os.path.join(self._workspace, relative_path))
        # Allow workspace root and anything under it
        if abs_path == self._workspace or abs_path.startswith(self._workspace + os.sep):
            return abs_path
        # Allow one level up (the agent root directory) — read-only context
        if abs_path == self._agent_root or abs_path.startswith(self._agent_root + os.sep):
            return abs_path
        return None
