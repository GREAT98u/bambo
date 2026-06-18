"""
tools/delete_file.py — Delete a file from the workspace.
"""

import os
from .registry import Tool


class DeleteFileTool(Tool):
    """Delete a file from the workspace directory."""

    def __init__(self, workspace_dir: str) -> None:
        self._workspace = os.path.abspath(workspace_dir)

    @property
    def name(self) -> str:
        return "delete_file"

    @property
    def description(self) -> str:
        return (
            "Delete a file from the workspace. "
            "Use this when the user asks to delete, remove, or trash a file. "
            "The path is relative to the workspace root."
        )

    @property
    def parameters(self) -> dict:
        return {
            "path": {
                "type": "string",
                "description": "Path to the file to delete, relative to workspace root.",
            }
        }

    def execute(self, args: dict) -> str:
        path = args.get("path", "").strip()
        if not path:
            return "[ERROR] 'path' argument is required."

        abs_path = os.path.normpath(os.path.join(self._workspace, path))

        # Security: must stay within workspace
        if not abs_path.startswith(self._workspace):
            return f"[BLOCKED] Path '{path}' is outside the workspace. Access denied."

        if not os.path.exists(abs_path):
            return f"[ERROR] File not found: '{path}'"

        if os.path.isdir(abs_path):
            return (
                f"[ERROR] '{path}' is a directory, not a file. "
                "Use run_terminal with 'rmdir' to remove directories."
            )

        try:
            os.remove(abs_path)
            return f"[OK] Deleted: '{path}'"
        except PermissionError:
            return f"[ERROR] Permission denied when deleting '{path}'."
        except Exception as e:
            return f"[ERROR] Could not delete '{path}': {e}"
