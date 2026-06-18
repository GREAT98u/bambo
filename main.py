"""
main.py — Bambo Agent Entry Point

Interactive CLI loop that:
  1. Accepts user requests
  2. Calls Qwen2.5-Coder via Ollama
  3. Parses tool calls from model output
  4. Executes tools and feeds results back to the model
  5. Repeats until the model signals it's done

Usage:
    python main.py
    python main.py --workspace ./my_project
"""

import argparse
import itertools
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

# --------------------------------------------------------------------------- #
#  Bootstrap: make sure we can import from the agent package                  #
# --------------------------------------------------------------------------- #
AGENT_ROOT = Path(__file__).parent.resolve()
sys.path.insert(0, str(AGENT_ROOT))

# Force UTF-8 output on Windows (avoids cp1252 UnicodeEncodeError)
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass

from llm import chat, stream_response, check_connection
from tools import build_registry

# --------------------------------------------------------------------------- #
#  Constants                                                                   #
# --------------------------------------------------------------------------- #
# Default workspace = wherever the user invokes the command from (like Claude Code)
DEFAULT_WORKSPACE = Path.cwd()
SYSTEM_PROMPT_PATH = AGENT_ROOT / "prompts" / "system_prompt.txt"
MAX_ITERATIONS = 20             # Guard against infinite loops

# Context window budget — must match num_ctx in llm.py
# Qwen2.5-Coder 7B with num_ctx=16384:
#   14000 tokens for system prompt + history
#   ~2000 tokens reserved for model response generation
CONTEXT_TOKEN_BUDGET = 14000
TOOL_RESULT_COMPRESS_AFTER = 6  # Compress tool results older than this many turns
MIN_RECENT_MESSAGES = 10        # Always keep at least this many recent messages verbatim

# ANSI colors -- enable VT100 on Windows, degrade gracefully if unavailable
try:
    import ctypes
    _kernel32 = ctypes.windll.kernel32
    _kernel32.SetConsoleMode(_kernel32.GetStdHandle(-11), 7)
    _ANSI = True
except Exception:
    _ANSI = False

RESET  = "\033[0m"  if _ANSI else ""
BOLD   = "\033[1m"  if _ANSI else ""
CYAN   = "\033[96m" if _ANSI else ""
GREEN  = "\033[92m" if _ANSI else ""
YELLOW = "\033[93m" if _ANSI else ""
RED    = "\033[91m" if _ANSI else ""
DIM    = "\033[2m"  if _ANSI else ""


# --------------------------------------------------------------------------- #
#  Helpers                                                                     #
# --------------------------------------------------------------------------- #

def load_system_prompt(tools_string: str) -> str:
    """Load system prompt from file and inject the tool list."""
    if SYSTEM_PROMPT_PATH.exists():
        template = SYSTEM_PROMPT_PATH.read_text(encoding="utf-8")
    else:
        template = _fallback_system_prompt()
    return template.replace("{TOOLS_PLACEHOLDER}", tools_string)


def _fallback_system_prompt() -> str:
    """Minimal inline system prompt if the file is missing."""
    return (
        "You are a local coding agent. When you need to use a tool, output ONLY:\n"
        '```json\n{"tool": "<name>", "args": {...}}\n```\n'
        "When done, output:\n"
        '```json\n{"done": true, "summary": "..."}\n```\n\n'
        "Available tools:\n{TOOLS_PLACEHOLDER}"
    )


def extract_json_block(text: str) -> dict | None:
    """
    Extract the first (or last) JSON object from a model response.

    Handles:
      - Bare JSON: {...}
      - Fenced JSON: ```json\n{...}\n```
      - JSON embedded in prose (tries multiple positions)
    """
    # 1. Try the entire text as JSON (ideal case)
    stripped = text.strip()
    if stripped.startswith("{"):
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            pass

    # 2. Try fenced code block
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced:
        try:
            return json.loads(fenced.group(1))
        except json.JSONDecodeError:
            pass

    # 3. Try LAST occurrence of {...} in the text (model may reason first then output JSON)
    all_braces = list(re.finditer(r"\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", text, re.DOTALL))
    for match in reversed(all_braces):
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            continue

    # 4. Greedy fallback — find outermost {...}
    brace_match = re.search(r"\{.*\}", text, re.DOTALL)
    if brace_match:
        try:
            return json.loads(brace_match.group(0))
        except json.JSONDecodeError:
            pass

    return None


# Pattern to detect a filename inside a first-line comment
# Handles: <!-- index2.html -->  /* styles2.css */  // app.js  # script.py
_COMMENT_FILENAME_RE = re.compile(
    r"""
    (?:
        <!--\s*([\w./\\-]+\.\w+)\s*-->          # HTML comment: <!-- file.html -->
      | /\*\s*([\w./\\-]+\.\w+)\s*\*/           # CSS/JS block: /* file.css */
      | //\s*([\w./\\-]+\.\w+)                  # JS line: // file.js
      | \#\s*([\w./\\-]+\.\w+)                  # Python/Shell: # file.py
    )
    """,
    re.VERBOSE,
)


def _extract_filename_from_comment(first_line: str) -> str | None:
    """
    Look for a filename embedded in the first line of a code block as a comment.

    Examples that are recognised:
      <!-- index2.html -->   →  index2.html
      /* styles2.css */      →  styles2.css
      // app2.js             →  app2.js
      # script2.py           →  script2.py
    """
    m = _COMMENT_FILENAME_RE.search(first_line.strip())
    if not m:
        return None
    # Return the first non-None capture group
    return next((g for g in m.groups() if g), None)


# Map common language tags to default filenames when no explicit filename given
_LANG_TO_FILENAME = {
    "html":       "index.html",
    "css":        "styles.css",
    "javascript": "app.js",
    "js":         "app.js",
    "typescript": "app.ts",
    "ts":         "app.ts",
    "python":     "script.py",
    "py":         "script.py",
    "json":       "data.json",
    "bash":       "run.sh",
    "sh":         "run.sh",
    "sql":        "query.sql",
    "jsx":        "App.jsx",
    "tsx":        "App.tsx",
}


def extract_code_blocks(text: str) -> list[tuple[str, str, bool]]:
    """
    Extract (filename, content, is_explicit) triples from markdown fenced code blocks.

    Filename resolution priority:
      1. Fence tag contains a dot  →  use as explicit filename  (```index2.html)
      2. First line is a comment with a filename  →  use as explicit filename
         (```html\\n<!-- index2.html --> ...)
      3. Fence tag is a known language name  →  map to default filename  (```html → index.html)
      4. Unknown / empty tag  →  skip

    is_explicit=True  →  filename came from the fence tag itself or a comment
    is_explicit=False →  fallback language-to-filename mapping was used
    """
    pattern = re.compile(r"```(\S*)\n(.*?)```", re.DOTALL)
    results = []
    for match in pattern.finditer(text):
        lang_or_file = match.group(1).strip()
        content = match.group(2).strip()
        if not content:
            continue

        # Priority 1: fence tag is already a filename (has a dot)
        if "." in lang_or_file:
            results.append((lang_or_file, content, True))
            continue

        # Priority 2: check first line for an embedded filename comment
        first_line = content.split("\n")[0]
        comment_filename = _extract_filename_from_comment(first_line)
        if comment_filename:
            results.append((comment_filename, content, True))
            continue

        # Priority 3: generic language tag → default filename mapping
        filename = _LANG_TO_FILENAME.get(lang_or_file.lower(), "")
        if not filename:
            continue  # Unknown language, skip
        results.append((filename, content, False))

    return results


# --------------------------------------------------------------------------- #
#  Context Management                                                          #
# --------------------------------------------------------------------------- #

def estimate_tokens(text: str) -> int:
    """Rough token estimate: ~4 characters per token (conservative for code)."""
    return max(1, len(text) // 4)


def _compress_tool_result(content: str) -> str:
    """
    Shrink an old tool result to a one-liner summary.
    Keeps the first meaningful line so the model still has a reference.
    """
    lines = content.strip().splitlines()
    if not lines:
        return content
    first = lines[0][:120]
    total = len(lines)
    return f"[Result summary: {first}{'...' if total > 1 else ''}  ({total} lines — use read_file if needed)]"


def build_messages(history: list, system_prompt: str) -> tuple:
    """
    Build the messages list for the next model call using a token budget.

    Strategy:
      1. Always include the full system prompt.
      2. Always keep the last MIN_RECENT_MESSAGES messages verbatim.
      3. Compress old tool results (role=user, starts with 'Result:')
         that fall outside the recency window.
      4. Walk backwards newest→oldest, adding messages until budget exhausted.

    Returns:
        (messages_list, used_tokens, total_budget)
    """
    system_tokens = estimate_tokens(system_prompt)
    available = CONTEXT_TOKEN_BUDGET - system_tokens

    selected: list = []
    used = 0

    for i, msg in enumerate(reversed(history)):
        age = i  # 0 = most recent message
        role = msg["role"]
        content = msg["content"]

        # Compress old tool results outside the recency window
        if (
            role == "user"
            and age >= MIN_RECENT_MESSAGES
            and content.startswith("Result:")
            and len(content) > 200
        ):
            content = _compress_tool_result(content)

        tok = estimate_tokens(content)

        if age < MIN_RECENT_MESSAGES:
            # Always include recent messages regardless of budget
            selected.append({"role": role, "content": content})
            used += tok
        elif used + tok <= available:
            selected.append({"role": role, "content": content})
            used += tok
        else:
            break  # Budget exhausted

    selected.reverse()
    messages = [{"role": "system", "content": system_prompt}] + selected
    total_used = system_tokens + used
    total_budget = CONTEXT_TOKEN_BUDGET + 900  # +900 = model response budget
    return messages, total_used, total_budget


def print_context_bar(used_tokens: int, total_budget: int) -> None:
    """Print a compact context usage indicator."""
    pct = min(100, int(used_tokens / total_budget * 100))
    bar_len = 20
    filled = int(bar_len * pct / 100)
    bar = "█" * filled + "░" * (bar_len - filled)
    color = GREEN if pct < 60 else (YELLOW if pct < 85 else RED)
    print(
        f"{DIM}  context {color}{bar}{RESET}{DIM} "
        f"{used_tokens:,}/{total_budget:,} tok ({pct}%)"
        f"{'  ⚠ near limit — type clear to reset' if pct >= 85 else ''}{RESET}"
    )



def print_banner(workspace: str) -> None:
    from datetime import datetime
    now = datetime.now().strftime("%Y-%m-%d  %H:%M:%S")

    w = 46
    print(f"\n{BOLD}{CYAN}  🎋 bambo{RESET}")
    print(f"{DIM}  {'─' * w}{RESET}")
    print(f"  {GREEN}●{RESET} {BOLD}New session{RESET}  {DIM}(fresh start, no memory of past runs){RESET}")
    print(f"  {DIM}Model    :{RESET}  {BOLD}Qwen2.5-Coder 7B{RESET}  {DIM}· Ollama{RESET}")
    print(f"  {DIM}Project  :{RESET}  {BOLD}{workspace}{RESET}")
    print(f"  {DIM}Started  :{RESET}  {DIM}{now}{RESET}")
    print(f"{DIM}  {'─' * w}{RESET}")
    print(f"  {DIM}exit / quit  → end session{RESET}")
    print(f"  {DIM}clear        → wipe conversation history{RESET}")
    print(f"  {DIM}help         → list available tools{RESET}")
    print(f"{DIM}  {'─' * w}{RESET}\n")


def print_tool_call(tool_name: str, args: dict) -> None:
    # Show a concise one-liner: tool name + the key arg (path, query, command)
    key_arg = (
        args.get("path")
        or args.get("command")
        or args.get("query")
        or args.get("mode", "")
    )
    key_display = f"  {DIM}{key_arg}{RESET}" if key_arg else ""
    print(f"{YELLOW}  ⚙  {BOLD}{tool_name}{RESET}{key_display}")


def print_tool_result(result: str) -> None:
    # Show first meaningful line of the result; full result goes to model
    first_line = result.strip().splitlines()[0] if result.strip() else result
    if len(first_line) > 120:
        first_line = first_line[:120] + "..."
    print(f"{GREEN}  ✓  {RESET}{DIM}{first_line}{RESET}")
    # If multi-line result, show how many more lines
    extra = result.strip().count("\n")
    if extra > 0:
        print(f"{DIM}     (+{extra} more lines){RESET}")


def print_agent_label() -> None:
    print(f"\n{BOLD}{CYAN}bambo:{RESET}")


def print_done(summary: str) -> None:
    print(f"\n{GREEN}{BOLD}✅ Done:{RESET} {summary}\n")


# --------------------------------------------------------------------------- #
#  Spinner — shown while the model is generating                              #
# --------------------------------------------------------------------------- #

class Spinner:
    """
    Background-thread spinner — braille dot-wave animation while the model
    is generating. Stays running until stop() is called.
    """
    # Braille dot-wave frames — smooth left-to-right pulse
    FRAMES = [
        "⣾", "⣽", "⣻", "⢿", "⡿", "⣟", "⣯", "⣷",
    ]
    LABELS = [
        "thinking", "reasoning", "working", "planning",
        "analyzing", "processing", "computing",
    ]

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, label: str = "thinking") -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run, args=(label.lower(),), daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=1.0)
        # Erase the spinner line
        sys.stdout.write("\r" + " " * 50 + "\r")
        sys.stdout.flush()

    def _run(self, label: str) -> None:
        for frame in itertools.cycle(self.FRAMES):
            if self._stop_event.is_set():
                break
            sys.stdout.write(f"\r  {CYAN}{frame}{RESET}  {DIM}{label}...{RESET}")
            sys.stdout.flush()
            time.sleep(0.08)


_spinner = Spinner()  # single global instance


# --------------------------------------------------------------------------- #
#  Workspace Snapshot — Aider-style pre-load of project files                 #
# --------------------------------------------------------------------------- #

# Directories and file patterns to always skip
_SKIP_DIRS  = {"__pycache__", ".git", "node_modules", ".venv", "venv", "env",
               ".env", "dist", "build", ".idea", ".vscode", "coverage"}
_SKIP_EXTS  = {".pyc", ".pyo", ".pyd", ".so", ".dll", ".exe", ".bin",
               ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".woff",
               ".woff2", ".ttf", ".eot", ".mp4", ".mp3", ".zip", ".tar",
               ".gz", ".lock", ".map"}
_SKIP_FILES = {".gitkeep", ".DS_Store", "Thumbs.db"}

# Size thresholds (bytes of raw file content)
_FULL_DUMP_LIMIT    = 24_000   # ≤ this: send every file in full
_OUTLINE_LIMIT      = 80_000   # ≤ this: send first 8 lines of each file
# Above _OUTLINE_LIMIT: skip snapshot — model uses read_file as needed

# Token budget we're willing to spend on the snapshot (out of 6500 total)
_SNAPSHOT_TOKEN_CAP = 1_800


def load_workspace_snapshot(workspace_dir: str) -> tuple[str, str]:
    """
    Build a snapshot of the workspace files to pre-load into model context.

    Returns:
        (snapshot_text, status_label)

        snapshot_text: formatted file contents (or "") if project is too large
        status_label:  human-readable summary for the banner, e.g. "3 files loaded"
    """
    if not workspace_dir or not os.path.isdir(workspace_dir):
        return "", ""

    # ── Collect candidate files ────────────────────────────────────────────
    file_entries: list[tuple[str, int]] = []   # (rel_path, size)
    for root, dirs, files in os.walk(workspace_dir):
        # Prune skipped directories in-place so os.walk doesn't descend
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
        for fname in sorted(files):
            if fname in _SKIP_FILES:
                continue
            ext = os.path.splitext(fname)[1].lower()
            if ext in _SKIP_EXTS:
                continue
            abs_path = os.path.join(root, fname)
            rel_path = os.path.relpath(abs_path, workspace_dir).replace("\\", "/")
            try:
                size = os.path.getsize(abs_path)
            except OSError:
                continue
            file_entries.append((rel_path, size))

    if not file_entries:
        return "", ""

    total_bytes = sum(size for _, size in file_entries)

    # ── Tier 1: full dump ─────────────────────────────────────────────────
    if total_bytes <= _FULL_DUMP_LIMIT:
        parts = ["[WORKSPACE FILES — full contents]\n"]
        tokens_used = 0
        loaded = 0
        for rel_path, _ in file_entries:
            abs_path = os.path.join(workspace_dir, rel_path)
            try:
                text = open(abs_path, encoding="utf-8", errors="replace").read()
            except OSError:
                continue
            entry = f"\n── {rel_path} ──\n{text}\n"
            tok = estimate_tokens(entry)
            if tokens_used + tok > _SNAPSHOT_TOKEN_CAP:
                parts.append(f"\n[...{len(file_entries) - loaded} more files omitted — token cap reached]")
                break
            parts.append(entry)
            tokens_used += tok
            loaded += 1
        return "".join(parts), f"{loaded}/{len(file_entries)} files loaded (full)"

    # ── Tier 2: outline only (first 8 lines per file) ────────────────────
    if total_bytes <= _OUTLINE_LIMIT:
        parts = ["[WORKSPACE OUTLINE — first 8 lines per file]\n"]
        tokens_used = 0
        loaded = 0
        for rel_path, _ in file_entries:
            abs_path = os.path.join(workspace_dir, rel_path)
            try:
                lines = open(abs_path, encoding="utf-8", errors="replace").readlines()
            except OSError:
                continue
            preview = "".join(lines[:8]).rstrip()
            more = f"  ... (+{len(lines)-8} more lines)" if len(lines) > 8 else ""
            entry = f"\n── {rel_path} ({len(lines)} lines) ──\n{preview}{more}\n"
            tok = estimate_tokens(entry)
            if tokens_used + tok > _SNAPSHOT_TOKEN_CAP:
                break
            parts.append(entry)
            tokens_used += tok
            loaded += 1
        return "".join(parts), f"{loaded}/{len(file_entries)} files (outline)"

    # ── Tier 3: too large — skip ──────────────────────────────────────────
    return "", f"project too large ({total_bytes // 1024}KB) — using read_file"


# --------------------------------------------------------------------------- #
#  Agent Loop                                                                  #
# --------------------------------------------------------------------------- #

def run_agent(user_message: str, history: list, system_prompt: str, registry) -> list:
    """
    Run one full agent turn for a single user message.

    Args:
        user_message: The user's request.
        history: Existing conversation messages (modified in-place).
        system_prompt: Full system prompt with tools injected.
        registry: ToolRegistry with all tools.

    Returns:
        Updated history list.
    """
    # Add the user turn
    history.append({"role": "user", "content": user_message})

    # Build context-aware message list (token-budget aware)
    messages, ctx_used, ctx_total = build_messages(history, system_prompt)

    print_agent_label()

    # Track which files the model has read this turn — used by the auto-write safety gate
    files_read_this_turn: set[str] = set()

    # Get workspace path from the registry's first file tool (for existence checks)
    _workspace_dir: str = ""
    for _t in registry._tools.values():
        if hasattr(_t, "_workspace"):
            _workspace_dir = _t._workspace
            break

    # ── Detect files mentioned in the user's message ──────────────────────────
    # If user names specific files, inject a first-turn directive to read ALL of
    # them before acting — this prevents the model from reading only one file
    # when the task involves multiple files (e.g. wiring frontend to backend).
    _CODE_EXTS = {
        ".py", ".js", ".ts", ".html", ".css", ".json", ".java", ".go",
        ".rb", ".php", ".rs", ".c", ".cpp", ".h", ".jsx", ".tsx",
        ".vue", ".svelte", ".yaml", ".yml", ".toml", ".sql", ".sh",
        ".md", ".txt", ".env", ".cfg", ".ini",
    }
    _file_pattern = re.compile(r'\b([\w./\\-]+\.\w+)\b')
    _mentioned = _file_pattern.findall(user_message)
    _mentioned_existing = [
        f for f in dict.fromkeys(_mentioned)  # deduplicate, preserve order
        if os.path.splitext(f)[1].lower() in _CODE_EXTS
        and (_workspace_dir and os.path.isfile(os.path.join(_workspace_dir, f)))
    ]

    # ── Load workspace snapshot — only for coding tasks ───────────────────────
    # Skip the filesystem scan entirely for conversational messages like
    # "hello" or "who are you?" — no delay, no misleading status line printed.
    _CODING_KEYWORDS = {
        "file", "code", "function", "class", "bug", "error", "fix", "create",
        "write", "edit", "run", "install", "build", "debug", "refactor", "add",
        "delete", "remove", "update", "change", "implement", "read", "open",
        "project", "folder", "import", "export", "test", "deploy", "route",
        "endpoint", "api", "database", "model", "component", "script", "module",
        "package", "server", "frontend", "backend", "html", "css", "javascript",
        "python", "typescript", "git", "npm", "pip",
    }
    _msg_words = set(user_message.lower().split())
    _is_coding_task = (
        bool(_mentioned_existing)                       # mentioned a real file
        or bool(_file_pattern.findall(user_message))    # any filename-like token
        or len(user_message.split()) > 8                # longer = likely a task
        or bool(_msg_words & _CODING_KEYWORDS)          # coding keyword present
    )

    if _is_coding_task:
        _snapshot_text, _snapshot_status = load_workspace_snapshot(_workspace_dir)
        if _snapshot_status:
            print(f"  {DIM}context: {_snapshot_status}{RESET}")
    else:
        _snapshot_text, _snapshot_status = "", ""

    last_tool_call: tuple | None = None  # (tool_name, frozen_args) for loop detection
    _empty_write_attempts: int = 0        # Guard against infinite empty write_file retries

    for iteration in range(MAX_ITERATIONS):
        # ------------------------------------------------------------------ #
        # Stream the model response — spinner only, no raw token display      #
        # ------------------------------------------------------------------ #
        full_response = ""
        brace_depth = 0
        json_started = False
        json_complete = False
        in_string = False
        escape_next = False
        json_mode: bool | None = None

        # Spinner runs for entire generation — no raw tokens shown to user
        spin_labels = ["thinking", "reasoning", "working", "planning",
                       "analyzing", "processing"]
        _spinner.start(spin_labels[iteration % len(spin_labels)])

        # ── First-iteration: inject snapshot into system prompt + directive ──
        _call_messages = messages  # default: use messages as-is
        if iteration == 0 and (_snapshot_text or len(_mentioned_existing) >= 2):
            _augmented_system = system_prompt
            if _snapshot_text:
                _augmented_system += (
                    "\n\n==== CURRENT PROJECT FILES (do NOT repeat these in your response) ====\n"
                    + _snapshot_text
                    + "\n==== END PROJECT FILES ====\n"
                )
            _call_messages = [{"role": "system", "content": _augmented_system}] + [
                m for m in messages if m["role"] != "system"
            ]
            if len(_mentioned_existing) >= 2 and not _snapshot_text:
                file_list = ", ".join(_mentioned_existing)
                _call_messages.append({
                    "role": "user",
                    "content": (
                        f"[Pre-task check] Read ALL of these files before editing: {file_list}\n"
                        f"Start with: read_file for '{_mentioned_existing[0]}'"
                    ),
                })

        try:
            for token in stream_response(_call_messages):
                full_response += token

                # Track JSON brace depth to detect when a complete JSON object arrived
                if json_mode is None and len(full_response.lstrip()) >= 1:
                    json_mode = full_response.lstrip()[0] == "{"

                if json_mode:
                    for ch in token:
                        if escape_next:
                            escape_next = False
                            continue
                        if ch == "\\" and in_string:
                            escape_next = True
                            continue
                        if ch == '"':
                            in_string = not in_string
                            continue
                        if in_string:
                            continue
                        if ch == "{":
                            brace_depth += 1
                            json_started = True
                        elif ch == "}" and json_started:
                            brace_depth -= 1
                            if brace_depth == 0:
                                json_complete = True
                    if json_complete:
                        break  # Got a full JSON object — stop streaming

        except KeyboardInterrupt:
            _spinner.stop()
            print(f"\n{YELLOW}  [Interrupted]{RESET}")
            return history
        except ConnectionError as e:
            _spinner.stop()
            print(f"\n{RED}[ERROR] {e}{RESET}\n")
            return history
        except RuntimeError as e:
            _spinner.stop()
            print(f"\n{RED}[ERROR] {e}{RESET}\n")
            return history
        finally:
            _spinner.stop()


        # ------------------------------------------------------------------ #
        # Parse the response                                                   #
        # ------------------------------------------------------------------ #
        parsed = extract_json_block(full_response)

        # ── Plain text (model didn't output JSON) ─────────────────────────
        if parsed is None:
            code_blocks = extract_code_blocks(full_response)

            if code_blocks:
                # ── Safety gate: only block explicit filename overwrites ────────────
                # is_explicit=True  → model wrote ```index.html (intentional filename)
                # is_explicit=False → model wrote ```html (generic tag → index.html mapping)
                # We only block the safety-gate for explicit filename writes, because a
                # generic ```html tag means "I'm writing HTML" not "overwrite index.html".
                blocked_writes: list[str] = []
                safe_to_write: list[tuple[str, str]] = []

                for filename, content, is_explicit in code_blocks:
                    # Filter out snapshot echo-backs (model accidentally included snapshot in response)
                    if "[WORKSPACE FILES" in content or "── app.js ──" in content:
                        print(f"{YELLOW}  ⚠  Skipped '{filename}' — model echoed workspace snapshot (not real code){RESET}")
                        continue

                    abs_target = os.path.join(_workspace_dir, filename) if _workspace_dir else ""
                    file_exists = abs_target and os.path.isfile(abs_target)
                    was_read = (
                        os.path.normpath(filename) in files_read_this_turn
                        or os.path.basename(filename) in files_read_this_turn
                    )
                    # Only block if BOTH: the file exists AND it was explicitly named in the tag
                    if file_exists and not was_read and is_explicit:
                        blocked_writes.append(filename)
                    else:
                        safe_to_write.append((filename, content))

                if blocked_writes:
                    # Warn the user and force the model to read first
                    print(f"\n{YELLOW}  ⚠  Safety gate: '{', '.join(blocked_writes)}' already exist(s).")
                    print(f"     Model must read them before overwriting.{RESET}")
                    history.append({"role": "assistant", "content": full_response})
                    history.append({
                        "role": "user",
                        "content": (
                            f"STOP — you tried to overwrite existing file(s): {', '.join(blocked_writes)}\n"
                            f"You have NOT read these files yet. You MUST call read_file for each one first.\n"
                            f"Read the file(s), understand the existing code, then use edit_file to make targeted changes.\n"
                            f"Do NOT use write_file or markdown code blocks to overwrite files you haven't read."
                        )
                    })
                    messages, ctx_used, ctx_total = build_messages(history, system_prompt)
                    print_agent_label()
                    continue  # ← model must now read the file

                if not safe_to_write:
                    # All blocks were filtered/blocked — treat as conversational
                    print(full_response.strip())
                    history.append({"role": "assistant", "content": full_response})
                    break

                # Model output markdown code blocks — auto-write them as files
                print(f"{DIM}  (Model used markdown format — auto-writing files){RESET}")
                written = []
                for filename, content in safe_to_write:
                    result = registry.execute("write_file", {"path": filename, "content": content})
                    print(f"\n{YELLOW}  ⚙  Auto-write: {BOLD}{filename}{RESET}")
                    print(f"{DIM}    {result}{RESET}")
                    written.append(filename)

                # ── Store compact summary in history, NOT the full code ──────────
                # Storing the full response (containing all the HTML/CSS/JS) in
                # history causes the model to copy it verbatim into new files next
                # turn. A one-liner summary is enough context about what was done.
                _file_list_str = ", ".join(written)
                _compact_summary = f"[Wrote {len(written)} file(s) via markdown: {_file_list_str}]"
                history.append({"role": "assistant", "content": _compact_summary})

                # ── Truncation check: did the model run out of tokens mid-file? ──
                # Count ``` markers — odd number means a code block was never closed
                if full_response.count("```") % 2 != 0:
                    print(f"{YELLOW}  ⚠  Response truncated — model ran out of tokens mid-file.{RESET}")
                    print(f"{DIM}     Asking model to append the rest...{RESET}")
                    history.append({
                        "role": "user",
                        "content": (
                            f"Your response was cut off — the last file was truncated mid-way.\n"
                            f"Files written (partial): {_file_list_str}\n"
                            "Use the append_file tool to add the REMAINING content. "
                            "Start from exactly where you were cut off. "
                            "Do NOT repeat content already written."
                        )
                    })
                else:
                    history.append({
                        "role": "user",
                        "content": (
                            f"Files written: {_file_list_str}.\n"
                            "If more files are needed, write them now.\n"
                            'If done, respond with {"done":true,"summary":"..."}.'
                        )
                    })

                messages, ctx_used, ctx_total = build_messages(history, system_prompt)
                print_agent_label()
                continue  # ← loop back

            else:
                # Pure conversational text — just display it
                print(full_response.strip())
                print()
                history.append({"role": "assistant", "content": full_response})
            break

        # ── Chat / conversational reply ───────────────────────────────────
        if "chat" in parsed:
            # Print cleanly — no raw JSON shown to user
            print(parsed["chat"])
            print()
            history.append({"role": "assistant", "content": full_response})
            break

        # ── Ask — model needs clarification before continuing ─────────────
        if "ask" in parsed:
            question = parsed["ask"]
            print(f"\n{BOLD}{YELLOW}❓ Agent asks:{RESET} {question}")
            print(f"{DIM}(Answer and press Enter to continue, or press Enter to skip){RESET}")
            try:
                user_answer = input(f"{BOLD}You:{RESET} ").strip()
            except (EOFError, KeyboardInterrupt):
                print(f"\n{YELLOW}  [Interrupted]{RESET}")
                history.append({"role": "assistant", "content": full_response})
                return history

            history.append({"role": "assistant", "content": full_response})
            # Feed the answer back so the model can continue the task
            answer_text = user_answer if user_answer else "(no preference, use your best judgment)"
            history.append({"role": "user", "content": f"Answer: {answer_text}"})

            # Rebuild context-aware messages and continue
            messages, ctx_used, ctx_total = build_messages(history, system_prompt)
            print_agent_label()
            continue  # keeps the loop going, model resumes the task

        # ── Plan — model breaks a big task into steps ─────────────────────
        if "plan" in parsed:
            steps   = parsed.get("plan", [])
            overview = parsed.get("overview", "Multi-step task")

            if not steps:
                # Empty plan — treat as chat
                print(f"{DIM}  (Empty plan received){RESET}\n")
                history.append({"role": "assistant", "content": full_response})
                break

            # ── Display the plan ──────────────────────────────────────────
            print(f"\n{BOLD}📋 Plan: {overview}{RESET}")
            print(f"{DIM}  {'─' * 48}{RESET}")
            for i, step in enumerate(steps, 1):
                print(f"  {BOLD}{i}.{RESET} {step}")
            print(f"{DIM}  {'─' * 48}{RESET}")
            print(f"  {DIM}{len(steps)} step(s) total{RESET}")

            # ── Ask for confirmation ──────────────────────────────────────
            try:
                confirm = input(f"\n{BOLD}Proceed with plan?{RESET} {DIM}[Y/n]:{RESET} ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                print(f"\n{YELLOW}  [Cancelled]{RESET}")
                history.append({"role": "assistant", "content": full_response})
                return history

            if confirm in ("n", "no"):
                print(f"{DIM}  Plan cancelled. You can refine your request.{RESET}\n")
                history.append({"role": "assistant", "content": full_response})
                break

            # ── Execute each step ─────────────────────────────────────────
            history.append({"role": "assistant", "content": full_response})
            steps_str = "\n".join(f"  {i+1}. {s}" for i, s in enumerate(steps))

            for step_i, step_desc in enumerate(steps, 1):
                print(f"\n{BOLD}{CYAN}── Step {step_i}/{len(steps)}{RESET}{DIM}: {step_desc}{RESET}")
                print(f"{DIM}  {'─' * 48}{RESET}")

                step_prompt = (
                    f"You are executing a plan. Overall goal: {overview}\n\n"
                    f"Full plan:\n{steps_str}\n\n"
                    f"YOUR CURRENT TASK (step {step_i} of {len(steps)}): {step_desc}\n\n"
                    "Complete ONLY this step. Do not jump ahead to other steps. "
                    "When this step is done, respond with "
                    '{"done":true,"summary":"what you did in this step"}.'
                )
                history = run_agent(step_prompt, history, system_prompt, registry)
                print()

            print(f"\n{GREEN}{BOLD}✅ Plan complete!{RESET} All {len(steps)} steps finished.\n")
            return history

        # ── Done signal ───────────────────────────────────────────────────
        if parsed.get("done"):
            summary = parsed.get("summary", "Task completed.")
            print_done(summary)
            history.append({"role": "assistant", "content": full_response})
            break

        # ── Tool call ─────────────────────────────────────────────────────
        tool_name = parsed.get("tool")
        if not tool_name:
            # Unknown JSON structure — just display and stop
            print()
            history.append({"role": "assistant", "content": full_response})
            break

        # ------------------------------------------------------------------ #
        # Execute the tool                                                     #
        # ------------------------------------------------------------------ #
        tool_args = parsed.get("args", {})

        # ── Guard: reject write_file with empty content ───────────────────
        if tool_name == "write_file":
            content = tool_args.get("content", "")
            if not content or not content.strip():
                fpath = tool_args.get("path", "?")
                _empty_write_attempts += 1

                if _empty_write_attempts >= 2:
                    # Model is stuck trying to write empty content — likely confused about
                    # how to delete. Break out instead of looping forever.
                    print(f"\n{YELLOW}  ⚠  write_file with empty content — stopping to prevent loop.{RESET}")
                    _hint = '{' + f'"tool":"delete_file","args":{{"path":"{fpath}"}}' + '}'
                    print(f"{DIM}  Hint: to delete a file use: {_hint}{RESET}")
                    history.append({"role": "assistant", "content": full_response})
                    break

                print(f"\n{YELLOW}  ⚠  write_file called with empty content for '{fpath}' — asking model to retry{RESET}")
                history.append({"role": "assistant", "content": full_response})
                history.append({
                    "role": "user",
                    "content": (
                        f"ERROR: You called write_file for '{fpath}' with empty content.\n"
                        f"If you want to DELETE the file, use: {{\"tool\": \"delete_file\", \"args\": {{\"path\": \"{fpath}\"}}}}\n"
                        "If you want to WRITE to it, provide actual file content in the 'content' field."
                    )
                })
                messages, ctx_used, ctx_total = build_messages(history, system_prompt)
                print_context_bar(ctx_used, ctx_total)
                print_agent_label()
                continue  # retry once — model should now use delete_file

        # ---- Loop detection: same tool + same args = stuck ----
        current_call = (tool_name, json.dumps(tool_args, sort_keys=True))
        if current_call == last_tool_call:
            print(f"\n{YELLOW}  ⚠  Loop detected: same tool called twice in a row. Stopping.{RESET}")
            history.append({"role": "assistant", "content": full_response})
            break
        last_tool_call = current_call

        # -------------------------------------------------------

        print_tool_call(tool_name, tool_args)

        tool_result = registry.execute(tool_name, tool_args)

        # Track which files have been read so the auto-write gate can check
        if tool_name == "read_file":
            _rpath = tool_args.get("path", "").strip()
            if _rpath:
                files_read_this_turn.add(os.path.normpath(_rpath))
                files_read_this_turn.add(os.path.basename(_rpath))  # also match by basename

        print_tool_result(tool_result)

        # Feed result back — prompt for done or next tool (no explanation)
        history.append({"role": "assistant", "content": full_response})
        tool_feedback = (
            f"Result: {tool_result}\n"
            "Respond with {\"done\":true,\"summary\":\"...\"} if finished, "
            "or the next tool call JSON if more steps are needed."
        )
        history.append({"role": "user", "content": tool_feedback})

        # Update messages with context-aware compression for next iteration
        messages, ctx_used, ctx_total = build_messages(history, system_prompt)

        # Print Agent: label for the next response
        print_agent_label()


    else:
        # Hit max iterations
        print(f"\n{YELLOW}[WARNING] Reached maximum iterations ({MAX_ITERATIONS}). Stopping.{RESET}\n")
        history.append({"role": "assistant", "content": full_response})

    return history


# --------------------------------------------------------------------------- #
#  Main                                                                        #
# --------------------------------------------------------------------------- #

def main() -> None:
    parser = argparse.ArgumentParser(
        description="bambo — local AI coding agent powered by Qwen2.5-Coder + Ollama",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  bambo                            # work on current directory\n"
            "  bambo --workspace ./my_project   # work on a specific folder\n"
            "  bambo -w C:\\projects\\app         # absolute path\n"
        ),
    )
    parser.add_argument(
        "--workspace", "-w",
        type=str,
        default=None,
        help="Project directory to work in. Defaults to the current working directory.",
    )
    args = parser.parse_args()

    # Use CWD if no workspace specified (Claude Code style)
    workspace_dir = os.path.abspath(args.workspace) if args.workspace else str(Path.cwd())
    os.makedirs(workspace_dir, exist_ok=True)

    # ------------------------------------------------------------------ #
    # Startup checks                                                       #
    # ------------------------------------------------------------------ #
    print_banner(workspace_dir)

    print(f"{DIM}Checking Ollama connection...{RESET}", end=" ", flush=True)
    if check_connection():
        print(f"{GREEN}✓ Connected{RESET}\n")
    else:
        print(f"{YELLOW}⚠  Could not verify model. Is Ollama running?{RESET}")
        print(f"{DIM}Run: ollama serve   (in a separate terminal){RESET}")
        print(f"{DIM}Run: ollama pull deepseek-coder:6.7b{RESET}\n")

    # ------------------------------------------------------------------ #
    # Build tools and system prompt                                        #
    # ------------------------------------------------------------------ #
    registry = build_registry(workspace_dir)
    tools_string = registry.to_prompt_string()
    system_prompt = load_system_prompt(tools_string)

    # ------------------------------------------------------------------ #
    # Interactive chat loop                                                #
    # ------------------------------------------------------------------ #
    history: list[dict] = []

    while True:
        try:
            user_input = input(f"{BOLD}You:{RESET} ").strip()
        except (EOFError, KeyboardInterrupt):
            print(f"\n{DIM}Goodbye!{RESET}\n")
            break

        if not user_input:
            continue

        if user_input.lower() in ("exit", "quit", "q"):
            print(f"{DIM}Goodbye!{RESET}\n")
            break

        if user_input.lower() == "clear":
            history = []
            print(f"{DIM}  Conversation history cleared.{RESET}\n")
            continue

        if user_input.lower() in ("/context", "/ctx"):
            msgs, used, total = build_messages(history, system_prompt)
            pct = min(100, int(used / total * 100))
            bar_len = 30
            filled = int(bar_len * pct / 100)
            bar = "█" * filled + "░" * (bar_len - filled)
            color = GREEN if pct < 60 else (YELLOW if pct < 85 else RED)
            print(f"\n{BOLD}Context Window{RESET}")
            print(f"  {color}{bar}{RESET}  {used:,} / {total:,} tokens  ({pct}% used)")
            print(f"  Messages in context : {len(msgs) - 1}")
            print(f"  Total history turns : {len(history)}")
            print(f"  Budget              : {CONTEXT_TOKEN_BUDGET:,} tok for history + ~1,700 tok for response\n")
            continue

        if user_input.lower() == "/history":
            if not history:
                print(f"{DIM}  No history yet.{RESET}\n")
            else:
                print(f"\n{BOLD}Conversation History  ({len(history)} messages){RESET}")
                print(f"{DIM}  {'─' * 50}{RESET}")
                for i, msg in enumerate(history):
                    role = msg['role'].upper()
                    content = msg['content'].strip()
                    # Truncate long messages
                    if len(content) > 200:
                        content = content[:200] + f"  {DIM}[+{len(msg['content'])-200} chars]{RESET}"
                    color = CYAN if role == 'USER' else GREEN if role == 'ASSISTANT' else DIM
                    print(f"  {color}{role:>9}{RESET}  {DIM}[{i+1}]{RESET}  {content}")
                print(f"{DIM}  {'─' * 50}{RESET}")
                print(f"  Tip: type {BOLD}clear{RESET} to reset history\n")
            continue

        if user_input.lower() == "help":
            print(f"\n{BOLD}Commands{RESET}")
            print(f"{DIM}  {'─' * 40}{RESET}")
            print(f"  {BOLD}clear{RESET}      — wipe conversation history")
            print(f"  {BOLD}exit{RESET}       — quit")
            print(f"  {BOLD}/context{RESET}   — show context window usage")
            print(f"  {BOLD}/history{RESET}   — show full conversation history")
            print(f"  {BOLD}help{RESET}       — this menu")
            print(f"{DIM}  {'─' * 40}{RESET}")
            print(f"\n{BOLD}Tools the agent can use{RESET}")
            for tool_info in registry.list_tools():
                print(f"  • {BOLD}{tool_info['name']}{RESET}: {tool_info['description']}")
            print()
            continue

        try:
            history = run_agent(user_input, history, system_prompt, registry)
        except KeyboardInterrupt:
            print(f"\n{YELLOW}  [Interrupted — returning to prompt]{RESET}")
        print()



if __name__ == "__main__":
    main()
