"""
tools/append_file.py — Append content to an existing file in the workspace.

Used for chunked writing: the model writes a large file in parts by calling
write_file for the first chunk, then append_file for each subsequent chunk.
This allows building files of any size within the model's output token limit.
"""

import os
from .registry import Tool


class AppendFileTool(Tool):
    """Appends content to the end of an existing file without overwriting it."""

    def __init__(self, workspace_dir: str) -> None:
        self._workspace = os.path.abspath(workspace_dir)

    @property
    def name(self) -> str:
        return "append_file"

    @property
    def description(self) -> str:
        return (
            "Append content to the END of an existing file. "
            "Use this for chunked writing: call write_file for the first chunk, "
            "then append_file for each additional chunk. "
            "Creates the file if it doesn't exist yet."
        )

    @property
    def parameters(self) -> dict:
        return {
            "path": {
                "type": "string",
                "description": "Path to the file, relative to the workspace root.",
            },
            "content": {
                "type": "string",
                "description": "Content to append at the end of the file.",
            },
        }

    def execute(self, args: dict) -> str:
        path = args.get("path", "").strip()
        content = args.get("content", "")

        if not path:
            return "[ERROR] 'path' argument is required."

        abs_path = self._resolve(path)
        if abs_path is None:
            return f"[ERROR] Path '{path}' is outside the workspace."

        # Create parent directories if they don't exist
        parent = os.path.dirname(abs_path)
        try:
            os.makedirs(parent, exist_ok=True)
        except Exception as e:
            return f"[ERROR] Could not create directory '{parent}': {e}"

        try:
            with open(abs_path, "a", encoding="utf-8") as f:
                f.write(content)
        except Exception as e:
            return f"[ERROR] Could not append to file: {e}"

        # Report the new total size
        try:
            total_lines = open(abs_path, encoding="utf-8").read().count("\n")
            total_bytes = os.path.getsize(abs_path)
            return f"[OK] Appended to {path} (now {total_lines} lines, {total_bytes} bytes)"
        except Exception:
            return f"[OK] Appended to {path}"

    def _resolve(self, relative_path: str) -> str | None:
        abs_path = os.path.normpath(os.path.join(self._workspace, relative_path))
        if abs_path == self._workspace or abs_path.startswith(self._workspace + os.sep):
            return abs_path
        return None
