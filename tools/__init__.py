"""
tools/__init__.py — Exports all tools for easy importing.
"""

from .registry import ToolRegistry, Tool
from .read_file import ReadFileTool
from .write_file import WriteFileTool
from .append_file import AppendFileTool
from .edit_file import EditFileTool
from .delete_file import DeleteFileTool
from .list_directory import ListDirectoryTool
from .search_files import SearchFilesTool
from .terminal import TerminalTool
from .project_context import ProjectContextTool


def build_registry(workspace_dir: str) -> ToolRegistry:
    """
    Create and return a fully populated ToolRegistry.

    Args:
        workspace_dir: Absolute path to the workspace root directory.

    Returns:
        A ToolRegistry with all tools registered.
    """
    registry = ToolRegistry()
    registry.register(ProjectContextTool(workspace_dir))   # First — gives project overview
    registry.register(ReadFileTool(workspace_dir))
    registry.register(WriteFileTool(workspace_dir))
    registry.register(AppendFileTool(workspace_dir))        # Chunked writing partner
    registry.register(EditFileTool(workspace_dir))
    registry.register(DeleteFileTool(workspace_dir))        # File deletion
    registry.register(ListDirectoryTool(workspace_dir))
    registry.register(SearchFilesTool(workspace_dir))
    registry.register(TerminalTool(workspace_dir))
    return registry


__all__ = [
    "ToolRegistry",
    "Tool",
    "ProjectContextTool",
    "ReadFileTool",
    "WriteFileTool",
    "AppendFileTool",
    "EditFileTool",
    "DeleteFileTool",
    "ListDirectoryTool",
    "SearchFilesTool",
    "TerminalTool",
    "build_registry",
]
