"""
tools/registry.py — Tool base class and registry.

Defines the Tool contract and a ToolRegistry that:
  - Stores all registered tools
  - Provides lookup by name
  - Generates the tool list string injected into the system prompt
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class Tool(ABC):
    """
    Abstract base class for all agent tools.

    Subclasses must define:
      - name (str): Unique tool identifier used in JSON tool calls
      - description (str): Human-readable description for the system prompt
      - parameters (dict): JSON Schema describing the args the tool accepts
      - execute(args: dict) -> str: The actual tool logic
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique tool name used in {"tool": "<name>", "args": {...}}"""
        ...

    @property
    @abstractmethod
    def description(self) -> str:
        """One-line description shown in the system prompt."""
        ...

    @property
    @abstractmethod
    def parameters(self) -> dict:
        """
        JSON Schema for the args dict, e.g.:
        {
            "path": {"type": "string", "description": "Relative file path"},
        }
        """
        ...

    @abstractmethod
    def execute(self, args: dict) -> str:
        """
        Execute the tool with the given arguments.

        Args:
            args: Dict matching the parameters schema.

        Returns:
            A string result that will be sent back to the model.
        """
        ...

    def to_prompt_entry(self) -> str:
        """Render this tool as a prompt-friendly string entry."""
        params_str = ", ".join(
            f"{k} ({v.get('type', 'string')}): {v.get('description', '')}"
            for k, v in self.parameters.items()
        )
        return f"- **{self.name}**: {self.description}\n  Args: {params_str}"


class ToolRegistry:
    """
    Central registry for all agent tools.

    Usage:
        registry = ToolRegistry()
        registry.register(MyTool())
        result = registry.execute("my_tool", {"arg": "value"})
    """

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        """Register a tool instance."""
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        """Look up a tool by name. Returns None if not found."""
        return self._tools.get(name)

    def execute(self, name: str, args: dict) -> str:
        """
        Look up and execute a tool.

        Returns:
            The tool's string output, or an error message if not found.
        """
        tool = self.get(name)
        if tool is None:
            available = ", ".join(self._tools.keys())
            return f"[ERROR] Unknown tool '{name}'. Available: {available}"
        try:
            return tool.execute(args)
        except Exception as e:
            return f"[ERROR] Tool '{name}' failed: {e}"

    def list_tools(self) -> list[dict]:
        """Return all tools as a list of dicts (for serialization)."""
        return [
            {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            }
            for t in self._tools.values()
        ]

    def to_prompt_string(self) -> str:
        """
        Render all tools as a formatted string for injection into the system prompt.
        """
        lines = []
        for tool in self._tools.values():
            lines.append(tool.to_prompt_entry())
        return "\n".join(lines)

    def __len__(self) -> int:
        return len(self._tools)

    def __contains__(self, name: str) -> bool:
        return name in self._tools
