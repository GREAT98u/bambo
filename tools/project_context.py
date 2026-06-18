"""
tools/project_context.py — Auto-generate a compact project overview.

This tool gives the model a full picture of the codebase in one call:
  - File tree
  - Project type detection (Python / Node / React / Rust / Go / etc.)
  - Entry points
  - Key config file contents (package.json, requirements.txt, etc.)

The model should call this at the start of any task involving an
unfamiliar codebase, before reading individual files.
"""

import os
import json
from .registry import Tool

MAX_CONFIG_SIZE = 4000  # characters to read from config files
SKIP_DIRS = {
    "__pycache__", ".git", "node_modules", ".venv", "venv",
    "env", ".env", "dist", "build", ".idea", ".vscode",
    ".next", ".nuxt", "coverage", ".pytest_cache",
}

# Project type signatures: (marker files) → (type label, entry points)
PROJECT_SIGNATURES = [
    (["package.json"],                    "Node.js",   ["index.js", "src/index.js", "app.js", "server.js"]),
    (["package.json", "src/App.tsx"],     "React/TS",  ["src/index.tsx", "src/App.tsx", "src/main.tsx"]),
    (["package.json", "src/App.jsx"],     "React/JS",  ["src/index.jsx", "src/App.jsx", "src/main.jsx"]),
    (["package.json", "next.config.js"],  "Next.js",   ["pages/index.js", "app/page.tsx", "pages/_app.js"]),
    (["package.json", "vite.config.ts"],  "Vite",      ["src/main.ts", "src/main.tsx", "index.html"]),
    (["pyproject.toml"],                  "Python",    ["main.py", "app.py", "src/main.py", "__main__.py"]),
    (["requirements.txt"],                "Python",    ["main.py", "app.py", "manage.py", "run.py"]),
    (["manage.py"],                       "Django",    ["manage.py", "settings.py"]),
    (["Cargo.toml"],                      "Rust",      ["src/main.rs", "src/lib.rs"]),
    (["go.mod"],                          "Go",        ["main.go", "cmd/main.go"]),
    (["Gemfile"],                         "Ruby",      ["app.rb", "config.ru", "Rakefile"]),
    (["pom.xml"],                         "Java/Maven",["src/main/java"]),
    (["composer.json"],                   "PHP",       ["index.php", "public/index.php"]),
]

# Config files whose contents are worth showing to the model
CONFIG_FILES = [
    "package.json", "pyproject.toml", "requirements.txt",
    "Cargo.toml", "go.mod", "tsconfig.json", "next.config.js",
    "vite.config.ts", "vite.config.js", ".env.example",
    "Makefile", "docker-compose.yml",
]


class ProjectContextTool(Tool):
    """
    Auto-generate a compact project overview: type, file tree, entry points,
    and key config file contents. Use this before starting any multi-file task.
    """

    def __init__(self, workspace_dir: str) -> None:
        self._workspace = os.path.abspath(workspace_dir)

    @property
    def name(self) -> str:
        return "get_project_context"

    @property
    def description(self) -> str:
        return (
            "Generate a full project overview: file tree, project type, entry points, "
            "and key config files. Call this FIRST when working on an unfamiliar codebase "
            "or any multi-file task."
        )

    @property
    def parameters(self) -> dict:
        return {}  # No parameters needed — always scans the workspace

    def execute(self, args: dict) -> str:
        sections = []

        # ── 1. File tree ──────────────────────────────────────────────────
        tree_lines = ["FILE TREE:"]
        self._build_tree(self._workspace, tree_lines, prefix="", depth=0, max_depth=4)
        sections.append("\n".join(tree_lines))

        # ── 2. Detect project type ────────────────────────────────────────
        project_type, entry_points = self._detect_type()
        sections.append(f"PROJECT TYPE: {project_type}")

        # ── 3. Entry points ───────────────────────────────────────────────
        found_entries = []
        for ep in entry_points:
            if os.path.exists(os.path.join(self._workspace, ep)):
                found_entries.append(ep)
        if found_entries:
            sections.append("ENTRY POINTS:\n" + "\n".join(f"  {e}" for e in found_entries))

        # ── 4. Key config files ───────────────────────────────────────────
        config_sections = []
        for fname in CONFIG_FILES:
            fpath = os.path.join(self._workspace, fname)
            if not os.path.exists(fpath):
                continue
            try:
                content = open(fpath, encoding="utf-8", errors="replace").read()
                if len(content) > MAX_CONFIG_SIZE:
                    content = content[:MAX_CONFIG_SIZE] + "\n... [truncated]"
                config_sections.append(f"--- {fname} ---\n{content.strip()}")
            except Exception:
                pass
        if config_sections:
            sections.append("KEY CONFIG FILES:\n" + "\n\n".join(config_sections))

        # ── 5. Hint ───────────────────────────────────────────────────────
        sections.append(
            "NEXT STEPS: Read entry point files first, then follow imports to "
            "understand the code structure before making changes."
        )

        return "\n\n".join(sections)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _detect_type(self) -> tuple[str, list[str]]:
        """Return (project_type_label, likely_entry_points)."""
        files_present = set()
        for root, dirs, files in os.walk(self._workspace):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in files:
                rel = os.path.relpath(os.path.join(root, f), self._workspace)
                files_present.add(rel.replace("\\", "/"))
            # Only check 2 levels deep for signature detection
            depth = root.replace(self._workspace, "").count(os.sep)
            if depth >= 2:
                dirs[:] = []

        for markers, label, entries in PROJECT_SIGNATURES:
            if all(m in files_present for m in markers):
                return label, entries

        return "Unknown", ["main.py", "index.js", "main.go", "main.rs"]

    def _build_tree(
        self,
        directory: str,
        lines: list,
        prefix: str,
        depth: int,
        max_depth: int,
    ) -> None:
        if depth >= max_depth:
            return
        try:
            entries = sorted(os.listdir(directory))
        except PermissionError:
            return

        dirs  = [e for e in entries if os.path.isdir(os.path.join(directory, e)) and e not in SKIP_DIRS]
        files = [e for e in entries if os.path.isfile(os.path.join(directory, e))]
        all_entries = dirs + files

        for i, entry in enumerate(all_entries):
            is_last = i == len(all_entries) - 1
            connector = "└── " if is_last else "├── "
            child_prefix = prefix + ("    " if is_last else "│   ")
            full_path = os.path.join(directory, entry)

            if os.path.isdir(full_path):
                lines.append(f"{prefix}{connector}{entry}/")
                self._build_tree(full_path, lines, child_prefix, depth + 1, max_depth)
            else:
                size = os.path.getsize(full_path)
                lines.append(f"{prefix}{connector}{entry}  ({self._fmt(size)})")

    @staticmethod
    def _fmt(size: int) -> str:
        if size < 1024:
            return f"{size}B"
        elif size < 1024 * 1024:
            return f"{size // 1024}KB"
        return f"{size // (1024*1024)}MB"
