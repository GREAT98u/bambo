"""
tools/write_file.py — Create or overwrite a file in the workspace.
"""

import os
from .registry import Tool


class WriteFileTool(Tool):
    """Creates or overwrites a file with the given content."""

    def __init__(self, workspace_dir: str) -> None:
        self._workspace = os.path.abspath(workspace_dir)

    @property
    def name(self) -> str:
        return "write_file"

    @property
    def description(self) -> str:
        return (
            "Create a new file or completely overwrite an existing file. "
            "Parent directories are created automatically."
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
                "description": "The full content to write to the file.",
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
            with open(abs_path, "w", encoding="utf-8") as f:
                f.write(content)
        except Exception as e:
            return f"[ERROR] Could not write file: {e}"

        line_count = content.count("\n") + (1 if content and not content.endswith("\n") else 0)
        return f"[OK] Written: {path} ({line_count} lines, {len(content.encode())} bytes)"

    def _resolve(self, relative_path: str) -> str | None:
        abs_path = os.path.normpath(os.path.join(self._workspace, relative_path))
        if abs_path == self._workspace or abs_path.startswith(self._workspace + os.sep):
            return abs_path
        return None
