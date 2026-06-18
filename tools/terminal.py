"""
tools/terminal.py — Run terminal commands inside the workspace.
"""

import os
import subprocess
import shlex
import sys
from .registry import Tool

# Default timeout in seconds
DEFAULT_TIMEOUT = 30

# Dangerous command prefixes / substrings to block
BLOCKED_PATTERNS = [
    "rm -rf",
    "rm -fr",
    "rmdir /s",
    "del /f /s",
    "del /q /s",
    "format ",
    "mkfs",
    "shutdown",
    "reboot",
    "halt",
    "poweroff",
    ":(){ :|:& };:",  # fork bomb
    "dd if=",
    "> /dev/",
    "chmod 777 /",
    "chown -r root",
    "sudo rm",
    "sudo dd",
]


class TerminalTool(Tool):
    """Run a shell command in the workspace directory."""

    def __init__(self, workspace_dir: str) -> None:
        self._workspace = os.path.abspath(workspace_dir)

    @property
    def name(self) -> str:
        return "run_terminal"

    @property
    def description(self) -> str:
        return (
            "Run a shell command in the workspace directory. "
            "Returns stdout and stderr. "
            "Use for: npm/pip installs, running scripts, git commands, build commands. "
            f"Timeout: {DEFAULT_TIMEOUT}s."
        )

    @property
    def parameters(self) -> dict:
        return {
            "command": {
                "type": "string",
                "description": "The shell command to run (e.g. 'npm install', 'python app.py', 'git status').",
            },
            "timeout": {
                "type": "integer",
                "description": f"Optional timeout in seconds. Default: {DEFAULT_TIMEOUT}.",
            },
        }

    def execute(self, args: dict) -> str:
        command = args.get("command", "").strip()
        timeout = args.get("timeout", DEFAULT_TIMEOUT)

        if not command:
            return "[ERROR] 'command' argument is required."

        try:
            timeout = int(timeout)
        except (TypeError, ValueError):
            timeout = DEFAULT_TIMEOUT

        # Safety check
        blocked = self._check_blocked(command)
        if blocked:
            return f"[BLOCKED] Command refused — matches blocked pattern: '{blocked}'. This command is not allowed."

        # Make sure the workspace exists before running commands in it
        os.makedirs(self._workspace, exist_ok=True)

        try:
            result = subprocess.run(
                command,
                shell=True,
                cwd=self._workspace,
                capture_output=True,
                text=True,
                timeout=timeout,
                encoding="utf-8",
                errors="replace",
            )

            output_parts = []
            if result.stdout.strip():
                output_parts.append(f"[STDOUT]\n{result.stdout.strip()}")
            if result.stderr.strip():
                output_parts.append(f"[STDERR]\n{result.stderr.strip()}")

            exit_info = f"[EXIT CODE: {result.returncode}]"

            if not output_parts:
                return f"{exit_info}\n(no output)"

            return exit_info + "\n" + "\n".join(output_parts)

        except subprocess.TimeoutExpired:
            return (
                f"[ERROR] Command timed out after {timeout}s. "
                "The process was killed. Try a longer timeout or run a shorter command."
            )
        except Exception as e:
            return f"[ERROR] Failed to run command: {e}"

    def _check_blocked(self, command: str) -> str | None:
        """
        Check if the command contains any blocked pattern.
        Returns the matched pattern string if blocked, None if safe.
        """
        command_lower = command.lower()
        for pattern in BLOCKED_PATTERNS:
            if pattern.lower() in command_lower:
                return pattern
        return None
