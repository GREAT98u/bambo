"""
tools/edit_file.py — Edit an existing file in the workspace.

Supports five modes:
  - replace:       Find old_text and replace it with content (exact match)
  - replace_lines: Replace a range of line numbers with content (no text matching needed)
  - replace_fuzzy: Find old_text ignoring leading/trailing whitespace per line
  - append:        Add content to the end of the file
  - insert:        Insert content before a specific line number
"""

import os
from .registry import Tool


class EditFileTool(Tool):
    """Edit an existing file using replace, append, or insert operations."""

    def __init__(self, workspace_dir: str) -> None:
        self._workspace = os.path.abspath(workspace_dir)

    @property
    def name(self) -> str:
        return "edit_file"

    @property
    def description(self) -> str:
        return (
            "Modify an existing file. Modes: "
            "'replace' (exact text match and replace — fails if whitespace differs), "
            "'replace_lines' (replace line numbers start_line..end_line with content — WHITESPACE SAFE, preferred for HTML/CSS), "
            "'replace_fuzzy' (match text ignoring leading/trailing whitespace per line — good fallback when replace fails), "
            "'append' (add to end of file), "
            "'insert' (insert before a line number)."
        )

    @property
    def parameters(self) -> dict:
        return {
            "path": {
                "type": "string",
                "description": "Path to the file, relative to the workspace root.",
            },
            "mode": {
                "type": "string",
                "description": "One of: 'replace', 'replace_lines', 'replace_fuzzy', 'append', 'insert'.",
            },
            "content": {
                "type": "string",
                "description": "The new content to write or the replacement text.",
            },
            "old_text": {
                "type": "string",
                "description": "(replace / replace_fuzzy mode) The text to find and replace.",
            },
            "start_line": {
                "type": "integer",
                "description": "(replace_lines mode) First line to replace (1-indexed, inclusive).",
            },
            "end_line": {
                "type": "integer",
                "description": "(replace_lines mode) Last line to replace (1-indexed, inclusive).",
            },
            "line_number": {
                "type": "integer",
                "description": "(insert mode) Insert content BEFORE this 1-indexed line number.",
            },
        }

    def execute(self, args: dict) -> str:
        path = args.get("path", "").strip()
        mode = args.get("mode", "").strip().lower()
        content = args.get("content", "")

        if not path:
            return "[ERROR] 'path' argument is required."
        if mode not in ("replace", "replace_lines", "replace_fuzzy", "append", "insert"):
            return "[ERROR] 'mode' must be one of: replace, replace_lines, replace_fuzzy, append, insert."

        abs_path = self._resolve(path)
        if abs_path is None:
            return f"[ERROR] Path '{path}' is outside the workspace."

        if not os.path.exists(abs_path):
            return f"[ERROR] File not found: {path}. Use write_file to create new files."

        if not os.path.isfile(abs_path):
            return f"[ERROR] '{path}' is a directory."

        try:
            with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
                original = f.read()
        except Exception as e:
            return f"[ERROR] Could not read file: {e}"

        if mode == "replace":
            old_text = args.get("old_text", "")
            if not old_text:
                return "[ERROR] 'old_text' is required for replace mode."
            if old_text not in original:
                return (
                    f"[ERROR] Text not found in '{path}' (exact match failed — whitespace mismatch?).\n"
                    "Try mode='replace_lines' with start_line and end_line instead — it replaces by line number, no text matching needed.\n"
                    "Or use mode='replace_fuzzy' which ignores leading/trailing whitespace per line."
                )
            updated = original.replace(old_text, content, 1)

        elif mode == "replace_lines":
            start_line = args.get("start_line")
            end_line = args.get("end_line")
            if start_line is None or end_line is None:
                return "[ERROR] 'start_line' and 'end_line' are required for replace_lines mode."
            try:
                start_line = int(start_line)
                end_line = int(end_line)
            except (TypeError, ValueError):
                return "[ERROR] 'start_line' and 'end_line' must be integers."

            lines = original.splitlines(keepends=True)
            total = len(lines)

            if start_line < 1 or start_line > total:
                return f"[ERROR] start_line={start_line} is out of range (file has {total} lines)."
            if end_line < start_line or end_line > total:
                return f"[ERROR] end_line={end_line} is out of range (must be >= start_line and <= {total})."

            # Ensure replacement ends with a newline
            replacement = content if content.endswith("\n") else content + "\n"
            updated_lines = lines[:start_line - 1] + [replacement] + lines[end_line:]
            updated = "".join(updated_lines)
            mode_label = f"replace_lines {start_line}–{end_line}"

        elif mode == "replace_fuzzy":
            old_text = args.get("old_text", "")
            if not old_text:
                return "[ERROR] 'old_text' is required for replace_fuzzy mode."

            # Normalize: strip leading/trailing whitespace from each line for matching
            def _normalize(text: str) -> str:
                return "\n".join(line.strip() for line in text.splitlines())

            norm_original = _normalize(original)
            norm_query = _normalize(old_text)

            if norm_query not in norm_original:
                return (
                    f"[ERROR] Text not found in '{path}' even with fuzzy (whitespace-insensitive) matching.\n"
                    "Use read_file to see the exact content, then try replace_lines with the correct line numbers."
                )

            # Find the actual character positions in the original
            idx = norm_original.index(norm_query)
            # Map normalized index back to original by counting characters
            # Simple approach: find line range in normalized text, apply to original lines
            norm_before = norm_original[:idx]
            start_line_idx = norm_before.count("\n")
            norm_lines_count = norm_query.count("\n") + 1

            orig_lines = original.splitlines(keepends=True)
            end_line_idx = start_line_idx + norm_lines_count

            replacement = content if content.endswith("\n") else content + "\n"
            updated_lines = orig_lines[:start_line_idx] + [replacement] + orig_lines[end_line_idx:]
            updated = "".join(updated_lines)

        elif mode == "append":
            if original and not original.endswith("\n"):
                updated = original + "\n" + content
            else:
                updated = original + content

        elif mode == "insert":
            line_number = args.get("line_number")
            if line_number is None:
                return "[ERROR] 'line_number' is required for insert mode."
            try:
                line_number = int(line_number)
            except (TypeError, ValueError):
                return "[ERROR] 'line_number' must be an integer."

            lines = original.splitlines(keepends=True)
            if line_number < 1:
                line_number = 1
            if line_number > len(lines) + 1:
                line_number = len(lines) + 1

            insert_content = content if content.endswith("\n") else content + "\n"
            lines.insert(line_number - 1, insert_content)
            updated = "".join(lines)

        try:
            with open(abs_path, "w", encoding="utf-8") as f:
                f.write(updated)
        except Exception as e:
            return f"[ERROR] Could not write file: {e}"

        return f"[OK] Edited '{path}' (mode={mode})."

    def _resolve(self, relative_path: str) -> str | None:
        abs_path = os.path.normpath(os.path.join(self._workspace, relative_path))
        if abs_path == self._workspace or abs_path.startswith(self._workspace + os.sep):
            return abs_path
        return None
